"""M24's fetchers: parsers and :class:`AnchorFetcher` over a mocked ``httpx`` transport.

Offline: ALFRED, the Wayback CDX index and the archived pages are served by
``httpx.MockTransport``; nothing leaves the process.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from augur.anchor import Match
from augur.anchorfetch import (
    AnchorFetcher,
    midnight_after,
    parse_alfred,
    parse_hormuz_csv,
    parse_kpszsu,
)
from augur.clock import FixedClock, to_iso
from augur.errors import SearchError
from augur.leakage import RunMode, admit_source, scan_ledger
from augur.ledger import Ledger
from augur.ratelimit import RateLimiter
from augur.research.source import DateEvidence

from .helpers import binary_question

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
OPEN = datetime(2026, 11, 10, 6, 0, tzinfo=UTC)
HORMUZ_URL = "https://hormuz.now/api/daily.csv"
Handler = Callable[[httpx.Request], httpx.Response]


def fetcher(handler: Handler) -> tuple[AnchorFetcher, httpx.AsyncClient]:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    limiter = RateLimiter(rate_per_second=1000, burst=1000, max_concurrent=10)
    return AnchorFetcher(http, FixedClock(NOW), limiter=limiter, backoff_s=0.0), http


# -- parsers ------------------------------------------------------------------------------


def test_parse_alfred_drops_missing_rows() -> None:
    text = "observation_date,UNRATE_20261109\n2026-08-01,4.3\n2026-09-01,.\n2026-10-01,4.4\n"
    assert parse_alfred(text) == [(date(2026, 8, 1), 4.3), (date(2026, 10, 1), 4.4)]


def test_parse_alfred_skips_malformed_rows() -> None:
    text = "observation_date,X\nnot-a-date,1\n2026-01-01,abc\n2026-02-01\n2026-03-01,2\n"
    assert parse_alfred(text) == [(date(2026, 3, 1), 2.0)]


@pytest.mark.parametrize("body", ["", "<html><body>Error</body></html>", "date,value\n1,2\n"])
def test_parse_alfred_rejects_what_is_not_the_csv(body: str) -> None:
    with pytest.raises(SearchError, match="no CSV table"):
        parse_alfred(body)


def hormuz_csv(rows: list[tuple[str, float, str]]) -> str:
    lines = ["date_utc,hormuznow_total,partial_day"]
    lines += [f"{d},{v:g},{p}" for d, v, p in rows]
    return "\n".join(lines) + "\n"


def test_parse_hormuz_drops_partial_days_and_days_unfinished_at_capture() -> None:
    captured = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
    text = hormuz_csv(
        [
            ("2026-11-01", 10, "false"),
            ("2026-11-02", 11, "False"),
            ("2026-11-03", 99, "true"),
            ("2026-11-04", 13, "false"),
            ("2026-11-05", 77, "false"),  # its day ends after the capture
            ("2026-11-06", 88, "false"),
        ]
    )
    assert parse_hormuz_csv(text, captured) == {
        date(2026, 11, 1): 10.0,
        date(2026, 11, 2): 11.0,
        date(2026, 11, 4): 13.0,
    }


def test_parse_hormuz_without_the_column_is_empty() -> None:
    assert parse_hormuz_csv("date_utc,other\n2026-11-01,5\n", NOW) == {}
    assert parse_hormuz_csv("", NOW) == {}


def tg(text: str, posted: str) -> str:
    return (
        '<div class="tgme_widget_message_wrap"><div class="tgme_widget_message_text '
        f'js-message_text" dir="auto">{text}</div>'
        '<div class="tgme_widget_message_footer"><a class="tgme_widget_message_date" '
        f'href="https://t.me/kpszsu/1"><time datetime="{posted}" class="time">06:10</time>'
        "</a></div></div>\n"
    )


def test_parse_kpszsu_reads_the_night_count_by_its_day() -> None:
    page = tg(
        "У ніч на 21 вересня (з 18:00 20 вересня) противник атакував 172 ударними БпЛА "
        "та ракетами.",
        "2026-09-21T06:10:00+00:00",
    )
    assert parse_kpszsu(page, NOW) == {date(2026, 9, 21): 172.0}


def test_parse_kpszsu_ignores_other_posts_and_later_posts() -> None:
    page = (
        tg("Повітряна тривога у Києві.", "2026-09-22T06:10:00+00:00")
        + tg("У ніч на 22 вересня противник атакував 90 ударними БпЛА", "2026-09-22T06:10:00+00:00")
        + tg(
            "У ніч на 23 вересня противник атакував 1 234 ударними БпЛА",
            "2026-09-23T06:10:00+00:00",
        )
    )
    captured = datetime(2026, 9, 22, 12, 0, tzinfo=UTC)
    assert parse_kpszsu(page, captured) == {date(2026, 9, 22): 90.0}
    assert parse_kpszsu(page, NOW)[date(2026, 9, 23)] == 1234.0


def test_parse_kpszsu_maps_a_december_night_posted_in_january_to_the_year_before() -> None:
    page = tg(
        "У ніч на 31 грудня противник атакував 111 ударними БпЛА", "2027-01-01T05:00:00+00:00"
    )
    assert parse_kpszsu(page, datetime(2027, 1, 2, tzinfo=UTC)) == {date(2026, 12, 31): 111.0}


# -- the fetcher: vintaged ----------------------------------------------------------------


def alfred_match() -> Match:
    return Match("vintaged", "UNRATE", "US unemployment rate", date(2026, 11, 1), "diff", "monthly")


async def test_vintaged_reads_the_vintage_of_the_day_before_the_open() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            text="observation_date,UNRATE_20261109\n2026-08-01,4.3\n2026-09-01,.\n2026-10-01,4.4\n",
        )

    f, http = fetcher(handler)
    async with http:
        fetched = await f.fetch(alfred_match(), OPEN)

    (request,) = seen
    assert request.url.params["id"] == "UNRATE"
    assert request.url.params["vintage_date"] == "2026-11-09"
    assert fetched.values == ((date(2026, 8, 1), 4.3), (date(2026, 10, 1), 4.4))
    src = fetched.source
    assert src.searcher == "anchor"
    assert src.published_at == datetime(2026, 11, 10, 0, 0, tzinfo=UTC)
    assert src.published_at <= OPEN
    assert src.date_evidence is DateEvidence.ARCHIVE_CAPTURE
    assert f"dated={to_iso(src.published_at)}" in src.evidence_detail
    assert "2026-10-01 4.4" in src.excerpt
    assert admit_source(src, OPEN, RunMode.BACKTEST).admitted


async def test_vintaged_applies_the_transform() -> None:
    body = "observation_date,X\n2025-10-01,100\n2026-10-01,103\n"
    f, http = fetcher(lambda r: httpx.Response(200, text=body))
    match = Match("vintaged", "CPIAUCNS", "US CPI", date(2026, 11, 1), "diff", "monthly", "yoy")
    async with http:
        fetched = await f.fetch(match, OPEN)
    assert [d for d, _ in fetched.values] == [date(2026, 10, 1)]
    assert fetched.values[0][1] == pytest.approx(3.0)


async def test_vintaged_http_error_and_an_empty_vintage_are_search_errors() -> None:
    f, http = fetcher(lambda r: httpx.Response(503))
    async with http:
        with pytest.raises(SearchError, match="HTTP 503"):
            await f.fetch(alfred_match(), OPEN)
    f, http = fetcher(lambda r: httpx.Response(200, text="observation_date,X\n2026-01-01,.\n"))
    async with http:
        with pytest.raises(SearchError, match="holds no value"):
            await f.fetch(alfred_match(), OPEN)


async def test_a_transport_failure_is_a_search_error() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    f, http = fetcher(boom)
    async with http:
        with pytest.raises(SearchError, match="retry later"):
            await f.fetch(alfred_match(), OPEN)


async def test_vintaged_outcome_is_the_first_vintage_holding_the_target() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        vintage = request.url.params["vintage_date"]
        rows = "2026-09-01,4.2\n"
        if vintage >= "2026-11-12":
            rows += "2026-10-01,4.4\n"
        return httpx.Response(200, text="observation_date,UNRATE\n" + rows)

    match = Match("vintaged", "UNRATE", "US unemployment", date(2026, 10, 1), "diff", "monthly")
    f, http = fetcher(handler)
    async with http:
        out = await f.outcome(match, OPEN)
    assert out.value == 4.4
    assert "vintage_date=2026-11-12" in out.evidence
    assert out.read_at == NOW


# -- the fetcher: counters ----------------------------------------------------------------


def counter_match(target: date) -> Match:
    return Match(
        "counter",
        "hormuz-crossings",
        "hormuz.now crossings",
        target,
        "diff",
        "calendar",
        url=HORMUZ_URL,
        parser="hormuz-daily-csv",
    )


class Wayback:
    """A CDX index and the pages it lists; remembers every URL asked for."""

    def __init__(self, pages: dict[str, str], index: list[str] | None = None) -> None:
        self.pages = pages
        self.index = index if index is not None else list(pages)
        self.requested: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requested.append(str(request.url))
        if request.url.path == "/cdx/search/cdx":
            rows = [["timestamp", "original"], *([s, HORMUZ_URL] for s in self.index)]
            return httpx.Response(200, json=rows)
        for stamp, page in self.pages.items():
            if f"/web/{stamp}id_/{HORMUZ_URL}" in str(request.url):
                return httpx.Response(200, text=page)
        return httpx.Response(404)

    def fetched_page(self, stamp: str) -> bool:
        return any(f"/web/{stamp}id_/" in u for u in self.requested)


CAP1, CAP2, CAP3 = "20261101120000", "20261105120000", "20261120120000"


def wayback_pages() -> dict[str, str]:
    return {
        CAP1: hormuz_csv(
            [
                ("2026-10-30", 100, "false"),
                ("2026-10-31", 110, "false"),
                ("2026-11-01", 999, "false"),  # unfinished at capture 1
            ]
        ),
        CAP2: hormuz_csv(
            [
                ("2026-10-31", 115, "false"),
                ("2026-11-01", 120, "false"),
                ("2026-11-03", 555, "true"),
                ("2026-11-04", 130, "false"),
                ("2026-11-05", 777, "false"),
            ]
        ),
        CAP3: hormuz_csv([("2026-11-08", 888, "false"), ("2026-11-09", 889, "false")]),
    }


async def test_counter_never_fetches_a_capture_after_the_open() -> None:
    wb = Wayback(wayback_pages())
    f, http = fetcher(wb)
    async with http:
        fetched = await f.fetch(counter_match(date(2026, 11, 12)), OPEN)

    assert wb.fetched_page(CAP1)
    assert wb.fetched_page(CAP2)
    assert not wb.fetched_page(CAP3)
    assert not any(CAP3 in u for u in wb.requested if "/cdx/" not in u)
    # Later capture's value replaces the earlier; partial and unfinished days are gone.
    assert dict(fetched.values) == {
        date(2026, 10, 30): 100.0,
        date(2026, 11, 1): 120.0,
        date(2026, 10, 31): 115.0,
        date(2026, 11, 4): 130.0,
    }
    assert [d for d, _ in fetched.values] == sorted(d for d, _ in fetched.values)
    assert all(v not in (888.0, 889.0, 999.0, 555.0, 777.0) for _, v in fetched.values)
    src = fetched.source
    assert "888" not in src.excerpt
    assert "889" not in src.excerpt
    assert src.searcher == "anchor"
    assert src.published_at == datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
    assert src.published_at <= OPEN
    assert CAP1 in src.evidence_detail
    assert CAP2 in src.evidence_detail
    assert CAP3 not in src.evidence_detail
    assert f"dated={to_iso(src.published_at)}" in src.evidence_detail


async def test_counter_dates_by_the_latest_capture_that_gave_a_value() -> None:
    pages = wayback_pages()
    pages[CAP2] = "<html>not the csv</html>"  # parses to nothing
    wb = Wayback(pages)
    f, http = fetcher(wb)
    async with http:
        fetched = await f.fetch(counter_match(date(2026, 11, 12)), OPEN)
    assert fetched.source.published_at == datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
    assert dict(fetched.values) == {date(2026, 10, 30): 100.0, date(2026, 10, 31): 110.0}


async def test_counter_with_no_value_in_any_capture_is_a_search_error() -> None:
    wb = Wayback({CAP3: hormuz_csv([("2026-11-08", 888, "false")])})
    f, http = fetcher(wb)
    async with http:
        with pytest.raises(SearchError, match="holds a value"):
            await f.fetch(counter_match(date(2026, 11, 12)), OPEN)


async def test_counter_outcome_is_read_from_the_first_capture_after_the_target() -> None:
    target = date(2026, 11, 8)
    pages = {
        "20261105120000": hormuz_csv([("2026-11-08", 1, "false")]),  # before the target ends
        "20261109060000": hormuz_csv([("2026-11-07", 5, "false")]),  # lacks the target
        "20261110060000": hormuz_csv([("2026-11-08", 42, "false")]),
        "20261120060000": hormuz_csv([("2026-11-08", 43, "false")]),
    }
    wb = Wayback(pages)
    f, http = fetcher(wb)
    async with http:
        out = await f.outcome(counter_match(target), OPEN)
    assert out.value == 42.0
    assert "20261110060000" in out.evidence
    assert out.read_at == NOW
    assert not wb.fetched_page("20261105120000")
    assert not wb.fetched_page("20261120060000")


async def test_counter_outcome_is_none_when_no_capture_holds_it() -> None:
    wb = Wayback({"20261109060000": hormuz_csv([("2026-11-07", 5, "false")])})
    f, http = fetcher(wb)
    match = Match(
        "counter",
        "k",
        "k",
        date(2026, 11, 8),
        "diff",
        "calendar",
        url=HORMUZ_URL,
        parser="kpszsu-nights",
    )
    async with http:
        out = await f.outcome(match, OPEN)
    assert out.value is None


async def test_hormuz_outcome_falls_back_to_the_live_file() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cdx/search/cdx":
            return httpx.Response(200, json=[["timestamp", "original"]])
        assert str(request.url) == HORMUZ_URL
        return httpx.Response(200, text=hormuz_csv([("2026-11-08", 61, "false")]))

    f, http = fetcher(handler)
    async with http:
        out = await f.outcome(counter_match(date(2026, 11, 8)), OPEN)
    assert out.value == 61.0
    assert "live" in out.evidence


# -- the leakage gate over what the fetcher writes ----------------------------------------


def backtest_ledger(tmp_path: Path) -> tuple[Ledger, str, int, Path]:
    path = tmp_path / "anchor.sqlite"
    ledger = Ledger.open(path, FixedClock(NOW))
    run_id = ledger.start_run(
        mode=RunMode.BACKTEST,
        tournament="t",
        provider="replay",
        model="qwen2.5:7b",
        settings={},
        code_version="test",
    )
    q, post = binary_question(OPEN)
    ledger.record_question(run_id, q, OPEN, post)
    return ledger, run_id, q.question_id, path


async def test_a_counter_source_is_admitted_and_a_tampered_one_is_a_violation(
    tmp_path: Path,
) -> None:
    wb = Wayback(wayback_pages())
    f, http = fetcher(wb)
    async with http:
        fetched = await f.fetch(counter_match(date(2026, 11, 12)), OPEN)
    source = fetched.source

    ledger, run_id, qid, path = backtest_ledger(tmp_path)
    ledger.record_source(source)
    decision = admit_source(source, OPEN, RunMode.BACKTEST)
    assert decision.admitted
    ledger.record_admission(run_id, qid, decision)
    ledger.close()
    assert scan_ledger(path) == []

    # A source listing a value for a day after the instant it is dated by.
    tampered = source.model_copy(
        update={
            "source_id": "src_tampered",
            "excerpt": source.excerpt + "\n2026-11-09 5",
        }
    )
    ledger = Ledger.open(path, FixedClock(NOW))
    ledger.record_source(tampered)
    ledger.record_admission(run_id, qid, admit_source(tampered, OPEN, RunMode.BACKTEST))
    ledger.close()
    violations = scan_ledger(path)
    assert [v.kind for v in violations] == ["late_source"]
    assert "src_tampered" in violations[0].detail
    assert "2026-11-09" in violations[0].detail


async def test_a_counter_source_from_hundreds_of_captures_keeps_its_date(
    tmp_path: Path,
) -> None:
    start = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    pages = {}
    for i in range(300):
        at = start + timedelta(hours=8 * i)
        day = (at - timedelta(days=1)).date().isoformat()
        pages[at.strftime("%Y%m%d%H%M%S")] = hormuz_csv([(day, float(i), "false")])
    wb = Wayback(pages)
    f, http = fetcher(wb)
    async with http:
        fetched = await f.fetch(counter_match(date(2026, 11, 12)), OPEN)
    source = fetched.source
    assert source.published_at is not None
    assert f"dated={to_iso(source.published_at)}" in source.evidence_detail
    assert len(source.evidence_detail) < 200

    ledger, run_id, qid, path = backtest_ledger(tmp_path)
    ledger.record_source(source)
    ledger.record_admission(run_id, qid, admit_source(source, OPEN, RunMode.BACKTEST))
    ledger.close()
    assert scan_ledger(path) == []


async def test_a_vintaged_source_passes_the_scan(tmp_path: Path) -> None:
    f, http = fetcher(
        lambda r: httpx.Response(200, text="observation_date,X\n2026-09-01,4.3\n2026-10-01,4.4\n")
    )
    async with http:
        fetched = await f.fetch(alfred_match(), OPEN)
    ledger, run_id, qid, path = backtest_ledger(tmp_path)
    ledger.record_source(fetched.source)
    ledger.record_admission(run_id, qid, admit_source(fetched.source, OPEN, RunMode.BACKTEST))
    ledger.close()
    assert scan_ledger(path) == []


def test_midnight_after_is_the_next_utc_midnight() -> None:
    assert midnight_after(date(2026, 12, 31)) == datetime(2027, 1, 1, tzinfo=UTC)
    assert midnight_after(date(2026, 11, 9)) - timedelta(days=1) == datetime(
        2026, 11, 9, tzinfo=UTC
    )


async def test_a_transient_504_is_tried_again() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if len(seen) == 1:
            return httpx.Response(504)
        return httpx.Response(200, text="observation_date,UNRATE_20261109\n2026-09-01,4.2\n")

    f, http = fetcher(handler)
    async with http:
        levels = await f._vintage("UNRATE", OPEN.date())
    assert levels == [(OPEN.date().replace(day=1, month=9), 4.2)]
    assert len(seen) == 2


def test_a_body_still_compressed_is_not_readable() -> None:
    import zlib

    from augur.anchorfetch import readable

    assert readable("date_utc,hormuznow_total\n2026-11-01,5\n")
    assert readable("У ніч на 21 вересня противник атакував 172 ударними БпЛА")
    garbled = zlib.compress(b"date_utc,hormuznow_total\n" * 40).decode("latin-1")
    assert not readable(garbled)

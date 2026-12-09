"""``augur resolve --skeleton`` (M25): the round's resolution file, and what it may pre-fill."""

from __future__ import annotations

import asyncio
import copy
import csv
import hashlib
import inspect
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from augur import floor, skeleton
from augur.anchor import Match, load_registry, match_title
from augur.anchorfetch import Outcome
from augur.cli import main
from augur.clock import FixedClock
from augur.errors import AugurError
from augur.leakage import RunMode
from augur.ledger import Ledger
from augur.questions import question_from_post
from augur.resolve import resolve_manual_file
from augur.standings import RoundInfo, RoundStandings, check_round, snapshot_text

from .fakes.metaculus import NUMERIC_DETAIL, load_fixture
from .helpers import binary_post, record_aggregate, record_template, round_snapshot

OPENED = datetime(2026, 11, 30, 18, tzinfo=UTC)
RESOLVES = "2026-12-11T23:00:00Z"
NOW = datetime(2026, 12, 12, 9, tzinfo=UTC)
DAY = date(2026, 12, 11)

SPCX = 501
"""A quoted series whose question names Yahoo's page for the ticker: the code reads it."""
BTC = 502
"""A quoted series whose question names another site: read by hand."""
DRONES = 503
"""A counter whose question names the channel the registry reads."""
YESNO = 504
"""A binary question: always by hand."""
UNPOLLED = 505
"""In the round, never in the ledger."""
NOT_FORECAST = 506
"""In the ledger, forecast by neither side."""
ROUND = [SPCX, BTC, DRONES, YESNO, UNPOLLED, NOT_FORECAST]
FORECAST = {SPCX, BTC, DRONES, YESNO}


def _numeric(post_id: int, title: str, criteria: str) -> dict[str, Any]:
    post = copy.deepcopy(load_fixture(NUMERIC_DETAIL))
    post["id"] = post_id
    post["title"] = title
    q = post["question"]
    q.update(
        id=post_id + 1000,
        post_id=post_id,
        title=title,
        resolution_criteria=criteria,
        open_time=OPENED.isoformat().replace("+00:00", "Z"),
        scheduled_close_time="2026-11-30T21:00:00Z",
        scheduled_resolve_time=RESOLVES,
    )
    return post


POSTS: dict[int, dict[str, Any]] = {
    SPCX: _numeric(
        SPCX,
        "What will SpaceX's (SPCX) closing price be on December 11, 2026?",
        "Resolves to the close in the Yahoo Finance history page for SPCX: "
        "https://finance.yahoo.com/quote/SPCX/history/. Otherwise [credible sources]"
        "(https://www.metaculus.com/faq/#definitions).",
    ),
    BTC: _numeric(
        BTC,
        "What will Bitcoin's USD price be at the close of December 11, 2026 (UTC)?",
        "The Close in https://coinmarketcap.com/currencies/bitcoin/historical-data/.",
    ),
    DRONES: _numeric(
        DRONES,
        "How many attack drones will Russia launch at Ukraine during the night of "
        "10–11 December 2026?",
        "The Air Force's morning summary on https://t.me/s/kpszsu and https://t.me/s/ComAFUA.",
    ),
    YESNO: binary_post(YESNO, YESNO + 1000, opened=OPENED),
    NOT_FORECAST: binary_post(NOT_FORECAST, NOT_FORECAST + 1000, opened=OPENED),
}


class FakeReader:
    """Answers every outcome with a fixed value, dated ``day`` (the target unless set)."""

    def __init__(self, day: date | None = None, value: float | None = 150.25) -> None:
        self.day = day
        self.value = value
        self.asked: list[str] = []

    async def outcome(self, match: Match, opened: datetime) -> Outcome:
        self.asked.append(match.key)
        day = match.target if self.day is None else self.day
        return Outcome(self.value, f"https://source.test/{match.key} value of {day}", NOW, day=day)


def _ledger(path: Path) -> Path:
    with Ledger.open(path, FixedClock(OPENED)) as ledger:
        run_id = ledger.start_run(
            mode=RunMode.DRY_RUN,
            tournament="minibench",
            provider="openrouter",
            model="nvidia/nemotron-3-ultra-550b-a55b:free",
            settings={},
            code_version="t",
        )
        for post_id, post in POSTS.items():
            q = question_from_post(post)
            ledger.record_question(run_id, q, OPENED, post)
            if post_id not in FORECAST:
                continue
            if q.type == "binary":
                record_aggregate(ledger, run_id, q, {"probability": 0.6})
                record_template(ledger, q, {"probability": 0.5})
            else:
                assert q.scaling is not None
                n = q.scaling.inbound_outcome_count
                cdf = [0.05 + 0.9 * i / n for i in range(n + 1)]
                record_aggregate(ledger, run_id, q, {"cdf": cdf})
                record_template(ledger, q, {"cdf": cdf})
    return path


def _snapshot(start: str = "2026-11-30T17:45:00Z", slug: str = "minibench") -> RoundStandings:
    snap = round_snapshot(ROUND, slug=slug)
    return snap.model_copy(
        update={"round": RoundInfo(id=33204, slug=slug, name="MiniBench", start_date=start)}
    )


def _build(tmp_path: Path, reader: Any, **kw: Any) -> tuple[list[skeleton.Line], set[int]]:
    ledger = _ledger(tmp_path / "shadow.sqlite")
    return asyncio.run(skeleton.build(_snapshot(), [ledger], load_registry(), reader, **kw))


def _by_post(lines: list[skeleton.Line]) -> dict[int, skeleton.Line]:
    return {x.post_id: x for x in lines}


def test_the_registry_reaches_the_three_fixture_titles() -> None:
    registry = load_registry()
    for post_id in (SPCX, BTC, DRONES):
        assert match_title(POSTS[post_id]["title"], registry) is not None


def test_the_skeleton_holds_every_question_of_the_round(tmp_path: Path) -> None:
    lines, forecast = _build(tmp_path, None)
    assert [x.post_id for x in lines] == sorted(ROUND)
    assert forecast == FORECAST
    by = _by_post(lines)
    assert all(x.is_open for x in lines)
    assert by[SPCX].resolution_source == "https://finance.yahoo.com/quote/SPCX/history/"
    assert "metaculus.com" not in by[SPCX].resolution_source
    assert by[SPCX].resolves == "2026-12-11T23:00:00.000000Z"
    assert by[SPCX].type == "numeric"
    assert "(open)" in by[SPCX].range
    assert by[YESNO].range == "yes | no"
    assert by[UNPOLLED].question_id == ""
    assert "not in the ledger" in by[UNPOLLED].note
    counts = skeleton.count(lines, forecast)
    assert (counts.lines, counts.code, counts.hand, counts.open) == (6, 0, 0, 6)
    assert counts.open_forecast == 4


def test_the_code_fills_only_where_the_question_names_the_registrys_source(
    tmp_path: Path,
) -> None:
    reader = FakeReader()
    lines, _ = _build(tmp_path, reader)
    by = _by_post(lines)
    assert (by[SPCX].value, by[SPCX].filled_by) == ("150.25", skeleton.CODE)
    assert by[SPCX].evidence == "https://source.test/SPCX"
    assert by[DRONES].filled_by == skeleton.CODE
    assert by[BTC].is_open
    assert "not the registry's source" in by[BTC].note
    assert sorted(reader.asked) == ["SPCX", "russia-attack-drones"]  # BTC is never read


@pytest.mark.parametrize("day", [date(2026, 12, 10), date(2026, 12, 12)])
def test_a_value_dated_outside_the_questions_day_is_not_written(tmp_path: Path, day: date) -> None:
    lines, _ = _build(tmp_path, FakeReader(day=day))
    by = _by_post(lines)
    for post_id in (SPCX, DRONES):
        assert by[post_id].is_open
        assert by[post_id].filled_by == ""
        assert f"dated {day}, not the question's day {DAY}" in by[post_id].note


def test_a_registry_day_outside_the_questions_window_is_never_read(tmp_path: Path) -> None:
    post = POSTS[SPCX]
    q = question_from_post(post).model_copy(
        update={"scheduled_resolve_time": datetime(2026, 12, 10, 23, tzinfo=UTC)}
    )
    match = match_title(q.title, load_registry())
    assert match is not None
    reader = FakeReader()
    base = skeleton.Line(post_id=SPCX)
    line = asyncio.run(skeleton.code_line(base, q, match, reader))
    assert line.is_open
    assert "outside the question's window" in line.note
    assert reader.asked == []


def test_an_unpublished_outcome_stays_open(tmp_path: Path) -> None:
    lines, _ = _build(tmp_path, FakeReader(value=None))
    assert _by_post(lines)[SPCX].is_open
    assert "not published yet" in _by_post(lines)[SPCX].note


def _write(tmp_path: Path, lines: list[skeleton.Line]) -> Path:
    path = tmp_path / "skeleton.csv"
    skeleton.write_skeleton(path, lines)
    return path


def _fill(lines: list[skeleton.Line], values: dict[int, tuple[str, str]]) -> list[skeleton.Line]:
    from dataclasses import replace

    return [
        replace(x, value=values[x.post_id][0], evidence=values[x.post_id][1], filled_by="hand")
        if x.post_id in values
        else x
        for x in lines
    ]


PAGE = "https://example.test/page/{}"


def test_manual_file_refuses_a_skeleton_left_partly_open(tmp_path: Path) -> None:
    lines, _ = _build(tmp_path, FakeReader())
    filled = _fill(lines, {YESNO: ("yes", PAGE.format(YESNO))})
    path = _write(tmp_path, filled)
    with Ledger.open(tmp_path / "shadow.sqlite", FixedClock(NOW)) as ledger:
        with pytest.raises(AugurError, match=rf"without a resolution: post\(s\) {BTC};"):
            resolve_manual_file(ledger, path, ROUND)
        assert ledger.connection.execute("SELECT COUNT(*) FROM resolutions").fetchone()[0] == 0


def test_manual_file_refuses_a_skeleton_line_without_evidence(tmp_path: Path) -> None:
    lines, _ = _build(tmp_path, FakeReader())
    filled = _fill(lines, {YESNO: ("yes", PAGE.format(YESNO)), BTC: ("61254", "")})
    path = _write(tmp_path, filled)
    with Ledger.open(tmp_path / "shadow.sqlite", FixedClock(NOW)) as ledger:
        with pytest.raises(AugurError, match=f"post {BTC} needs an evidence URL"):
            resolve_manual_file(ledger, path, ROUND)
        assert ledger.connection.execute("SELECT COUNT(*) FROM resolutions").fetchone()[0] == 0


def test_a_filled_skeleton_is_written_and_counted(tmp_path: Path) -> None:
    lines, forecast = _build(tmp_path, FakeReader())
    filled = _fill(lines, {YESNO: ("yes", PAGE.format(YESNO)), BTC: ("61254", PAGE.format(BTC))})
    path = _write(tmp_path, filled)
    counts = skeleton.count(skeleton.read_skeleton(path), forecast)
    assert (counts.code, counts.hand, counts.open, counts.open_forecast) == (2, 2, 2, 0)
    with Ledger.open(tmp_path / "shadow.sqlite", FixedClock(NOW)) as ledger:
        report = resolve_manual_file(ledger, path, ROUND)
        assert sorted(m.post_id for m in report.written) == sorted(FORECAST)
        rows = dict(ledger.connection.execute("SELECT post_id, value FROM resolutions").fetchall())
    assert rows == {SPCX: "150.25", DRONES: "150.25", YESNO: "yes", BTC: "61254"}


def test_a_rerun_keeps_the_hand_filled_lines(tmp_path: Path) -> None:
    lines, _ = _build(tmp_path, None)
    kept = _fill(lines, {BTC: ("61254", PAGE.format(BTC))})
    again, _ = asyncio.run(
        skeleton.build(
            _snapshot(),
            [tmp_path / "shadow.sqlite"],
            load_registry(),
            FakeReader(),
            kept={x.post_id: x for x in kept},
        )
    )
    by = _by_post(again)
    assert (by[BTC].value, by[BTC].filled_by) == ("61254", "hand")
    assert by[SPCX].filled_by == skeleton.CODE


def test_the_skeleton_round_trips_through_its_file(tmp_path: Path) -> None:
    lines, _ = _build(tmp_path, FakeReader())
    path = _write(tmp_path, lines)
    assert skeleton.read_skeleton(path) == lines
    with path.open(encoding="utf-8") as f:
        assert next(csv.reader(f)) == list(skeleton.COLUMNS)


# -- the dated name -----------------------------------------------------------------


def test_a_bare_minibench_snapshot_is_its_dated_round_and_no_other(tmp_path: Path) -> None:
    snap = _snapshot()
    path = tmp_path / "s.json"
    check_round(snap, "minibench-2026-11-30", path)
    check_round(snap, "minibench", path)
    for other in ("minibench-2026-11-16", "minibench-2026-12-14", "fall-futureeval-2026"):
        with pytest.raises(AugurError, match=f"snapshot of minibench-2026-11-30 .*not {other}"):
            check_round(snap, other, path)
    dated = _snapshot(slug="minibench-2026-11-16")
    with pytest.raises(AugurError, match="not minibench-2026-11-30"):
        check_round(dated, "minibench-2026-11-30", path)


def test_floor_reads_the_dated_round_and_refuses_another(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = _ledger(tmp_path / "shadow.sqlite")
    path = tmp_path / "snap.json"
    path.write_text(snapshot_text(_snapshot()), encoding="utf-8")
    args = ["floor", "--ledger", str(ledger), "--standings", str(path)]
    assert main([*args, "--round", "minibench-2026-11-30"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("read as minibench-2026-11-30: ")
    assert "verdict: not yet decidable" in out
    assert main([*args, "--round", "minibench-2026-11-30", "--candidate", "blend"]) == 0
    assert main([*args, "--round", "minibench-2026-11-16"]) == 2
    assert "not minibench-2026-11-16" in capsys.readouterr().err


def test_resolve_round_refuses_a_snapshot_of_another_round(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = _ledger(tmp_path / "shadow.sqlite")
    snap = tmp_path / "snap.json"
    snap.write_text(snapshot_text(_snapshot()), encoding="utf-8")
    out = tmp_path / "skeleton.csv"
    base = ["resolve", "--ledger", str(ledger), "--standings", str(snap)]
    code = main(
        [*base, "--skeleton", "--offline", "--out", str(out), "--round", "minibench-2026-12-14"]
    )
    assert code == 2
    assert not out.exists()
    assert "not minibench-2026-12-14" in capsys.readouterr().err
    assert (
        main(
            [*base, "--skeleton", "--offline", "--out", str(out), "--round", "minibench-2026-11-30"]
        )
        == 0
    )
    assert "6 line(s): filled by the code 0, by hand 0, left open 6" in capsys.readouterr().out
    code = main([*base, "--manual-file", str(out), "--round", "minibench-2026-11-16"])
    assert code == 2
    assert "not minibench-2026-11-16" in capsys.readouterr().err


DECIDE_SHA256 = "4d39aca876756fdbd5f118a36727184ce150fdd0ae81e37a8f7bdbca5208be15"
"""The SHA-256 of the three functions on `main` before M25 (commit c8245a9)."""


def test_the_floor_rules_code_path_is_unchanged() -> None:
    """``floor.decide`` and what it calls in the module, byte for byte as registered."""
    source = "".join(inspect.getsource(f) for f in (floor.decide, floor._pool, floor._peer_average))
    assert hashlib.sha256(source.encode("utf-8")).hexdigest() == DECIDE_SHA256


# -- review fixes ---------------------------------------------------------------------


def _vintaged(key: str, transform: str) -> Match:
    return Match("vintaged", key, key, DAY, "diff", "monthly", transform=transform)


@pytest.mark.parametrize(
    ("url", "named"),
    [
        ("https://fred.stlouisfed.org/series/PCEPI", True),
        ("https://alfred.stlouisfed.org/series?seid=X&id=pcepi", True),
        ("https://fred.stlouisfed.org/series/PCEPILFE", False),
        ("https://fred.stlouisfed.org/graph/?id=PCEPILFE", False),
        ("https://example.test/series/PCEPI", False),
    ],
)
def test_a_vintaged_series_must_be_named_exactly(url: str, named: bool) -> None:
    assert skeleton.names_registry_source(_vintaged("PCEPI", "level"), [url]) is named


def test_a_computed_change_is_never_written() -> None:
    q = question_from_post(POSTS[SPCX]).model_copy(
        update={"resolution_criteria": "See https://fred.stlouisfed.org/series/PCEPI."}
    )
    reader = FakeReader()
    line = asyncio.run(
        skeleton.code_line(skeleton.Line(post_id=SPCX), q, _vintaged("PCEPI", "yoy"), reader)
    )
    assert line.is_open
    assert "read by hand" in line.note
    assert reader.asked == []


def test_a_rerun_keeps_a_line_a_person_filled_without_marking_it(tmp_path: Path) -> None:
    from dataclasses import replace

    lines, _ = _build(tmp_path, None)
    edited = [
        replace(x, value="61254", evidence=PAGE.format(BTC)) if x.post_id == BTC else x
        for x in lines
    ]
    again, _ = asyncio.run(
        skeleton.build(
            _snapshot(),
            [tmp_path / "shadow.sqlite"],
            load_registry(),
            FakeReader(),
            kept={x.post_id: x for x in edited},
        )
    )
    by = _by_post(again)
    assert (by[BTC].value, by[BTC].filled_by) == ("61254", skeleton.HAND)


def test_an_unknown_filler_is_refused(tmp_path: Path) -> None:
    from dataclasses import replace

    lines, _ = _build(tmp_path, None)
    path = _write(tmp_path, [replace(lines[0], filled_by="me")])
    with pytest.raises(AugurError, match="filled_by 'me' is not one of"):
        skeleton.read_skeleton(path)


def test_a_line_the_ledger_never_read_says_to_leave_it_open(tmp_path: Path) -> None:
    lines, _ = _build(tmp_path, FakeReader())
    assert "leave it open" in _by_post(lines)[UNPOLLED].note
    path = _write(tmp_path, _fill(lines, {UNPOLLED: ("yes", PAGE.format(UNPOLLED))}))
    with (
        Ledger.open(tmp_path / "shadow.sqlite", FixedClock(NOW)) as ledger,
        pytest.raises(AugurError, match=f"post {UNPOLLED} is not in this ledger"),
    ):
        resolve_manual_file(ledger, path, ROUND)

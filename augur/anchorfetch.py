"""M24's values and outcomes: what the anchor reads, each dated at or before an instant.

Three sources, one per registry rule (PLAN.md, ``m24-registration`` items 1
and 2):

* *quoted*: Yahoo's chart endpoint through M12's :class:`SeriesFetcher`,
  unchanged (the close of day D dated 00:00 UTC of D + 1), written as M12's
  ``series`` source;
* *vintaged*: ALFRED's keyless ``alfredgraph.csv`` at the vintage of the day
  before ``as_of`` (the series as it stood that day, never today's
  revision), dated 00:00 UTC of the day after the vintage;
* *counter*: every Wayback capture of the family's registered page stamped
  at or before ``as_of`` (the stamps are compared here, never trusted from
  the CDX query), parsed by the family's parser and merged by day, a later
  capture's value replacing an earlier one's; dated by the latest capture
  that gave a value.

Vintaged and counter values are written as one ``anchor`` source whose
excerpt lists every value as a ``YYYY-MM-DD value`` line and whose evidence
names the instant it is dated by (``dated=...``); the leakage scan checks
both (:func:`augur.leakage.scan_ledger`).

Outcomes are read the same way after the fact (:func:`AnchorFetcher.outcome`):
the target day's close, the target period in the first vintage that holds
it, and the counter's target day in the first capture after it.
"""

from __future__ import annotations

import asyncio
import csv
import html
import io
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import httpx

from augur.anchor import DAILY_WINDOW_DAYS, Fetched, Match, transform_series
from augur.clock import Clock, ensure_utc, to_iso
from augur.errors import SearchError
from augur.log import get_logger
from augur.ratelimit import RateLimiter
from augur.research.series import SeriesFetcher, SeriesMatch, to_source
from augur.research.source import DateEvidence, Source
from augur.research.wayback import cdx_timestamp, parse_capture_timestamp
from augur.research.wikipedia import USER_AGENT

log = get_logger("augur.anchorfetch")

ALFRED_URL = "https://alfred.stlouisfed.org/graph/alfredgraph.csv"
CDX_URL = "https://web.archive.org/cdx/search/cdx"
WAYBACK_ROOT = "https://web.archive.org/web/"
FETCH_DAYS = 800
"""Quoted series: the closes of the days before ``as_of`` that are asked for."""
OUTCOME_VINTAGE_DAYS = 75
"""Vintaged outcomes: the days after the open searched for the first vintage."""
SEARCHER = "anchor"
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


def dated_line(day: date, value: float) -> str:
    return f"{day.isoformat()} {value:.10g}"


def midnight_after(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=UTC)


def readable(text: str) -> bool:
    """False for a body that is still compressed: replacement or control characters in it."""
    sample = text[:4000]
    if not sample:
        return True
    bad = sum(1 for ch in sample if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\t\n\r"))
    return bad / len(sample) < 0.01


# -- parsers ---------------------------------------------------------------------------


def parse_alfred(text: str) -> list[tuple[date, float]]:
    """``observation_date,<id>_<vintage>`` rows; ``.`` (no value) rows are dropped."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or not rows[0] or rows[0][0] != "observation_date":
        raise SearchError("ALFRED returned no CSV table; retry later")
    out: list[tuple[date, float]] = []
    for row in rows[1:]:
        if len(row) < 2 or row[1].strip() in ("", "."):
            continue
        try:
            out.append((date.fromisoformat(row[0]), float(row[1])))
        except ValueError:
            continue
    return out


def parse_hormuz_csv(text: str, captured: datetime) -> dict[date, float]:
    """hormuz.now's ``api/daily.csv``: ``hormuznow_total`` by UTC day, partial days dropped."""
    found: dict[date, float] = {}
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None or "hormuznow_total" not in reader.fieldnames:
        return found
    for row in reader:
        try:
            day = date.fromisoformat(str(row.get("date_utc", "")))
            total = float(str(row.get("hormuznow_total", "")))
        except ValueError:
            continue
        if str(row.get("partial_day", "")).strip().lower() == "true":
            continue
        if midnight_after(day) <= captured:
            found[day] = total
    return found


_UA_MONTHS = {
    "січня": 1,
    "лютого": 2,
    "березня": 3,
    "квітня": 4,
    "травня": 5,
    "червня": 6,
    "липня": 7,
    "серпня": 8,
    "вересня": 9,
    "жовтня": 10,
    "листопада": 11,
    "грудня": 12,
}
_TG_MESSAGE = re.compile(
    r'<div class="tgme_widget_message_text[^"]*"[^>]*>(?P<text>.*?)</div>.*?'
    r'<time datetime="(?P<time>[^"]+)"',
    re.S,
)
_NIGHT = re.compile(r"[Уу] ніч на (\d{1,2}) (" + "|".join(_UA_MONTHS) + r")")
_DRONES = re.compile(r"(\d[\d\s]*?)\s+ударн\w*\s+БпЛА")


def parse_kpszsu(page: str, captured: datetime) -> dict[date, float]:
    """The channel preview's "У ніч на D <month>" posts: attack drones launched, by day D."""
    found: dict[date, float] = {}
    for m in _TG_MESSAGE.finditer(page):
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group("text"))))
        night = _NIGHT.search(text)
        count = _DRONES.search(text)
        if night is None or count is None:
            continue
        try:
            posted = ensure_utc(datetime.fromisoformat(m.group("time")))
        except ValueError:
            continue
        month = _UA_MONTHS[night.group(2)]
        year = posted.year - (1 if month > posted.month else 0)
        try:
            day = date(year, month, int(night.group(1)))
        except ValueError:
            continue
        if posted > captured:
            continue
        found[day] = float(re.sub(r"\s", "", count.group(1)))
    return found


PARSERS: Mapping[str, Callable[[str, datetime], dict[date, float]]] = {
    "hormuz-daily-csv": parse_hormuz_csv,
    "kpszsu-nights": parse_kpszsu,
}


# -- the fetcher ------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    value: float | None
    evidence: str
    read_at: datetime
    day: date | None = None
    """The day (or the period's first day) the value is the source's figure for."""


class AnchorFetcher:
    """Values as of an instant and outcomes after it, for every registry rule."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        clock: Clock,
        *,
        limiter: RateLimiter | None = None,
        alfred_url: str = ALFRED_URL,
        cdx_url: str = CDX_URL,
        wayback_root: str = WAYBACK_ROOT,
        yahoo: SeriesFetcher | None = None,
        retries: int = 3,
        backoff_s: float = 5.0,
    ) -> None:
        self._retries = retries
        self._backoff_s = backoff_s
        self._http = http
        self._clock = clock
        self._limiter = limiter or RateLimiter(rate_per_second=1.0, burst=2, max_concurrent=1)
        self._alfred_url = alfred_url
        self._cdx_url = cdx_url
        self._root = wayback_root
        self._yahoo = yahoo or SeriesFetcher(http, clock)
        self._pages: dict[tuple[str, str], str | None] = {}

    async def _get(self, url: str, params: dict[str, str] | None = None) -> httpx.Response:
        """GET through the limiter; a 429, a 5xx or a dropped connection is tried again."""
        problem = "no attempt made"
        for attempt in range(self._retries + 1):
            if attempt:
                await asyncio.sleep(self._backoff_s * 2 ** (attempt - 1))
            async with self._limiter.acquire():
                try:
                    response = await self._http.get(
                        url, params=params, headers={"User-Agent": USER_AGENT}, timeout=30.0
                    )
                except httpx.HTTPError as exc:
                    problem = type(exc).__name__
                    continue
            if response.status_code in _RETRY_STATUSES:
                problem = f"HTTP {response.status_code}"
                continue
            return response
        raise SearchError(
            f"GET {url} failed ({problem}) after {self._retries + 1} tries; retry later"
        )

    async def fetch(self, match: Match, as_of: datetime) -> Fetched:
        as_of = ensure_utc(as_of)
        if match.rule == "quoted":
            return await self._quoted(match, as_of)
        if match.rule == "vintaged":
            return await self._vintaged(match, as_of)
        return await self._counter(match, as_of)

    # -- quoted ---------------------------------------------------------------------

    async def _symbol(self, match: Match) -> str:
        if not match.resolve:
            return match.key
        found = await self._yahoo.resolve(SeriesMatch(match.key, None, match.target, "ticker"))
        if found is None:
            raise SearchError(f"{match.key}: no Yahoo symbol found for it")
        return found

    async def _quoted(self, match: Match, as_of: datetime) -> Fetched:
        symbol = await self._symbol(match)
        series = await self._yahoo.fetch(symbol, as_of, start=as_of - timedelta(days=FETCH_DAYS))
        if not series.observations:
            raise SearchError(f"{symbol}: no close dated at or before {to_iso(as_of)}")
        source = to_source(series, match.key, keep=len(series.observations))
        return Fetched(tuple((o.day, o.close) for o in series.observations), source)

    # -- vintaged -------------------------------------------------------------------

    async def _vintage(self, series: str, vintage: date) -> list[tuple[date, float]]:
        params = {"id": series, "vintage_date": vintage.isoformat()}
        response = await self._get(self._alfred_url, params)
        if response.status_code != 200:
            raise SearchError(f"ALFRED {series} at {vintage}: HTTP {response.status_code}")
        return parse_alfred(response.text)

    async def _vintaged(self, match: Match, as_of: datetime) -> Fetched:
        vintage = (as_of - timedelta(days=1)).date()
        levels = await self._vintage(match.key, vintage)
        values = transform_series(levels, match.transform, match.frequency)
        if not values:
            raise SearchError(f"{match.key}: ALFRED's {vintage} vintage holds no value")
        dated = midnight_after(vintage)
        url = f"{self._alfred_url}?id={match.key}&vintage_date={vintage.isoformat()}"
        excerpt = "\n".join(
            [
                f"{match.label} ({match.key}, {match.transform}) as ALFRED's vintage of "
                f"{vintage.isoformat()} stood; dated 00:00 UTC of the day after the vintage. "
                f"{len(values)} values:",
                *(dated_line(d, v) for d, v in values),
            ]
        )
        source = Source.build(
            searcher=SEARCHER,
            query=match.key,
            url=url,
            title=f"{match.label}, ALFRED vintage {vintage.isoformat()}",
            excerpt=excerpt,
            published_at=dated,
            retrieved_at=self._clock.now(),
            as_of=as_of,
            date_evidence=DateEvidence.ARCHIVE_CAPTURE,
            evidence_detail=f"alfred vintage={vintage.isoformat()} dated={to_iso(dated)}",
        )
        return Fetched(tuple(values), source)

    # -- counters -------------------------------------------------------------------

    async def captures(
        self, url: str, *, start: datetime | None, end: datetime
    ) -> list[tuple[datetime, str]]:
        """Successful captures of ``url`` stamped in ``[start, end]``, oldest first."""
        params = {
            "url": url,
            "to": cdx_timestamp(end),
            "output": "json",
            "filter": "statuscode:200",
            "collapse": "digest",
            "fl": "timestamp,original",
        }
        if start is not None:
            params["from"] = cdx_timestamp(start)
        response = await self._get(self._cdx_url, params)
        if response.status_code != 200:
            raise SearchError(f"Wayback CDX for {url}: HTTP {response.status_code}")
        try:
            rows: Any = response.json() if response.text.strip() else []
        except ValueError:
            raise SearchError(f"Wayback CDX for {url} returned a body that is not JSON") from None
        found: list[tuple[datetime, str]] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, list) or not row:
                continue
            stamp = str(row[0])
            at = parse_capture_timestamp(stamp)
            if at is None or at > end or (start is not None and at < start):
                continue
            found.append((at, stamp))
        found.sort()
        return found

    async def _page(self, url: str, stamp: str) -> str | None:
        key = (url, stamp)
        if key not in self._pages:
            response = await self._get(f"{self._root}{stamp}id_/{url}")
            text = response.text if response.status_code == 200 else None
            if text is not None and not readable(text):
                # A body still encoded (an encoding the client cannot undo) would parse as
                # "no values" without a word; it is dropped loudly instead.
                log.warning(
                    "anchor_capture_undecodable",
                    url=url,
                    capture=stamp,
                    encoding=response.headers.get("content-encoding", ""),
                )
                text = None
            self._pages[key] = text
        return self._pages[key]

    async def _counter_values(
        self, match: Match, captures: list[tuple[datetime, str]]
    ) -> tuple[dict[date, float], list[str]]:
        parser = PARSERS[match.parser]
        merged: dict[date, float] = {}
        used: list[str] = []
        for at, stamp in captures:
            page = await self._page(match.url, stamp)
            if page is None:
                continue
            values = parser(page, at)
            if values:
                merged.update(values)
                used.append(stamp)
        return merged, used

    async def _counter(self, match: Match, as_of: datetime) -> Fetched:
        # Only captures that can hold a value inside the CDF's window are read; an older
        # capture holds only values older than the window (and the channel has thousands).
        start = as_of - timedelta(days=DAILY_WINDOW_DAYS)
        captures = await self.captures(match.url, start=start, end=as_of)
        merged, used = await self._counter_values(match, captures)
        if not merged:
            raise SearchError(
                f"{match.key}: none of {len(captures)} captures of {match.url} at or before "
                f"{to_iso(as_of)} holds a value"
            )
        dated = max(parse_capture_timestamp(s) or as_of for s in used)
        values = sorted(merged.items())
        excerpt = "\n".join(
            [
                f"{match.label}: {len(values)} values read from {len(used)} Wayback captures of "
                f"{match.url} stamped at or before {to_iso(as_of)}, a later capture's value "
                "replacing an earlier one's:",
                *(dated_line(d, v) for d, v in values),
            ]
        )
        source = Source.build(
            searcher=SEARCHER,
            query=match.key,
            url=f"{self._root}{used[-1]}/{match.url}",
            title=f"{match.label}, Wayback captures",
            excerpt=excerpt,
            published_at=dated,
            retrieved_at=self._clock.now(),
            as_of=as_of,
            date_evidence=DateEvidence.ARCHIVE_CAPTURE,
            evidence_detail=(
                f"dated={to_iso(dated)} captures={len(used)} first={used[0]} last={used[-1]}"
            ),
        )
        return Fetched(tuple(values), source)

    # -- outcomes -------------------------------------------------------------------

    async def outcome(self, match: Match, opened: datetime) -> Outcome:
        """The value the source published for ``match.target``, read now; ``None`` if absent."""
        now = self._clock.now()
        if match.rule == "quoted":
            symbol = await self._symbol(match)
            series = await self._yahoo.fetch(
                symbol,
                now,
                start=datetime.combine(match.target, time(), tzinfo=UTC) - timedelta(days=7),
            )
            for o in series.observations:
                if o.day == match.target:
                    return Outcome(o.close, f"{series.url} close of {o.day}", now, o.day)
            return Outcome(None, f"{symbol}: no close on {match.target}", now)
        if match.rule == "vintaged":
            day = ensure_utc(opened).date()
            last = day + timedelta(days=OUTCOME_VINTAGE_DAYS)
            while day <= min(last, now.date()):
                values = dict(
                    transform_series(
                        await self._vintage(match.key, day), match.transform, match.frequency
                    )
                )
                if match.target in values:
                    url = f"{self._alfred_url}?id={match.key}&vintage_date={day.isoformat()}"
                    return Outcome(
                        values[match.target], f"{url} (first vintage holding it)", now, match.target
                    )
                day += timedelta(days=1)
            return Outcome(None, f"{match.key}: no vintage to {last} holds {match.target}", now)
        start = midnight_after(match.target)
        for at, stamp in await self.captures(match.url, start=start, end=now):
            page = await self._page(match.url, stamp)
            if page is None:
                continue
            value = PARSERS[match.parser](page, at).get(match.target)
            if value is not None:
                return Outcome(value, f"{self._root}{stamp}/{match.url}", now, match.target)
        if match.parser == "hormuz-daily-csv":
            response = await self._get(match.url)
            if response.status_code == 200:
                value = parse_hormuz_csv(response.text, now).get(match.target)
                if value is not None:
                    return Outcome(
                        value, f"{match.url} (live, fetched {to_iso(now)})", now, match.target
                    )
        return Outcome(None, f"{match.url}: no capture after {match.target} holds it", now)

"""``augur resolve --skeleton``: a round's resolution file, one line per question (M25).

A bot token sees no resolution and, once a question has closed, none of its
text either, so the round's resolutions are read by hand from each question's
own page and entered through ``augur resolve --manual-file``. This module
writes that file's skeleton from what the shadow ledger recorded while the
questions were open:

* one line per post of the round's standings snapshot, in post order, with the
  question's id, type, title, range, scheduled resolution time, the resolution
  criteria and the first source URL they name (Metaculus's own FAQ links
  skipped);
* ``value`` and ``evidence`` empty, except where M24's frozen registry reads
  the outcome from the very source the question names (a quoted series whose
  page is Yahoo's, an ALFRED series named through FRED or ALFRED, a counter
  whose page is named): there the code reads the outcome through
  :class:`augur.anchorfetch.AnchorFetcher` and writes it with
  ``filled_by = code``;
* a value is written only when it is the source's figure for the day the
  question names, and that day lies between the question's open and its
  scheduled resolution; any other value is left out and the line says why.
  A year-over-year or month-over-month figure the registry computes from
  index levels is never written: the source publishes its own rounded one.

A person fills every other line from the page the question names, with that
page as the evidence URL and ``filled_by = hand``. Re-running the skeleton
keeps every line of the file it overwrites that holds a value or evidence
not written by the code (marked ``hand`` if it was left unmarked), so it can be run again
once more outcomes are public. ``--manual-file`` reads the skeleton as it reads
a three-column file: a line whose value and evidence are both empty is left
open, and the file is refused while any question the ledger forecast is open.
"""

from __future__ import annotations

import csv
import io
import itertools
import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qs, urlsplit

from augur.anchor import Match, Registry, match_title
from augur.anchorfetch import Outcome
from augur.clock import ensure_utc, to_iso
from augur.errors import AugurError
from augur.questions import Question, question_from_post
from augur.standings import RoundStandings, dated_name

COLUMNS: tuple[str, ...] = (
    "post_id",
    "value",
    "evidence",
    "filled_by",
    "question_id",
    "type",
    "title",
    "range",
    "resolves",
    "resolution_source",
    "resolution_criteria",
    "note",
)
"""The skeleton's header; its first three columns are ``--manual-file``'s."""

CODE = "code"
HAND = "hand"
FILLERS = ("", CODE, HAND)

_URL = re.compile(r"https?://[^\s)\]\"'<>]+")
_SKIPPED_HOSTS = ("metaculus.com",)


class OutcomeReader(Protocol):
    """What reads an outcome from a registry rule's source (:class:`AnchorFetcher`)."""

    async def outcome(self, match: Match, opened: datetime) -> Outcome: ...


@dataclass(frozen=True)
class Line:
    post_id: int
    value: str = ""
    evidence: str = ""
    filled_by: str = ""
    question_id: str = ""
    type: str = ""
    title: str = ""
    range: str = ""
    resolves: str = ""
    resolution_source: str = ""
    resolution_criteria: str = ""
    note: str = ""

    def cells(self) -> list[str]:
        return [str(getattr(self, c)) for c in COLUMNS]

    @property
    def is_open(self) -> bool:
        return not self.value and not self.evidence


@dataclass(frozen=True)
class Counts:
    lines: int
    code: int
    hand: int
    open: int
    open_forecast: int
    """Open lines whose question the ledger holds an Augur or template forecast for."""

    def line(self) -> str:
        return (
            f"{self.lines} line(s): filled by the code {self.code}, by hand {self.hand}, "
            f"left open {self.open} ({self.open_forecast} of them forecast, so "
            "--manual-file refuses the file until they are filled)"
        )


def source_urls(text: str) -> list[str]:
    """The URLs ``text`` names, in order, without Metaculus's own links."""
    found: list[str] = []
    for url in _URL.findall(text):
        url = url.rstrip(".,;:")
        if any(host in url for host in _SKIPPED_HOSTS) or url in found:
            continue
        found.append(url)
    return found


def _bare(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url).rstrip("/").lower()


def names_registry_source(match: Match, urls: Sequence[str]) -> bool:
    """Whether the question names, as its resolution source, the page the rule reads."""
    bare = [_bare(u) for u in urls]
    if match.rule == "quoted":
        # A ticker the registry looks up (``resolve``) counts only when the page names it.
        symbol = match.key.lower()
        return any(
            b.startswith("finance.yahoo.com/quote/")
            and b.removeprefix("finance.yahoo.com/quote/").split("/")[0] == symbol
            for b in bare
        )
    if match.rule == "vintaged":
        return any(_names_series(u, match.key) for u in urls)
    page = _bare(match.url)
    return any(b == page or b.startswith(page + "/") for b in bare)


def _names_series(url: str, series: str) -> bool:
    """A FRED or ALFRED URL naming exactly ``series`` (``/series/ID`` or ``?id=ID``)."""
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.")
    if host not in ("fred.stlouisfed.org", "alfred.stlouisfed.org"):
        return False
    wanted = series.upper()
    segments = [s for s in parts.path.split("/") if s]
    after_series = any(
        a.lower() == "series" and b.upper() == wanted for a, b in itertools.pairwise(segments)
    )
    ids = [v.upper() for k, vs in parse_qs(parts.query).items() if k == "id" for v in vs]
    return after_series or wanted in ids


def _range(q: Question) -> str:
    if q.type == "binary":
        return "yes | no"
    if q.type == "multiple_choice":
        return " | ".join(q.options or [])
    if q.scaling is None:
        return ""
    lo = "open" if q.scaling.open_lower_bound else "closed"
    hi = "open" if q.scaling.open_upper_bound else "closed"
    return f"{q.scaling.range_min:g} ({lo}) to {q.scaling.range_max:g} ({hi})"


def _value_text(value: float) -> str:
    return f"{value:.10g}"


def ledger_questions(paths: Sequence[Path]) -> tuple[dict[int, Question], set[int]]:
    """Each post's latest recorded question, and the posts holding an Augur aggregate
    (any run mode but ``unrestricted``) or a template reference row."""
    latest: dict[int, tuple[str, Question]] = {}
    forecast: set[int] = set()
    for path in paths:
        if not path.exists():
            raise AugurError(f"no ledger at {path}; give the shadow ledger with --ledger")
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
            post_of: dict[int, int] = {}
            for post_id, qid, payload, at in conn.execute(
                "SELECT post_id, question_id, payload_json, recorded_at FROM questions "
                "ORDER BY recorded_at, rowid"
            ):
                post_of[int(qid)] = int(post_id)
                try:
                    q = question_from_post(json.loads(payload))
                except ValueError:
                    continue
                held = latest.get(int(post_id))
                if held is None or str(at) >= held[0]:
                    latest[int(post_id)] = (str(at), q)
            for (qid,) in conn.execute(
                "SELECT DISTINCT f.question_id FROM forecasts f JOIN runs r "
                "ON r.run_id = f.run_id WHERE f.kind = 'aggregate' AND r.mode != 'unrestricted'"
            ):
                if int(qid) in post_of:
                    forecast.add(post_of[int(qid)])
            for qid, post_id in conn.execute(
                "SELECT DISTINCT question_id, post_id FROM reference_forecasts "
                "WHERE forecaster = 'template'"
            ):
                forecast.add(post_of.get(int(qid), int(post_id)))
    return {p: q for p, (_, q) in latest.items()}, forecast


def _base_line(post_id: int, title: str, q: Question | None) -> Line:
    if q is None:
        return Line(
            post_id=post_id,
            title=title,
            note="not in the ledger (no tick read it while it was open): leave it open; "
            "--manual-file refuses a line for a question the ledger does not hold",
        )
    urls = source_urls(q.resolution_criteria)
    return Line(
        post_id=post_id,
        question_id=str(q.question_id),
        type=q.type,
        title=q.title,
        range=_range(q),
        resolves="" if q.scheduled_resolve_time is None else to_iso(q.scheduled_resolve_time),
        resolution_source=urls[0] if urls else "",
        resolution_criteria=" ".join(q.resolution_criteria.split()),
    )


def day_problem(q: Question, match: Match, outcome_day: date | None) -> str | None:
    """Why a value read for ``match`` may not be written for ``q``, or ``None``."""
    opened = ensure_utc(q.open_time).date()
    if q.scheduled_resolve_time is None:
        return "the question has no scheduled resolution time to check the day against"
    resolves = ensure_utc(q.scheduled_resolve_time).date()
    if not opened <= match.target <= resolves:
        return (
            f"the registry's day {match.target} is outside the question's window "
            f"({opened} to {resolves})"
        )
    if outcome_day != match.target:
        shown = "no day" if outcome_day is None else str(outcome_day)
        return f"the source's value is dated {shown}, not the question's day {match.target}"
    return None


async def code_line(base: Line, q: Question, match: Match, reader: OutcomeReader) -> Line:
    """``base`` with the code's value, or with a note saying why it stays open."""
    urls = source_urls(q.resolution_criteria)
    described = match.describe()
    if not names_registry_source(match, urls):
        named = urls[0] if urls else "no URL"
        return replace(
            base,
            note=f"registry: {described}; the question names {named}, not the registry's "
            "source, so it is read by hand",
        )
    if match.rule == "vintaged" and match.transform != "level":
        return replace(
            base,
            note=f"registry: {described}; the registry computes a {match.transform} figure from "
            "index levels, not the figure the source publishes, so it is read by hand",
        )
    early = day_problem(q, match, match.target)
    if early is not None:
        return replace(base, note=f"registry: {described}; {early}")
    try:
        found = await reader.outcome(match, q.open_time)
    except AugurError as exc:
        return replace(base, note=f"registry: {described}; not read ({exc})")
    if found.value is None:
        return replace(base, note=f"registry: {described}; not published yet ({found.evidence})")
    problem = day_problem(q, match, found.day)
    if problem is not None:
        return replace(base, note=f"registry: {described}; not written: {problem}")
    evidence = next(iter(_URL.findall(found.evidence)), "")
    if not evidence:
        return replace(base, note=f"registry: {described}; no URL in {found.evidence!r}")
    return replace(
        base,
        value=_value_text(found.value),
        evidence=evidence,
        filled_by=CODE,
        note=f"registry: {described}; {found.evidence}; read {to_iso(found.read_at)}",
    )


def read_skeleton(path: Path) -> list[Line]:
    """The lines of a skeleton file (header :data:`COLUMNS`)."""
    reader = csv.reader(io.StringIO(path.read_text(encoding="utf-8")))
    header = next(reader, None)
    if header is None or tuple(h.strip() for h in header) != COLUMNS:
        raise AugurError(f"{path} is not a resolution skeleton (header {','.join(COLUMNS)})")
    lines: list[Line] = []
    for cells in reader:
        if not any(c.strip() for c in cells):
            continue
        if len(cells) != len(COLUMNS):
            raise AugurError(f"{path} line {reader.line_num}: {len(cells)} fields, not 12")
        where = f"{path} line {reader.line_num}"
        body = dict(zip(COLUMNS, (c.strip() for c in cells), strict=True))
        post = body.pop("post_id")
        if not post.isdigit():
            raise AugurError(f"{where}: post_id {post!r} is not a number")
        if body["filled_by"] not in FILLERS:
            raise AugurError(
                f"{where}: filled_by {body['filled_by']!r} is not one of code, hand or empty"
            )
        lines.append(Line(post_id=int(post), **body))
    return lines


def write_skeleton(path: Path, lines: Iterable[Line]) -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    for line in lines:
        writer.writerow(line.cells())
    path.write_text(buffer.getvalue(), encoding="utf-8")


def count(lines: Sequence[Line], forecast: Iterable[int]) -> Counts:
    held = set(forecast)
    return Counts(
        lines=len(lines),
        code=sum(1 for x in lines if not x.is_open and x.filled_by == CODE),
        hand=sum(1 for x in lines if not x.is_open and x.filled_by != CODE),
        open=sum(1 for x in lines if x.is_open),
        open_forecast=sum(1 for x in lines if x.is_open and x.post_id in held),
    )


async def build(
    snapshot: RoundStandings,
    ledger_paths: Sequence[Path],
    registry: Registry,
    reader: OutcomeReader | None,
    *,
    kept: Mapping[int, Line] | None = None,
    progress: Callable[[str], None] | None = None,
) -> tuple[list[Line], set[int]]:
    """The skeleton's lines for every post of the snapshot, and the posts forecast.

    ``reader`` ``None`` reads nothing (every line open). ``kept`` holds lines a
    person filled earlier (``filled_by = hand``); they are carried over as they
    are and the code does not read their question.
    """
    questions, forecast = ledger_questions(ledger_paths)
    lines: list[Line] = []
    for rq in sorted(snapshot.questions, key=lambda r: r.post_id):
        q = questions.get(rq.post_id)
        base = _base_line(rq.post_id, rq.title, q)
        held = (kept or {}).get(rq.post_id)
        if held is not None and held.filled_by != CODE and not held.is_open:
            # Whatever a person wrote is kept, marked or not; only the code's lines are re-read.
            lines.append(held if held.filled_by == HAND else replace(held, filled_by=HAND))
            continue
        line = base
        if q is not None and q.type in ("numeric", "discrete"):
            match = match_title(q.title, registry)
            if match is not None:
                if reader is None:
                    line = replace(base, note=f"registry: {match.describe()}; not read (offline)")
                else:
                    line = await code_line(base, q, match, reader)
                if progress is not None:
                    progress(f"  {rq.post_id}: {line.value or 'open'} ({line.note})")
        lines.append(line)
    return lines, forecast


def round_label(snapshot: RoundStandings) -> str:
    return f"{dated_name(snapshot.round)} (project {snapshot.round.id})"

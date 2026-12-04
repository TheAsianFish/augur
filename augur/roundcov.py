"""How much of a round the shadow schedule reached, by the day each question opened (M17).

``augur floor --round R --ledger L --by-day``: for each UTC day a question of the round
opened, the questions that opened and how many of them the ledgers hold an Augur
aggregate, a template, a ``stat`` and a ``blend`` row for, and all four. It counts; it
decides nothing (the floor rule is ``augur floor`` without ``--by-day``).

A question's opening day is the snapshot's ``opens_at`` (snapshots written from M17 on),
else the ``open_time`` a ledger recorded for it, else ``unknown``.

A round that is not MiniBench (M22: Fall FutureEval) is read from *the switch*, the first
time a ledger holds a run of its project: questions that opened before it are one line
(``before switch``), never per-day misses, since no tick was sent there yet.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from augur.standings import RoundQuestion, RoundStandings

UNKNOWN = "unknown"
BEFORE = "before switch"
TOTAL = "total"
ROLES = ("augur", "template", "stat", "blend")
MINIBENCH = "minibench"
READER_SUFFIX = "+reader"
ANCHOR_SUFFIX = "+anchor"
# Each round that is not MiniBench, by slug: its project id (the poll names it by id).
PROJECTS = {"fall-futureeval-2026": "33121"}
# The template's calls are not in the ledger: the poll counts each template forecast
# at this many (scripts/poll.py, AUGUR_SHADOW_TEMPLATE_CALLS's default).
TEMPLATE_CALLS = 15


def is_minibench(slug: str) -> bool:
    return slug == MINIBENCH or slug.startswith(MINIBENCH + "-")


def project(tournament: str) -> str:
    """The project a run's tournament names: M16's reader suffix and M24's anchor suffix
    dropped, every MiniBench slug as ``minibench``, a registered round's slug as its
    project id."""
    name = tournament.removesuffix(READER_SUFFIX).removesuffix(ANCHOR_SUFFIX)
    return MINIBENCH if is_minibench(name) else PROJECTS.get(name, name)


def round_keys(slug: str, snapshot: RoundStandings | None = None) -> frozenset[str]:
    """The tournament names a run of this round may carry: its slug and project id."""
    keys = {slug}
    if slug in PROJECTS:
        keys.add(PROJECTS[slug])
    if snapshot is not None:
        keys.update({snapshot.round.slug, str(snapshot.round.id)})
    return frozenset(keys)


def _instant(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def first_run(paths: Sequence[Path], keys: frozenset[str]) -> datetime | None:
    """When the ledgers' first run of the round's project started, if any."""
    first: datetime | None = None
    for path in paths:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
            if not _has_table(conn, "runs"):
                continue
            for started, tournament in conn.execute("SELECT started_at, tournament FROM runs"):
                at = _instant(str(started))
                if project(str(tournament)) in keys and at is not None:
                    first = at if first is None else min(first, at)
    return first


def calls_by_day(paths: Sequence[Path]) -> list[dict[str, int | str]]:
    """Per UTC day and project: the ledgers' model calls (each ``call_id`` once), the
    template forecasts recorded that day, and the day's calls with the template's counted
    at ``TEMPLATE_CALLS`` each (an estimate)."""
    calls: dict[str, tuple[str, str]] = {}
    templates: dict[str, tuple[str, int]] = {}
    tournament_of: dict[int, str] = {}
    for path in paths:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
            if not _has_table(conn, "runs"):
                continue
            runs = dict(conn.execute("SELECT run_id, tournament FROM runs").fetchall())
            for qid, run_id in conn.execute("SELECT question_id, run_id FROM questions"):
                if run_id in runs:
                    tournament_of.setdefault(int(qid), project(str(runs[run_id])))
            for call_id, run_id, started in conn.execute(
                "SELECT call_id, run_id, started_at FROM llm_calls"
            ):
                calls.setdefault(
                    str(call_id), (utc_day(str(started)), project(str(runs.get(run_id, "?"))))
                )
            if _has_table(conn, "reference_forecasts"):
                for ref_id, qid, recorded in conn.execute(
                    "SELECT reference_id, question_id, recorded_at FROM reference_forecasts "
                    "WHERE forecaster = 'template'"
                ):
                    templates.setdefault(str(ref_id), (utc_day(str(recorded)), int(qid)))
    table: dict[tuple[str, str], list[int]] = {}
    for day, name in calls.values():
        table.setdefault((day, name), [0, 0])[0] += 1
    for day, qid in templates.values():
        table.setdefault((day, tournament_of.get(qid, "?")), [0, 0])[1] += 1
    return [
        {
            "day": day,
            "project": name,
            "augur_calls": n,
            "templates": k,
            "calls": n + TEMPLATE_CALLS * k,
        }
        for (day, name), (n, k) in sorted(table.items())
    ]


@dataclass
class DayRow:
    day: str
    opened: int = 0
    held: dict[str, int] = field(default_factory=lambda: dict.fromkeys(ROLES, 0))
    all_four: int = 0

    def line(self) -> str:
        cells = ", ".join(f"{role} {self.held[role]}" for role in ROLES)
        return f"{self.day}: opened {self.opened}; {cells}; all four {self.all_four}"


def utc_day(stamp: str | None) -> str:
    """The UTC calendar day of an ISO 8601 instant (naive read as UTC); empty if unreadable."""
    if not stamp:
        return ""
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).date().isoformat()


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def held_posts(paths: Sequence[Path]) -> tuple[dict[str, set[int]], dict[int, str]]:
    """Post ids holding each role's row, and each post's recorded opening day.

    Keyed by post, as the floor rule reads a round (its snapshot lists posts)."""
    held: dict[str, set[int]] = {role: set() for role in ROLES}
    opened: dict[int, str] = {}
    post_of: dict[int, int] = {}
    augur: set[int] = set()
    for path in paths:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
            if _has_table(conn, "questions"):
                for qid, post_id, open_time in conn.execute(
                    "SELECT question_id, post_id, open_time FROM questions"
                ):
                    post_of.setdefault(int(qid), int(post_id))
                    day = utc_day(str(open_time) if open_time else None)
                    if day:
                        opened.setdefault(int(post_id), day)
            if _has_table(conn, "forecasts"):
                for (qid,) in conn.execute(
                    "SELECT DISTINCT f.question_id FROM forecasts f "
                    "JOIN runs r ON r.run_id = f.run_id "
                    "WHERE f.kind = 'aggregate' AND r.mode != 'unrestricted'"
                ):
                    augur.add(int(qid))
            if _has_table(conn, "reference_forecasts"):
                for post_id, who in conn.execute(
                    "SELECT DISTINCT post_id, forecaster FROM reference_forecasts "
                    "WHERE forecaster IN ('template', 'stat', 'blend')"
                ):
                    held[str(who)].add(int(post_id))
    held["augur"] = {post_of[q] for q in augur if q in post_of}
    return held, opened


def opened_at(question: RoundQuestion, recorded: dict[int, str]) -> tuple[str, datetime | None]:
    """A question's opening day and instant: the snapshot's ``opens_at``, else the day a
    ledger recorded (no instant), else ``unknown``."""
    at = _instant(question.opens_at)
    if at is not None:
        return at.astimezone(UTC).date().isoformat(), at
    return recorded.get(question.post_id, "") or UNKNOWN, None


def before_switch(
    question: RoundQuestion, recorded: dict[int, str], switch: datetime | None
) -> bool:
    """Whether a question opened before the switch (always, with no switch yet). One with
    no ``opens_at`` is never before it: it keeps a row of its own."""
    _, at = opened_at(question, recorded)
    if at is None:
        return False
    return switch is None or at < switch


def by_day(
    snapshot: RoundStandings,
    ledger_paths: Sequence[Path],
    *,
    cut: bool = False,
    switch: datetime | None = None,
) -> list[DayRow]:
    """One row per opening day, in day order (``unknown`` last), then a ``total`` row.

    With ``cut`` (a round that is not MiniBench), the questions that opened before
    ``switch`` (all of them, with no switch) are one ``before switch`` row, first, and
    the total counts only the others."""
    held, recorded = held_posts(ledger_paths)
    rows: dict[str, DayRow] = {}
    total = DayRow(TOTAL)
    before = DayRow(BEFORE)
    for q in snapshot.questions:
        day, at = opened_at(q, recorded)
        if cut and at is None:
            day = UNKNOWN  # registration item 3: no opens_at is a row of its own
        early = cut and before_switch(q, recorded, switch)
        row = before if early else rows.setdefault(day, DayRow(day))
        has = {role: q.post_id in held[role] for role in ROLES}
        for r in (row,) if early else (row, total):
            r.opened += 1
            for role in ROLES:
                r.held[role] += has[role]
            r.all_four += all(has.values())
    ordered = sorted(rows.values(), key=lambda r: (r.day == UNKNOWN, r.day))
    return [*([before] if cut else []), *ordered, total]


def lines(snapshot: RoundStandings, ledger_paths: Sequence[Path]) -> list[str]:
    slug = snapshot.round.slug
    head = (
        f"{slug} (snapshot {snapshot.fetched_at:%Y-%m-%dT%H:%MZ}): questions "
        "by the UTC day they opened, and how many the ledgers hold each row for "
        "(a count, not a verdict)"
    )
    if is_minibench(slug):
        return [head, *(f"  {row.line()}" for row in by_day(snapshot, ledger_paths))]
    switch = first_run(ledger_paths, round_keys(slug, snapshot))
    note = (
        f"the switch (the ledgers' first {slug} run): "
        + (f"{switch:%Y-%m-%dT%H:%MZ}" if switch else "none yet, so every question is before it")
        + "; questions that opened before it are one line, never misses"
    )
    rows = by_day(snapshot, ledger_paths, cut=True, switch=switch)
    out = [head, note, *(f"  {row.line()}" for row in rows)]
    for c in calls_by_day(ledger_paths):
        out.append(
            f"  calls {c['day']} {c['project']}: {c['augur_calls']} model calls, "
            f"{c['templates']} template forecasts, about {c['calls']} in all"
        )
    return out

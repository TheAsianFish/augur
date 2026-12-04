"""M24's live arm: the numeric anchor as a reported row on a shadow tick.

PLAN.md's ``m24-registration`` item 5. A shadow tick runs ``augur anchor
--live`` as its last step, after the reader's push. On each numeric and
discrete question of the tick's ledger holding Augur's aggregate (and no
``anchor`` row in the run ledger or the shadow ledger), the registry's rule
for the title (:func:`augur.anchor.match_title`) names a series; its values as
of the question's *open* are fetched, written to the ledger as one dated
source, admitted through the leakage gate against the open instant, and only
then read by :func:`augur.anchor.anchor_cdf`. Where the arm answers, an
``anchor`` reference row is written.

The arm never calls a model, never posts and never writes to ``forecasts``;
Augur, ``stat`` and ``blend`` never read its row, and it is never the floor's
candidate (:data:`augur.floor.CANDIDATES`). Its admissions go in a run of
their own whose tournament ends in :data:`TOURNAMENT_SUFFIX`, with each
question recorded there with its open instant as the cutoff, so the ledger's
leakage triggers hold the values to the open. Every question has
:data:`PER_QUESTION_S` and the step :data:`TOTAL_S`; a failure or a timeout
costs only that question's anchor row, and every other row stays as it was.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from augur.anchor import (
    ANCHOR,
    AnchorForecast,
    Registry,
    ValueSource,
    anchor_cdf,
    load_registry,
    match_title,
)
from augur.clock import Clock, SystemClock
from augur.leakage import Admission, RunMode, admit_source
from augur.ledger import Ledger
from augur.log import get_logger
from augur.predictions import ContinuousPrediction, values_json
from augur.questions import CONTINUOUS_TYPES, Question, question_from_post
from augur.research.source import DateEvidence, Source

if TYPE_CHECKING:
    from augur.config import Settings

log = get_logger("augur.anchorlive")

PER_QUESTION_S = 30.0
"""The most one question may take (the registration's 30 s)."""
TOTAL_S = 150.0
"""The most the step may take (the registration's 150 s)."""
TOURNAMENT_SUFFIX = "+anchor"
READER_SUFFIX = "+reader"
SOURCE = "augur anchor (M24), unpublished"
MODE = RunMode.DRY_RUN
"""A shadow tick's rows are dry runs (M20 counts any other mode as a fault)."""


@dataclass(frozen=True)
class Candidate:
    """A question of the tick the arm may answer, with the run that recorded it."""

    question: Question
    payload: dict[str, Any]
    tournament: str


@dataclass
class AnchorResult:
    written: int = 0
    abstained: int = 0
    skipped: int = 0
    failed: int = 0
    lines: list[str] = field(default_factory=list)

    def add(self, line: str) -> None:
        self.lines.append(line)


# -- reading the ledgers ------------------------------------------------------------


def _anchored(path: Path | None) -> set[int]:
    """Questions holding an ``anchor`` row in the ledger at ``path`` (none if absent)."""
    if path is None or not path.exists():
        return set()
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        found = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'reference_forecasts'"
        ).fetchone()
        if found is None:
            return set()
        rows = conn.execute(
            "SELECT DISTINCT question_id FROM reference_forecasts WHERE forecaster = ?",
            (ANCHOR,),
        ).fetchall()
    return {int(r[0]) for r in rows}


def candidates(ledger: Ledger, shadow_path: Path | None) -> list[Candidate]:
    """The tick's numeric and discrete questions with Augur's aggregate and no ``anchor``
    row in either ledger, each from the latest payload the run ledger holds, soonest-closing
    first."""
    done = _questions_with_anchor(ledger) | _anchored(shadow_path)
    types = sorted(CONTINUOUS_TYPES)
    marks = ", ".join("?" for _ in types)
    rows = ledger.connection.execute(
        "SELECT q.question_id, q.payload_json, r.tournament "  # noqa: S608
        "FROM questions q JOIN runs r ON r.run_id = q.run_id "
        "WHERE r.tournament NOT LIKE ? AND r.tournament NOT LIKE ? "
        f"AND q.type IN ({marks}) AND EXISTS (SELECT 1 FROM forecasts f "
        "WHERE f.run_id = q.run_id AND f.question_id = q.question_id AND f.kind = 'aggregate') "
        "ORDER BY q.recorded_at, q.rowid",
        ("%" + READER_SUFFIX, "%" + TOURNAMENT_SUFFIX, *types),
    ).fetchall()
    latest: dict[int, tuple[str, str]] = {}
    for qid, payload, tournament in rows:
        latest[int(qid)] = (str(payload), str(tournament))
    found: list[Candidate] = []
    for qid, (payload, tournament) in latest.items():
        if qid in done:
            continue
        try:
            post = json.loads(payload)
            q = question_from_post(post)
        except (ValueError, KeyError, TypeError) as exc:
            log.warning("anchor_unparsable_payload", question_id=qid, error=str(exc))
            continue
        found.append(Candidate(q, post, tournament))
    found.sort(key=lambda c: (c.question.scheduled_close_time, c.question.question_id))
    return found


def _questions_with_anchor(ledger: Ledger) -> set[int]:
    rows = ledger.connection.execute(
        "SELECT DISTINCT question_id FROM reference_forecasts WHERE forecaster = ?", (ANCHOR,)
    ).fetchall()
    return {int(r[0]) for r in rows}


def admit(source: Source, open_time: datetime) -> Admission:
    """The leakage gate against the open, and stricter than a live run's: the arm reads
    nothing it cannot date, so an undated or unproven source is refused here too."""
    admission = admit_source(source, open_time, MODE)
    if admission.admitted and (
        source.published_at is None or source.date_evidence is DateEvidence.NONE
    ):
        return Admission(
            source.source_id, False, "undated or unproven: the anchor reads only dated values"
        )
    return admission


# -- the arm --------------------------------------------------------------------------


async def run_anchor(
    *,
    ledger: Ledger,
    ledger_path: Path,
    shadow_path: Path | None,
    source: ValueSource,
    clock: Clock,
    per_question_s: float = PER_QUESTION_S,
    total_s: float = TOTAL_S,
    registry: Registry | None = None,
    code_version: str = "",
) -> AnchorResult:
    """Write an ``anchor`` row on each candidate the arm answers within the time caps."""
    result = AnchorResult()
    reg = registry if registry is not None else load_registry()
    todo = candidates(ledger, shadow_path)
    result.add(f"anchor (registry {reg.sha256[:12]}) on {len(todo)} question(s) of {ledger_path}")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + total_s
    runs: dict[str, str] = {}
    for c in todo:
        q = c.question
        bound = log.bind(question_id=q.question_id, post_id=q.post_id)
        match = match_title(q.title, reg)
        if match is None:
            result.skipped += 1
            result.add(f"post {q.post_id}: not reached by the registry; no row")
            continue
        if q.scaling is None:
            result.abstained += 1
            result.add(f"post {q.post_id}: abstains, the question has no usable scaling")
            continue
        left = deadline - loop.time()
        if left <= 0:
            result.skipped += 1
            result.add(f"post {q.post_id}: skipped, the step's {total_s:g} s are spent")
            continue
        cap = min(per_question_s, left)
        try:
            async with asyncio.timeout(cap):
                fetched = await source.fetch(match, q.open_time)
        except TimeoutError:
            result.failed += 1
            bound.warning("anchor_timeout", seconds=cap)
            result.add(f"post {q.post_id}: failed, {match.describe()} took longer than {cap:g} s")
            continue
        except Exception as exc:  # one question's failure costs only its anchor row
            result.failed += 1
            reason = f"{type(exc).__name__}: {exc}"[:400]
            bound.warning("anchor_failed", error=reason)
            result.add(f"post {q.post_id}: failed, {match.describe()}: {reason}")
            continue
        try:
            run_id = runs.get(c.tournament)
            if run_id is None:
                run_id = ledger.start_run(
                    mode=MODE,
                    tournament=c.tournament + TOURNAMENT_SUFFIX,
                    provider="none",
                    model="none",
                    settings={
                        "arm": ANCHOR,
                        "registry_sha256": reg.sha256,
                        "per_question_s": per_question_s,
                        "total_s": total_s,
                        "reads": c.tournament,
                    },
                    code_version=code_version,
                )
                runs[c.tournament] = run_id
            # The question again, cut off at its open: the triggers hold the values to it.
            ledger.record_question(run_id, q, q.open_time, c.payload)
            ledger.record_source(fetched.source)
            admission = admit(fetched.source, q.open_time)
            ledger.record_admission(run_id, q.question_id, admission)
            if not admission.admitted:
                result.abstained += 1
                result.add(
                    f"post {q.post_id}: abstains, the leakage gate refused "
                    f"{fetched.source.source_id} ({admission.reason})"
                )
                continue
            arm = anchor_cdf(fetched.values, match, q.scaling)
            if not isinstance(arm, AnchorForecast):
                result.abstained += 1
                result.add(f"post {q.post_id}: abstains, {arm.reason}")
                continue
            ledger.record_reference(
                question_id=q.question_id,
                post_id=q.post_id,
                question_type=q.type,
                forecaster=ANCHOR,
                detail=f"{match.rule}: {arm.detail}",
                values=values_json(ContinuousPrediction(arm.cdf, arm.percentiles)),
                as_of=q.open_time,
                source=SOURCE,
            )
        except Exception as exc:  # a refused write costs only this question's row
            result.failed += 1
            reason = f"{type(exc).__name__}: {exc}"[:400]
            bound.warning("anchor_failed", error=reason)
            result.add(f"post {q.post_id}: failed, {reason}")
            continue
        result.written += 1
        bound.info("anchor_recorded", rule=match.rule, key=match.key)
        result.add(f"post {q.post_id} ({q.type}): anchor {match.rule}: {arm.detail}")
    return result


# -- command line ---------------------------------------------------------------------


def add_live_arguments(parser: argparse.ArgumentParser) -> None:
    """``augur anchor --live``'s arguments, on the ``anchor`` subcommand's parser."""
    parser.add_argument(
        "--live",
        action="store_true",
        help=(
            "the shadow tick's last step: an anchor reference row on each numeric and "
            "discrete question of the run ledger with Augur's aggregate (never posted)"
        ),
    )
    parser.add_argument(
        "--ledger",
        type=Path,
        help="with --live: the tick's run ledger (default AUGUR_LEDGER); with "
        "--versus-template: the shadow ledger rebuilt and resolved",
    )
    parser.add_argument(
        "--shadow-ledger",
        type=Path,
        metavar="PATH",
        help="with --live: the shadow ledger; its anchor rows are not repeated",
    )
    parser.add_argument(
        "--max-seconds",
        type=float,
        default=TOTAL_S,
        metavar="S",
        help=f"with --live: the most the step may take (default {TOTAL_S:g})",
    )


def _lines(result: AnchorResult, ledger_path: Path) -> Iterable[str]:
    yield from result.lines
    yield (
        f"ledger: {ledger_path}: {result.written} anchor row(s) written, {result.abstained} "
        f"abstained, {result.skipped} skipped, {result.failed} failed; no model call"
    )


def _exists(path: Path) -> bool:
    return path.exists()


async def live_main(args: argparse.Namespace, settings: Settings) -> int:
    """``augur anchor --live``: exits 0 whatever happens on a question."""
    ledger_path: Path = args.ledger or settings.ledger_path
    if not _exists(ledger_path):
        print(f"no run ledger at {ledger_path}: nothing for the anchor")
        return 0
    from augur.anchorfetch import AnchorFetcher
    from augur.llm.factory import default_http_client
    from augur.runner import code_version

    clock = SystemClock()
    registry = load_registry()
    async with default_http_client() as http:
        with Ledger.open(ledger_path, clock) as ledger:
            result = await run_anchor(
                ledger=ledger,
                ledger_path=ledger_path,
                shadow_path=args.shadow_ledger,
                source=AnchorFetcher(http, clock),
                clock=clock,
                total_s=float(args.max_seconds),
                registry=registry,
                code_version=code_version(),
            )
    for line in _lines(result, ledger_path):
        print(line)
    return 0

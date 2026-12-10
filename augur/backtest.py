"""Backtests: the bot's own forecasting code on resolved questions, clock pinned.

M4 runs the tokenless ForecastBench number: the forecaster draws and the
median from :mod:`augur.agents.forecaster`, with no retrieval, on each
eligible question as of its freeze date. Every call, forecast and outcome is
a ledger row in a ``backtest`` run, so ``tests/test_leakage.py`` checks the
model's release date against each question, and a run can be resumed: a
question that already has an aggregate in the ledger is not forecast again.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from augur.agents.calls import Budget, CallRecorder
from augur.agents.forecaster import MemberForecast, draw_forecasts
from augur.agents.researcher import Researcher, ResearchResult
from augur.clock import Clock, ensure_utc
from augur.config import Settings
from augur.errors import AugurError, ConfigError, LeakageError
from augur.forecastbench import FBMarketQuestion, FBQuestion
from augur.leakage import RunMode, admit_model, admit_source
from augur.ledger import Ledger
from augur.llm.endpoints import Route
from augur.llm.router import Router
from augur.log import get_logger
from augur.predictions import BinaryPrediction, aggregate, values_json
from augur.questions import Question
from augur.research.source import Searcher, Source

log = get_logger(__name__)

NO_RESEARCH_BRIEF = (
    "No research was done for this question: forecast from the question text and what "
    "you already know."
)


class PinnedClock:
    """A clock a backtest moves to each question's cutoff before forecasting it."""

    def __init__(self, instant: datetime) -> None:
        self._instant = ensure_utc(instant)

    def now(self) -> datetime:
        return self._instant

    def set(self, instant: datetime) -> None:
        self._instant = ensure_utc(instant)


@dataclass(frozen=True)
class Retrieval:
    """How a backtest arm researches each question (Q2's arms and the research loop).

    ``as_of="open"`` reads every source as of the question's open (freeze)
    instant: a backtest. ``as_of="now"`` reads them as of the moment the run
    reaches the question: Q2's leaky arm, recorded as an ``unrestricted``
    run whose cutoff is that moment, never as a backtest. ``queries`` are the
    planned queries per question (shared by every arm, so the arms differ
    only in the instant or the loop); a question without them is planned
    in the run. ``loop_steps`` above 0 runs the bounded research loop
    instead of the one-pass brief.
    """

    searchers: list[Searcher]
    as_of: Literal["open", "now"] = "open"
    queries: dict[int, list[str]] | None = None
    loop_steps: int = 0
    passes: int = 1
    max_queries: int = 3
    per_query: int = 2
    max_sources: int = 6
    loop_deadline_s: float = 600.0
    base: dict[int, list[Source]] | None = None
    """M13's arm G: each question's evidence from another arm, which the searchers add to."""
    added_cap: int = 3
    """With ``base``: at most this many added sources a question."""
    base_label: str = "news"
    briefs: int = 1
    """M27's briefings arm: above 1, this many research passes a question, pass k planned
    and written at ``brief_temperature`` with seed k, and member k drawing once on brief k."""
    brief_temperature: float = 0.7

    def __post_init__(self) -> None:
        if self.briefs < 1:
            raise ConfigError("--briefs needs at least one brief")
        if self.briefs > 1 and (
            self.loop_steps or self.passes != 1 or self.base is not None or self.queries
        ):
            raise ConfigError(
                "--briefs K plans and writes each brief itself: do not combine it with "
                "--loop, --passes 2, --add-to or --queries"
            )

    @property
    def mode(self) -> RunMode:
        return RunMode.UNRESTRICTED if self.as_of == "now" else RunMode.BACKTEST

    def label(self) -> str:
        if self.briefs > 1:
            how = f"briefs{self.briefs}"
        elif self.loop_steps:
            how = f"loop{self.loop_steps}"
        else:
            how = "twopass" if self.passes == 2 else "onepass"
        label = f"{how}-asof-{self.as_of}"
        return label if self.base is None else f"{label}+{self.base_label}"


def release_gate(router: Router, opened: dict[int, datetime]) -> Callable[[Route, int], str | None]:
    """A model gate: no route answers a question unless it was released before it opened.

    The run checks the answering model once; this checks every fallback and
    every role (planner, brief, loop) at the moment it would be called.
    """

    def gate(route: Route, question_id: int) -> str | None:
        opened_at = opened.get(question_id)
        if opened_at is None:
            return "question open time unknown to the release gate"
        release, _ = router.release(route)
        decision = admit_model(release, opened_at, RunMode.BACKTEST)
        return None if decision.admitted else decision.reason

    return gate


def sample[Q: FBMarketQuestion](questions: Sequence[Q], n: int | None) -> list[Q]:
    """The first ``n`` questions in question-id order: a fixed pseudo-random sample.

    The id is a hash of the source and the ForecastBench id, so the order is
    unrelated to topic, platform or outcome, and anyone re-running gets the
    same questions.
    """
    ordered = sorted(questions, key=lambda q: q.question_id)
    return ordered if n is None else ordered[:n]


SEEDED_SAMPLE_SOURCES = ("manifold", "polymarket")
SEEDED_SAMPLE_SEED = 20261119


def seeded_sample[Q: FBMarketQuestion](questions: Sequence[Q], n: int) -> list[Q]:
    """M27's registered sample (item 9): ``n`` Polymarket and Manifold questions, seeded.

    The set's questions from those two sources sorted by (source, ForecastBench
    id), then ``random.Random(20261119).sample`` of ``n`` of them (all of them
    if fewer), in the order the sample drew them, which is the order they run.
    """
    if n < 1:
        raise ConfigError("--seeded-sample needs a positive N")
    pool = sorted(
        (q for q in questions if q.source in SEEDED_SAMPLE_SOURCES),
        key=lambda q: (q.source, q.fb_id),
    )
    return random.Random(SEEDED_SAMPLE_SEED).sample(pool, min(n, len(pool)))


@dataclass(frozen=True)
class BacktestResult:
    run_id: str
    forecast: int
    resumed: int
    skipped: int
    failed: int


def done_questions(ledger: Ledger, tournament: str, mode: RunMode = RunMode.BACKTEST) -> set[int]:
    """Questions with an aggregate forecast in an earlier run of ``tournament``."""
    rows = ledger.connection.execute(
        "SELECT DISTINCT f.question_id FROM forecasts f JOIN runs r ON r.run_id = f.run_id "
        "WHERE r.mode = ? AND r.tournament = ? AND f.kind = 'aggregate'",
        (mode.value, tournament),
    )
    return {int(r[0]) for r in rows}


def nothing_added(ledger: Ledger, tournament: str) -> set[int]:
    """Questions an earlier run of arm G settled with nothing added to the base arm."""
    rows = ledger.connection.execute(
        "SELECT o.question_id FROM question_outcomes o JOIN runs r ON r.run_id = o.run_id "
        "WHERE r.tournament = ? AND o.status = 'skipped' AND o.reason = ?",
        (tournament, NOTHING_ADDED),
    ).fetchall()
    return {int(q) for (q,) in rows}


async def run_forecastbench[Q: FBMarketQuestion](
    *,
    questions: Sequence[Q],
    tournament: str,
    settings: Settings,
    router: Router,
    ledger: Ledger,
    clock: PinnedClock,
    code_version: str,
    out: Callable[[str], None] = print,
    research_for: Callable[[Q], ResearchResult | None] | None = None,
    extra_settings: dict[str, object] | None = None,
    retrieval: Retrieval | None = None,
    wall_clock: Clock | None = None,
    first_member: int = 0,
    stop: Callable[[], str | None] | None = None,
) -> BacktestResult:
    """Forecast each question once, as of its freeze date.

    With no ``research_for`` there is no retrieval. With it (the replay
    evaluation's arm (d)), each question's sources come from it, every one
    passes the leakage gate before a model sees it, and a question it has no
    research for is skipped. With ``retrieval``, the bot's researcher runs
    on each question (one pass or the loop) as of its open instant, or, for
    Q2's leaky arm, as of the wall clock (``wall_clock``) in an
    ``unrestricted`` run. Questions loaded before their resolutions exist
    (:func:`augur.forecastbench.load_open_set`, M16) are forecast the same
    way and scored once ``augur resolve --forecastbench`` records outcomes.
    With ``stop`` (M26's cutoff), no question starts once it returns a reason;
    that question and every later one is recorded as skipped with it.
    """
    if retrieval is not None and research_for is not None:
        raise AugurError("internal: give recorded research or a retrieval, not both")
    mode = retrieval.mode if retrieval is not None else RunMode.BACKTEST
    if mode is RunMode.UNRESTRICTED and wall_clock is None:
        raise AugurError("internal: the unrestricted arm needs the wall clock")
    briefs = 1 if retrieval is None else retrieval.briefs
    if briefs > 1 and settings.forecasters != briefs:
        raise ConfigError(
            f"--briefs {briefs} draws one member on each brief, so AUGUR_FORECASTERS must be "
            f"{briefs} (it is {settings.forecasters}); set AUGUR_FORECASTERS={briefs}"
        )
    if briefs > 1 and first_member:
        raise AugurError("internal: the briefings arm numbers its members from 0")
    done = done_questions(ledger, tournament, mode)
    if retrieval is not None and retrieval.base is not None:
        # A question that gained nothing is settled too: searching it again would draw
        # a second sample of the archive's transient failures, not the same experiment.
        done |= nothing_added(ledger, tournament)
    todo = [q for q in questions if q.question_id not in done]
    if not todo:
        out(f"all {len(questions)} questions already forecast in this ledger")
    answering = router.chain("forecast")[0]
    run_id = ledger.start_run(
        mode=mode,
        tournament=tournament,
        provider=router.provider(answering).name,
        model=answering.model,
        settings=settings.public_dict()
        | {
            "retrieval": "none" if retrieval is None else retrieval.label(),
            "searchers": [] if retrieval is None else [s.name for s in retrieval.searchers],
            "questions": len(questions),
            "resumed": len(done),
            "first_member": first_member,
        }
        | (
            {"briefs": briefs, "brief_temperature": retrieval.brief_temperature}
            if briefs > 1 and retrieval
            else {}
        )
        | (extra_settings or {}),
        code_version=code_version,
    )
    # The run row records when the run really started; only then is the clock pinned.
    if todo:
        clock.set(todo[0].freeze_datetime)
    # A local model costs nothing; the caps still bind if a hosted one is configured.
    budget = Budget(settings.max_cost_per_question, settings.max_cost_per_run)
    opened = {q.question_id: q.freeze_datetime for q in questions}
    calls = CallRecorder(router, ledger, clock, budget, model_gate=release_gate(router, opened))
    researcher = (
        None
        if retrieval is None
        else Researcher(
            calls=calls,
            ledger=ledger,
            searchers=retrieval.searchers,
            mode=mode,
            max_queries=retrieval.max_queries,
            per_query=retrieval.per_query,
            max_sources=retrieval.max_sources,
        )
    )
    release, _basis = router.release(answering)
    n = settings.forecasters
    forecast = skipped = failed = 0
    stopped: str | None = None
    for i, fb in enumerate(todo, start=1):
        if stopped is None and stop is not None:
            stopped = stop()
        if stopped is not None:
            skipped += 1
            _outcome(ledger, run_id, fb, "skipped", stopped, time.monotonic())
            continue
        q = fb.to_question()
        passes: list[ResearchResult] = []
        if mode is RunMode.UNRESTRICTED and wall_clock is not None:
            # The leaky arm: the question as it was posed, researched as of now.
            cutoff = wall_clock.now()
        else:
            cutoff = fb.freeze_datetime
        clock.set(cutoff)
        ledger.record_question(run_id, q, cutoff, fb.model_dump(mode="json", exclude={"outcome"}))
        started = time.monotonic()
        gate = admit_model(release, q.open_time, mode)
        if not gate.admitted:
            skipped += 1
            _outcome(ledger, run_id, fb, "skipped", gate.reason, started)
            continue
        if researcher is not None and retrieval is not None:
            planned = (retrieval.queries or {}).get(q.question_id)
            try:
                if retrieval.base is not None:
                    research, added = await researcher.research_added(
                        run_id,
                        q,
                        cutoff,
                        base=retrieval.base.get(q.question_id, []),
                        queries=planned or [],
                        cap=retrieval.added_cap,
                    )
                    if not added:
                        # Nothing added: G's inputs are the base arm's, so its forecast stands.
                        skipped += 1
                        _outcome(ledger, run_id, fb, "skipped", NOTHING_ADDED, started)
                        out(f"[{i}/{len(todo)}] {fb.source}:{fb.fb_id} nothing added")
                        continue
                elif retrieval.loop_steps:
                    research = await researcher.research_loop(
                        run_id,
                        q,
                        cutoff,
                        steps=retrieval.loop_steps,
                        queries=planned,
                        deadline=time.monotonic() + retrieval.loop_deadline_s,
                    )
                elif briefs > 1:
                    passes = await _briefings(researcher, run_id, q, cutoff, retrieval)
                    research = passes[0]
                else:
                    research = await researcher.research(
                        run_id, q, cutoff, queries=planned, passes=retrieval.passes
                    )
            except AugurError as exc:
                failed += 1
                _outcome(ledger, run_id, fb, "failed", f"research: {exc}"[:300], started)
                out(f"[{i}/{len(todo)}] {fb.source}:{fb.fb_id} research failed: {exc}")
                continue
        elif research_for is None:
            research = ResearchResult(queries=[], sources=[], brief=NO_RESEARCH_BRIEF)
        else:
            found = research_for(fb)
            if found is None:
                skipped += 1
                _outcome(ledger, run_id, fb, "skipped", "no research for this question", started)
                continue
            research = found
            for source in research.sources:
                ledger.record_source(source)  # before any model sees it; a no-op if present
                admission = admit_source(source, cutoff, RunMode.BACKTEST)
                ledger.record_admission(run_id, q.question_id, admission)
                if not admission.admitted:
                    raise LeakageError(
                        f"{fb.fb_id}: source {source.source_id} refused ({admission.reason}); "
                        "the research for a backtest must be dated at or before its cutoff"
                    )
        try:
            if briefs > 1:
                members, errors = await _draw_on_briefs(calls, run_id, q, cutoff, passes)
            else:
                members, errors = await draw_forecasts(
                    calls=calls,
                    run_id=run_id,
                    q=q,
                    cutoff=cutoff,
                    research=research,
                    n=n,
                    concurrency=n,
                    first_member=first_member,
                )
            if len(members) < math.ceil(n / 2):
                raise AugurError(f"only {len(members)} of {n} draws parsed: {'; '.join(errors)}")
            for m in members:
                ledger.record_forecast(
                    run_id=run_id,
                    question_id=q.question_id,
                    kind="member",
                    member=m.member,
                    method="draw",
                    probability=m.probability,
                    reasoning=m.reasoning,
                    call_id=m.call_id,
                )
            prediction, method = aggregate(q, [m.prediction for m in members])
            if not isinstance(prediction, BinaryPrediction):
                raise AugurError("a binary question combined to a non-binary forecast")
            ledger.record_forecast(
                run_id=run_id,
                question_id=q.question_id,
                kind="aggregate",
                member=None,
                method=method,
                probability=prediction.probability,
                reasoning=f"{method} of {len(members)} members",
                call_id=None,
                values=values_json(prediction),
            )
        except AugurError as exc:
            failed += 1
            log.warning("backtest question failed", question=fb.fb_id, error=str(exc))
            _outcome(ledger, run_id, fb, "failed", str(exc)[:300], started)
            out(f"[{i}/{len(todo)}] {fb.source}:{fb.fb_id} failed: {exc}")
            continue
        forecast += 1
        how = (
            "no retrieval"
            if research_for is None and researcher is None
            else f"{briefs} briefs, " + "+".join(str(len(p.sources)) for p in passes) + " source(s)"
            if briefs > 1
            else f"{len(research.sources)} source(s)"
            + (f", {len(research.steps)} loop step(s)" if research.steps else "")
        )
        _outcome(ledger, run_id, fb, "forecast", f"forecast with {how}", started)
        known = f"outcome={fb.outcome} " if isinstance(fb, FBQuestion) else ""
        out(
            f"[{i}/{len(todo)}] {fb.source}:{fb.fb_id} p={prediction.probability:.2f} "
            f"{known}({time.monotonic() - started:.0f} s)"
        )
    return BacktestResult(run_id, forecast, len(done), skipped, failed)


async def _briefings(
    researcher: Researcher, run_id: str, q: Question, cutoff: datetime, retrieval: Retrieval
) -> list[ResearchResult]:
    """M27's arm B: ``retrieval.briefs`` research passes as of one instant, pass k at seed k.

    Each pass plans its own queries and writes its own brief at
    ``retrieval.brief_temperature`` with seed k, so the briefs differ by
    sampling alone (same searchers, same cutoff, same prompts). Every source
    is recorded and gated, and every brief is a recorded call, before any
    draw reads it. At most ``briefs`` passes run at once.
    """
    return list(
        await asyncio.gather(
            *(
                researcher.research(
                    run_id, q, cutoff, temperature=retrieval.brief_temperature, seed=k
                )
                for k in range(retrieval.briefs)
            )
        )
    )


async def _draw_on_briefs(
    calls: CallRecorder, run_id: str, q: Question, cutoff: datetime, passes: list[ResearchResult]
) -> tuple[list[MemberForecast], list[str]]:
    """Member k draws once on brief k with seed k; the draws run at once."""
    drawn = await asyncio.gather(
        *(
            draw_forecasts(
                calls=calls,
                run_id=run_id,
                q=q,
                cutoff=cutoff,
                research=research,
                n=1,
                concurrency=1,
                first_member=k,
            )
            for k, research in enumerate(passes)
        )
    )
    members = [m for ms, _ in drawn for m in ms]
    errors = [e for _, es in drawn for e in es]
    return members, errors


def _outcome(
    ledger: Ledger, run_id: str, fb: FBMarketQuestion, status: str, reason: str, started: float
) -> None:
    ledger.record_outcome(
        run_id=run_id,
        question_id=fb.question_id,
        post_id=fb.question_id,
        question_type="binary",
        status=status,
        reason=reason,
        submitted=False,
        closes_at=None,
        minutes_left=None,
        cost_usd=0.0,
        seconds=time.monotonic() - started,
    )


PLAN_SUFFIX = "+plan"
NOTHING_ADDED = "nothing added to the base arm's evidence; its forecast stands"


async def plan_queries(
    *,
    questions: Sequence[FBMarketQuestion],
    tournament: str,
    settings: Settings,
    router: Router,
    ledger: Ledger,
    clock: PinnedClock,
    code_version: str,
    max_queries: int = 3,
) -> dict[int, list[str]]:
    """Each question's search queries, planned by the research model as of its open instant.

    Every arm of Q2 and the loop reads the same plan, so the arms differ
    only in when the searches read the web (or in the loop). The planner
    calls are a backtest run of their own, so the release gate and the
    leakage scan cover them.
    """
    answering = router.chain("research")[0]
    run_id = ledger.start_run(
        mode=RunMode.BACKTEST,
        tournament=tournament,
        provider=router.provider(answering).name,
        model=answering.model,
        settings=settings.public_dict() | {"retrieval": "plan only", "questions": len(questions)},
        code_version=code_version,
    )
    budget = Budget(settings.max_cost_per_question, settings.max_cost_per_run)
    opened = {q.question_id: q.freeze_datetime for q in questions}
    calls = CallRecorder(router, ledger, clock, budget, model_gate=release_gate(router, opened))
    planner = Researcher(
        calls=calls, ledger=ledger, searchers=[], mode=RunMode.BACKTEST, max_queries=max_queries
    )
    planned: dict[int, list[str]] = {}
    for fb in questions:
        clock.set(fb.freeze_datetime)
        q = fb.to_question()
        ledger.record_question(
            run_id, q, fb.freeze_datetime, fb.model_dump(mode="json", exclude={"outcome"})
        )
        # With no searchers, research() is the planner call and nothing else.
        result = await planner.research(run_id, q, fb.freeze_datetime)
        planned[q.question_id] = result.queries
    return planned


def write_queries(path: Path, planned: dict[int, list[str]]) -> None:
    rows = {str(k): v for k, v in sorted(planned.items())}
    path.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def read_queries(path: Path) -> dict[int, list[str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise AugurError(f"{path} is not a query plan; write one with --plan-out")
    return {int(k): [str(x) for x in v] for k, v in raw.items() if isinstance(v, list)}

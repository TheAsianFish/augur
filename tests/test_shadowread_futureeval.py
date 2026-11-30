"""M22: ``augur shadowread`` and ``augur floor --by-day`` on a round that is not MiniBench.

A fixture copy of the ledger branch with a Fall FutureEval snapshot whose questions opened
before and after *the switch* (the first export holding a FutureEval run), MiniBench ticks
beside it, and P77 to P79 read as PLAN.md's ``m22-registration`` block defines them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from augur import roundcov, shadowread
from augur.cli import main
from augur.clock import FixedClock
from augur.export import export_jsonl
from augur.importer import import_exports
from augur.leakage import RunMode
from augur.ledger import Ledger
from augur.questions import question_from_post
from augur.standings import SAME_MODEL_TEMPLATE, RoundQuestion, snapshot_text

from .helpers import binary_post, leaderboard_entry, record_aggregate, round_snapshot

SLUG = "fall-futureeval-2026"
PROJECT = "33121"
SWITCH = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)  # the first tick the poll sent to FutureEval
HOURS_OPEN = 3


@dataclass
class Tick:
    start: datetime
    run_id: int
    tournament: str = PROJECT
    forecast: list[int] = field(default_factory=list)  # all four rows
    augur_only: list[int] = field(default_factory=list)  # the template step was cut off
    calls: int = 0  # model calls in the run, on its first question
    outcomes: list[tuple[int, str, str]] = field(default_factory=list)


def _post(n: int, opened: datetime) -> dict[str, Any]:
    return binary_post(3000 + n, 4000 + n, opened=opened, hours_open=HOURS_OPEN)


def _export(branch: Path, tick: Tick, opened: dict[int, datetime]) -> None:
    name = f"{tick.start:%Y%m%dT%H%M%SZ}-{tick.run_id}-1"
    day = branch / "shadow" / tick.start.date().isoformat()
    day.mkdir(parents=True, exist_ok=True)
    db = branch.parent / f"{name}.sqlite"
    at = tick.start + timedelta(minutes=5)
    with Ledger.open(db, FixedClock(at)) as ledger:
        run = ledger.start_run(
            mode=RunMode.DRY_RUN,
            tournament=tick.tournament,
            provider="openrouter",
            model="nvidia/nemotron-3-ultra-550b-a55b:free",
            settings={},
            code_version="t",
        )
        numbers = [*tick.forecast, *tick.augur_only, *(o[0] for o in tick.outcomes)]
        for n in numbers:
            post = _post(n, opened[n])
            ledger.record_question(run, question_from_post(post), tick.start, post)
        if tick.calls and not numbers:  # calls on a question outside the round
            post = _post(99, tick.start)
            ledger.record_question(run, question_from_post(post), tick.start, post)
            numbers = [99]
        for k in range(tick.calls):
            ledger.record_call(
                run_id=run,
                question_id=4000 + numbers[0],
                role="forecaster",
                member=k,
                provider="openrouter",
                model="nvidia/nemotron-3-ultra-550b-a55b:free",
                model_release_date=None,
                request_hash=f"h{tick.run_id}-{k}",
                request={},
                response_text="0.5",
                input_tokens=1,
                output_tokens=1,
                cost_usd=0.0,
                latency_ms=1,
                error=None,
                started_at=at,
                source_ids=[],
            )
        for n, status, reason in tick.outcomes:
            q = question_from_post(_post(n, opened[n]))
            ledger.record_outcome(
                run_id=run, question_id=q.question_id, post_id=q.post_id,
                question_type="binary", status=status, reason=reason, submitted=False,
                closes_at=None, minutes_left=None, cost_usd=0.0, seconds=None,
            )  # fmt: skip
        for n in [*tick.forecast, *tick.augur_only]:
            q = question_from_post(_post(n, opened[n]))
            record_aggregate(ledger, run, q, {"probability": 0.7})
            if n in tick.forecast:
                for who in ("template", "stat", "blend"):
                    ledger.record_reference(
                        question_id=q.question_id, post_id=q.post_id, question_type="binary",
                        forecaster=who, detail="fixture", values={"probability": 0.6},
                        as_of=tick.start, source="test",
                    )  # fmt: skip
    export_jsonl(db, day / f"{name}.jsonl")
    db.unlink()


def _branch(
    tmp: Path, opened: dict[int, datetime], ticks: list[Tick], fetched_at: datetime
) -> Path:
    branch = tmp / "branch"
    branch.mkdir(parents=True)
    for tick in ticks:
        _export(branch, tick, opened)
    entries = [leaderboard_entry(SAME_MODEL_TEMPLATE, -11.28, 55.0)]
    snap = round_snapshot([], entries=entries, fetched_at=fetched_at, slug=SLUG)
    questions = [
        RoundQuestion(
            post_id=3000 + n,
            question_id=4000 + n,
            title=f"FE {n}",
            status="closed",
            type="binary",
            opens_at=at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            closes_at=(at + timedelta(hours=HOURS_OPEN)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        for n, at in sorted(opened.items())
    ]
    info = snap.round.model_copy(update={"id": int(PROJECT), "slug": SLUG})
    snap = snap.model_copy(update={"questions": questions, "round": info})
    folder = branch / "standings" / fetched_at.date().isoformat()
    folder.mkdir(parents=True)
    (folder / f"{fetched_at:%Y%m%dT%H%M%SZ}-{PROJECT}.json").write_text(snapshot_text(snap))
    return branch


def _runs(tmp: Path, ticks: list[Tick]) -> Path:
    runs = [
        {
            "id": t.run_id, "name": "Tournament", "event": "schedule", "head_branch": "main",
            "run_started_at": t.start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "created_at": t.start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": "completed", "conclusion": "success",
        }
        for t in ticks
    ]  # fmt: skip
    path = tmp / "runs.json"
    path.write_text(json.dumps({"fetched_at": "2026-12-09T12:00:00Z", "workflow_runs": runs}))
    return path


def _season(fetched_at: datetime) -> tuple[dict[int, datetime], list[Tick]]:
    """Two questions before the switch, then 12 over seven days from it (10 forecast with
    all four rows, one Augur only, one never reached), MiniBench ticks beside them."""
    opened = {0: SWITCH - timedelta(days=2), 1: SWITCH - timedelta(hours=1)}
    after = {2 + k: SWITCH + timedelta(hours=12 * k) for k in range(12)}
    opened.update(after)
    ticks = [
        Tick(SWITCH - timedelta(hours=3), 100, tournament="minibench", calls=40),
        Tick(SWITCH, 101, forecast=[1, 2], calls=14),
    ]
    for k in range(1, 12):
        n = 2 + k
        start = after[n] + timedelta(minutes=20)
        if n == 12:
            ticks.append(Tick(start, 101 + k, augur_only=[n], calls=7))
        elif n == 13:
            continue  # no tick while it was open
        else:
            ticks.append(Tick(start, 101 + k, forecast=[n], calls=7))
    return opened, ticks


def test_a_futureeval_round_reads_from_the_switch(tmp_path: Path) -> None:
    fetched = SWITCH + timedelta(days=8)
    opened, ticks = _season(fetched)
    branch = _branch(tmp_path, opened, ticks, fetched_at=fetched)
    body, standings = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    assert standings is not None
    assert body["switch"] == {
        "tick": f"{SWITCH:%Y%m%dT%H%M%SZ}-101-1",
        "at": "2026-12-01T09:00:00.000000Z",
        "keys": [PROJECT, SLUG],
    }
    rows = {d["day"]: d for d in body["by_day"]}
    # Questions 0 and 1 opened before the switch: one line, question 1 held anyway.
    assert body["by_day"][0] == {
        "day": roundcov.BEFORE, "opened": 2, "augur": 1, "template": 1, "stat": 1,
        "blend": 1, "all_four": 1, "ticks": 1,
    }  # fmt: skip
    assert (rows["total"]["opened"], rows["total"]["all_four"]) == (12, 10)
    assert rows["total"]["ticks"] == len(ticks) - 1
    # Question 0 is not a miss; 12 lacks the template's rows, 13 had no tick.
    causes = {w["post_id"]: w["cause"] for w in body["without_all_four"]}
    assert causes == {3012: "no template, stat, blend row", 3013: shadowread.NO_TICK}
    verdicts = {p["id"]: (p["verdict"], p["reading"]) for p in body["predictions"]}
    assert verdicts["P77"] == ("held", "10 of 12 hold all four (83.3%)")
    assert verdicts["P78"][0] == "held"
    assert verdicts["P79"] == ("held", "6 complete day(s); most 66 calls on 2026-12-01")
    # The day's calls by project: MiniBench's 40 beside FutureEval's two ticks that day.
    switch_day = {c["project"]: c for c in body["calls_by_day"] if c["day"] == "2026-12-01"}
    assert switch_day["minibench"]["calls"] == 40
    assert switch_day[PROJECT] == {
        "day": "2026-12-01", "project": PROJECT, "augur_calls": 14 + 7, "templates": 3,
        "calls": 21 + 3 * roundcov.TEMPLATE_CALLS,
    }  # fmt: skip
    assert body["free_template"]["average"] == pytest.approx(-11.28)
    assert "P70" not in verdicts, "M20's predictions are registered for MiniBench only"


def test_before_any_futureeval_tick_every_question_is_on_one_line(tmp_path: Path) -> None:
    fetched = SWITCH
    opened = {0: SWITCH - timedelta(days=2), 1: SWITCH - timedelta(days=1)}
    ticks = [Tick(SWITCH - timedelta(hours=3), 100, tournament="minibench")]
    branch = _branch(tmp_path, opened, ticks, fetched_at=fetched)
    body, _ = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    assert body["switch"]["tick"] is None
    assert [d["day"] for d in body["by_day"]] == [roundcov.BEFORE, "total"]
    assert (body["by_day"][0]["opened"], body["by_day"][-1]["opened"]) == (2, 0)
    assert body["without_all_four"] == []
    assert [p["verdict"] for p in body["predictions"]] == ["not yet readable"] * 3


def test_p77_waits_seven_days_and_p78_p79_fail_as_registered(tmp_path: Path) -> None:
    fetched = SWITCH + timedelta(days=2)
    opened = {n: SWITCH + timedelta(minutes=10 * n) for n in range(10)}
    refused = "no forecasting model answered the probe"
    ticks = [
        Tick(SWITCH, 101, forecast=list(range(3)), calls=160),
        # A MiniBench question refused by the free route on a FutureEval day.
        Tick(SWITCH + timedelta(hours=1), 102, tournament="minibench",
             outcomes=[(50, "skipped", refused)]),
    ]  # fmt: skip
    opened[50] = SWITCH
    branch = _branch(tmp_path, {k: v for k, v in opened.items() if k != 50}, [], fetched)
    for tick in ticks:
        _export(branch, tick, opened)
    body, _ = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    verdicts = {p["id"]: (p["verdict"], p["reading"]) for p in body["predictions"]}
    assert verdicts["P77"] == ("not yet readable", "3 of 10 hold all four (30.0%)")
    assert verdicts["P78"][0] == "failed"
    assert verdicts["P79"] == ("failed", "1 complete day(s); most 205 calls on 2026-12-01")


def test_a_round_neither_minibench_nor_registered_reads_no_prediction(tmp_path: Path) -> None:
    opened = {0: SWITCH}
    branch = _branch(tmp_path, opened, [], fetched_at=SWITCH + timedelta(days=1))
    for path in (branch / "standings").rglob("*.json"):
        path.write_text(path.read_text().replace(SLUG, "spring-futureeval-2027"))
    body, _ = shadowread.read("spring-futureeval-2027", branch, _runs(tmp_path, []))
    assert body["predictions"] == []
    from augur import report

    root = tmp_path / "root"
    (root / shadowread.SNAPSHOT_DIR).mkdir(parents=True)
    (root / shadowread.SNAPSHOT_DIR / "spring-futureeval-2027.json").write_text(
        shadowread.dumps(body)
    )
    assert "No prediction is registered for this round." in report.render_shadowread_other(root)


def test_the_results_block_names_the_switch_and_the_template(tmp_path: Path) -> None:
    from augur import report

    fetched = SWITCH + timedelta(days=8)
    opened, ticks = _season(fetched)
    branch = _branch(tmp_path, opened, ticks, fetched_at=fetched)
    body, _ = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    root = tmp_path / "root"
    (root / shadowread.SNAPSHOT_DIR).mkdir(parents=True)
    (root / shadowread.SNAPSHOT_DIR / f"{SLUG}.json").write_text(shadowread.dumps(body))
    text = report.render_shadowread_other(root)
    assert "| before the switch | 2 | 1 | 1 | 1 | 1 | 1 | 1 |" in text
    assert f"`{SAME_MODEL_TEMPLATE}`" in text
    assert "-11.28 a question" in text
    assert f"| 2026-12-01 | `{PROJECT}` | 21 | 3 | 66 |" in text
    assert "| P77 |" in text
    assert "| P70 |" not in text
    # M20's block holds MiniBench rounds only; this round renders in M22's.
    assert report.render_shadowread(root).startswith("No shadow round")


def test_floor_by_day_cuts_at_the_ledgers_first_futureeval_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fetched = SWITCH + timedelta(days=8)
    opened, ticks = _season(fetched)
    branch = _branch(tmp_path, opened, ticks, fetched_at=fetched)
    ledger = tmp_path / "shadow.sqlite"
    import_exports([branch / "shadow"], ledger, FixedClock(fetched))
    snapshot = next((branch / "standings").rglob("*.json"))
    args = ["floor", "--round", SLUG, "--ledger", str(ledger), "--standings", str(snapshot)]
    assert main([*args, "--by-day"]) == 0
    out = capsys.readouterr().out
    # From a ledger the switch is the run's start, minutes after the export's stamp.
    assert "the switch (the ledgers' first fall-futureeval-2026 run): 2026-12-01T09:05Z" in out
    # So question 2, opened at the export's stamp, falls before it in this reading.
    assert "before switch: opened 3; augur 2, template 2, stat 2, blend 2; all four 2" in out
    assert "total: opened 11; augur 10, template 9, stat 9, blend 9; all four 9" in out
    assert f"calls 2026-12-01 {PROJECT}: 21 model calls, 3 template forecasts" in out
    assert "admitted" not in out


def test_no_opens_at_is_its_own_row_and_the_slug_is_the_project(tmp_path: Path) -> None:
    fetched = SWITCH + timedelta(days=2)
    opened = {0: SWITCH + timedelta(hours=1), 1: SWITCH - timedelta(days=9)}
    ticks = [
        Tick(SWITCH, 101, forecast=[0], calls=10),
        # A run named by the slug, not the id, is the same project.
        Tick(SWITCH + timedelta(hours=2), 102, tournament=SLUG, calls=5),
    ]
    branch = _branch(tmp_path, opened, ticks, fetched_at=fetched)
    for path in (branch / "standings").rglob("*.json"):
        body = json.loads(path.read_text())
        for q in body["questions"]:
            if q["post_id"] == 3001:
                q["opens_at"] = None
        path.write_text(json.dumps(body))
    body, _ = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    rows = {d["day"]: d for d in body["by_day"]}
    # Question 1 has no opens_at: a row of its own (though a ledger could date it),
    # and it is not listed as a miss.
    assert rows[roundcov.UNKNOWN]["opened"] == 1
    assert rows[roundcov.BEFORE]["opened"] == 0
    assert body["without_all_four"] == []
    switch_day = [c for c in body["calls_by_day"] if c["day"] == "2026-12-01"]
    assert [(c["project"], c["augur_calls"]) for c in switch_day] == [(PROJECT, 15)]

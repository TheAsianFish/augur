"""M20: ``augur shadowread`` on fixture copies of the ledger branch and the runs list."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from augur import shadowread
from augur.cli import main
from augur.clock import FixedClock
from augur.export import export_jsonl
from augur.leakage import RunMode
from augur.ledger import Ledger
from augur.questions import question_from_post
from augur.standings import RoundQuestion, snapshot_text

from .helpers import binary_post, record_aggregate, record_template, round_snapshot

SLUG = "minibench-2026-11-30"
DAY_A = datetime(2026, 11, 30, 0, 5, tzinfo=UTC)  # the round's first question opens
DAY_B = datetime(2026, 12, 1, 0, 5, tzinfo=UTC)
HOURS_OPEN = 3


def _post(n: int, opened: datetime) -> dict[str, Any]:
    return binary_post(1000 + n, 2000 + n, opened=opened, hours_open=HOURS_OPEN)


@dataclass
class TickSpec:
    """One shadow tick: what its export holds."""

    start: datetime
    run_id: int
    forecast: list[int] = field(default_factory=list)  # Augur's aggregate, all four rows
    cut_off: list[int] = field(default_factory=list)  # Augur only: the template step timed out
    outcomes: list[tuple[int, str, str]] = field(default_factory=list)  # (n, status, reason)
    mode: RunMode = RunMode.DRY_RUN


def _export(branch: Path, tick: TickSpec, opened: dict[int, datetime]) -> None:
    name = f"{tick.start:%Y%m%dT%H%M%SZ}-{tick.run_id}-1"
    day = branch / "shadow" / tick.start.date().isoformat()
    day.mkdir(parents=True, exist_ok=True)
    db = day.parent.parent / f"{name}.sqlite"
    with Ledger.open(db, FixedClock(tick.start + timedelta(minutes=5))) as ledger:
        run = ledger.start_run(
            mode=tick.mode,
            tournament="minibench",
            provider="openrouter",
            model="nvidia/nemotron-3-ultra-550b-a55b:free",
            settings={},
            code_version="t",
        )
        for n in [*tick.forecast, *tick.cut_off, *(o[0] for o in tick.outcomes)]:
            post = _post(n, opened[n])
            q = question_from_post(post)
            ledger.record_question(run, q, tick.start, post)
        for n, status, reason in tick.outcomes:
            q = question_from_post(_post(n, opened[n]))
            ledger.record_outcome(
                run_id=run,
                question_id=q.question_id,
                post_id=q.post_id,
                question_type="binary",
                status=status,
                reason=reason,
                submitted=False,
                closes_at=None,
                minutes_left=None,
                cost_usd=0.0,
                seconds=None,
            )
        for n in [*tick.forecast, *tick.cut_off]:
            q = question_from_post(_post(n, opened[n]))
            record_aggregate(ledger, run, q, {"probability": 0.7})
            if n in tick.forecast:
                record_template(ledger, q, {"probability": 0.6})
                for who in ("stat", "blend"):
                    ledger.record_reference(
                        question_id=q.question_id,
                        post_id=q.post_id,
                        question_type="binary",
                        forecaster=who,
                        detail="fixture",
                        values={"probability": 0.65},
                        as_of=tick.start,
                        source="test",
                    )
    export_jsonl(db, day / f"{name}.jsonl")
    db.unlink()


def _branch(
    tmp: Path,
    opened: dict[int, datetime],
    ticks: list[TickSpec],
    fetched_at: datetime,
    slug: str = "minibench",
) -> Path:
    branch = tmp / "branch"
    for tick in ticks:
        _export(branch, tick, opened)
    snap = round_snapshot(sorted(1000 + n for n in opened), fetched_at=fetched_at, slug=slug)
    questions = [
        RoundQuestion(
            post_id=1000 + n,
            question_id=2000 + n,
            title=f"Q{n}",
            status="closed",
            type="binary",
            opens_at=at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            closes_at=(at + timedelta(hours=HOURS_OPEN)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        for n, at in sorted(opened.items())
    ]
    info = snap.round.model_copy(update={"start_date": "2026-11-30T00:00:00Z"})
    snap = snap.model_copy(update={"questions": questions, "round": info})
    folder = branch / "standings" / fetched_at.date().isoformat()
    folder.mkdir(parents=True)
    (folder / f"{fetched_at:%Y%m%dT%H%M%SZ}-minibench.json").write_text(snapshot_text(snap))
    return branch


def _runs(tmp: Path, ticks: list[TickSpec], extra: list[dict[str, Any]] | None = None) -> Path:
    runs = [
        {
            "id": t.run_id,
            "name": "Tournament",
            "event": "workflow_dispatch",
            "head_branch": "main",
            "run_started_at": t.start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "created_at": t.start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": "completed",
            "conclusion": "success",
        }
        for t in ticks
    ]
    body = {"fetched_at": "2026-12-02T12:00:00Z", "workflow_runs": runs + (extra or [])}
    path = tmp / "runs.json"
    path.write_text(json.dumps(body))
    return path


def _clean_round() -> tuple[dict[int, datetime], list[TickSpec]]:
    """24 questions over day A, four ticks of four on each of six half-hour slots."""
    opened = {n: DAY_A + timedelta(minutes=30 * (n // 4)) for n in range(24)}
    ticks = [
        TickSpec(
            DAY_A + timedelta(minutes=10 + 30 * k), 500 + k, forecast=[4 * k + i for i in range(4)]
        )
        for k in range(6)
    ]
    # Idle ticks after the last question opened.
    ticks += [TickSpec(DAY_A + timedelta(minutes=10 + 30 * k), 500 + k) for k in range(6, 9)]
    return opened, ticks


def test_a_clean_round_holds_every_question_and_reads_all_three_predictions(
    tmp_path: Path,
) -> None:
    opened, ticks = _clean_round()
    branch = _branch(tmp_path, opened, ticks, fetched_at=datetime(2026, 12, 2, tzinfo=UTC))
    body, standings = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    assert standings is not None
    assert body["standings"]["complete"] is True
    first, second = body["ticks"]["first_two"]
    assert (len(first["forecast"]), len(second["forecast"])) == (4, 4)
    assert body["ticks"]["second_repeats_first"] == []
    assert body["by_day"] == [
        {"day": "2026-11-30", "opened": 24, "augur": 24, "template": 24, "stat": 24,
         "blend": 24, "all_four": 24, "ticks": 9},
        {"day": "total", "opened": 24, "augur": 24, "template": 24, "stat": 24,
         "blend": 24, "all_four": 24, "ticks": 9},
    ]  # fmt: skip
    assert body["without_all_four"] == []
    assert body["leakage_violations"] == 0
    assert body["not_dry_run"] == {"runs": 0, "submissions": 0}
    assert body["spacing"]["after_forecast"] == {
        "gaps": 6,
        "median": 30.0,
        "values": [30.0] * 6,
    }
    verdicts = {p["id"]: p["verdict"] for p in body["predictions"]}
    # The first aggregate is recorded 15 minutes after the first opens_at; 24 of 24 is
    # above P72's 90% ceiling, so it fails as registered.
    assert verdicts == {"P70": "held", "P71": "held", "P72": "failed"}
    assert body["predictions"][0]["reading"] == "first aggregate 15.0 min after the first opens_at"


def test_a_tick_cut_off_by_its_timeout_leaves_augur_without_the_other_rows(
    tmp_path: Path,
) -> None:
    opened = {n: DAY_A for n in range(4)}
    ticks = [
        # Augur forecast 0 to 2; the job stopped before the template step, so only the
        # first push happened. Question 3 was over the run's cap.
        TickSpec(
            DAY_A + timedelta(minutes=10),
            700,
            forecast=[0],
            cut_off=[1, 2],
            outcomes=[(3, "skipped", "over the run's cap of 3 questions")],
        ),
    ]
    branch = _branch(tmp_path, opened, ticks, fetched_at=datetime(2026, 12, 2, tzinfo=UTC))
    body, _ = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    causes = {w["post_id"]: (w["rows"], w["cause"]) for w in body["without_all_four"]}
    assert causes == {
        1001: (["augur"], "no template, stat, blend row"),
        1002: (["augur"], "no template, stat, blend row"),
        1003: ([], "skipped: over the run's cap of 3 questions"),
    }
    total = body["by_day"][-1]
    assert (total["augur"], total["template"], total["all_four"]) == (3, 1, 1)
    p72 = body["predictions"][2]
    assert (p72["verdict"], p72["reading"]) == ("failed", "1 of 4 hold all four (25.0%)")
    # One tick: no second tick to compare, and P71 has too few gaps to read.
    assert body["ticks"]["second_repeats_first"] is None
    assert body["predictions"][1]["verdict"] == "not readable"


def test_a_day_nothing_ran_is_named_and_counted(tmp_path: Path) -> None:
    opened = {0: DAY_A, 1: DAY_A, 2: DAY_B, 3: DAY_B + timedelta(hours=1)}
    ticks = [TickSpec(DAY_A + timedelta(minutes=20), 800, forecast=[0, 1])]
    failed = {
        "id": 801,
        "name": "Tournament",
        "event": "schedule",
        "head_branch": "main",
        "run_started_at": "2026-12-01T00:30:00Z",
        "created_at": "2026-12-01T00:30:00Z",
        "status": "completed",
        "conclusion": "failure",
    }
    runs = _runs(tmp_path, ticks, [failed])
    body_runs = json.loads(runs.read_text())
    body_runs["jobs"] = {
        "801": [
            {"name": "poll", "conclusion": "failure", "steps": [
                {"number": 5, "name": "Poll for open questions not yet forecast",
                 "conclusion": "failure"}]},
            {"name": "shadow", "conclusion": "skipped", "steps": []},
        ]
    }  # fmt: skip
    runs.write_text(json.dumps(body_runs))
    branch = _branch(tmp_path, opened, ticks, fetched_at=datetime(2026, 12, 2, tzinfo=UTC))
    body, _ = shadowread.read(SLUG, branch, runs)
    days = {d["day"]: d for d in body["by_day"]}
    assert (days["2026-11-30"]["all_four"], days["2026-11-30"]["ticks"]) == (2, 1)
    assert (days["2026-12-01"]["opened"], days["2026-12-01"]["augur"]) == (2, 0)
    assert days["2026-12-01"]["ticks"] == 0
    assert [w["cause"] for w in body["without_all_four"]] == [shadowread.NO_TICK] * 2
    assert body["failed_runs"] == [
        {
            "run_id": 801,
            "started": "2026-12-01T00:30:00.000000Z",
            "conclusion": "failure",
            "failed": [{"job": "poll", "steps": ["Poll for open questions not yet forecast"]}],
        }
    ]


def test_before_the_round_opens_nothing_is_readable(tmp_path: Path) -> None:
    # The branch holds only an earlier round's snapshot and an empty tick.
    opened = {0: DAY_A - timedelta(days=14)}
    ticks = [TickSpec(datetime(2026, 11, 29, 5, 26, tzinfo=UTC), 900)]
    branch = _branch(tmp_path, opened, ticks, fetched_at=datetime(2026, 11, 29, 6, tzinfo=UTC))
    for path in (branch / "standings").rglob("*.json"):
        path.write_text(path.read_text().replace("2026-11-30T00:00:00Z", "2026-11-16T00:00:00Z"))
    body, standings = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    assert standings is None
    assert (body["by_day"], body["without_all_four"]) == ([], [])
    assert (body["ticks"]["exports"], body["ticks"]["forecasting"]) == (1, 0)
    assert [p["verdict"] for p in body["predictions"]] == ["not yet readable"] * 3


def test_p70_fails_when_nothing_is_forecast_in_the_first_hour(tmp_path: Path) -> None:
    opened = {0: DAY_A}
    ticks = [TickSpec(DAY_A + timedelta(minutes=70), 950, forecast=[0])]
    branch = _branch(tmp_path, opened, ticks, fetched_at=DAY_A + timedelta(hours=2))
    body, _ = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    assert body["predictions"][0]["verdict"] == "failed"
    assert body["standings"]["complete"] is False
    assert body["predictions"][2]["verdict"] == "not yet readable"


def test_a_live_run_in_the_exports_is_counted(tmp_path: Path) -> None:
    opened = {0: DAY_A}
    ticks = [TickSpec(DAY_A + timedelta(minutes=10), 960, forecast=[0], mode=RunMode.LIVE)]
    branch = _branch(tmp_path, opened, ticks, fetched_at=datetime(2026, 12, 2, tzinfo=UTC))
    body, _ = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    assert body["not_dry_run"]["runs"] == 1


def test_cli_keeps_its_inputs_and_check_rereads_them(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    opened, ticks = _clean_round()
    branch = _branch(tmp_path, opened, ticks, fetched_at=datetime(2026, 12, 2, tzinfo=UTC))
    runs = _runs(tmp_path, ticks)
    monkeypatch.chdir(tmp_path)
    keep = Path("data/shadow") / SLUG
    args = ["shadowread", "--round", SLUG, "--branch", str(branch), "--runs", str(runs)]
    assert main([*args, "--keep", str(keep)]) == 0
    out = capsys.readouterr().out
    assert "P70: held" in out
    assert "wrote data/shadow/minibench-2026-11-30.json" in out
    # Only the one standings snapshot and the shadow tree are kept.
    assert len(list((keep / "branch" / "standings").rglob("*.json"))) == 1
    assert main(["shadowread", "--round", SLUG, "--check"]) == 0
    snap = Path("data/shadow") / f"{SLUG}.json"
    snap.write_text(snap.read_text().replace('"P70"', '"P7O"'))
    assert main(["shadowread", "--round", SLUG, "--check"]) == 1


def test_the_results_block_renders_days_causes_and_verdicts(tmp_path: Path) -> None:
    from augur import report

    opened = {0: DAY_A, 1: DAY_A, 2: DAY_B}
    ticks = [TickSpec(DAY_A + timedelta(minutes=20), 990, forecast=[0], cut_off=[1])]
    branch = _branch(tmp_path, opened, ticks, fetched_at=datetime(2026, 12, 2, tzinfo=UTC))
    body, _ = shadowread.read(SLUG, branch, _runs(tmp_path, ticks))
    root = tmp_path / "root"
    (root / shadowread.SNAPSHOT_DIR).mkdir(parents=True)
    (root / shadowread.SNAPSHOT_DIR / f"{SLUG}.json").write_text(shadowread.dumps(body))
    text = report.render_shadowread(root)
    assert "| 2026-11-30 | 2 | 2 | 1 | 1 | 1 | 1 | 1 |" in text
    assert "| 2026-12-01 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |" in text
    assert f"- {shadowread.NO_TICK}: 1" in text
    assert "- no template, stat, blend row: 1" in text
    assert "| P72 | 60% to 90% of the round's questions hold all four, and at least 20 |" in text
    assert report.render_shadowread(tmp_path / "empty").startswith("No shadow round")


def test_a_shadow_job_past_its_timeout_is_listed_and_a_replaced_run_is_not(
    tmp_path: Path,
) -> None:
    # GitHub reports a job past its timeout-minutes as cancelled, like a run the
    # concurrency group replaced before it started; only the first ran any step.
    opened = {0: DAY_A}
    ticks = [TickSpec(DAY_A + timedelta(minutes=10), 970, forecast=[0])]

    def cancelled(run_id: int, minute: int) -> dict[str, Any]:
        at = (DAY_A + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"id": run_id, "name": "Tournament", "event": "schedule", "head_branch": "main",
                "run_started_at": at, "created_at": at, "status": "completed",
                "conclusion": "cancelled"}  # fmt: skip

    runs = _runs(tmp_path, ticks, [cancelled(971, 40), cancelled(972, 41)])
    body_runs = json.loads(runs.read_text())
    body_runs["jobs"] = {
        "971": [
            {"name": "poll", "conclusion": "success", "steps": []},
            {"name": "shadow", "conclusion": "cancelled", "steps": [
                {"number": 7, "name": "Shadow template", "conclusion": "cancelled"}]},
        ],
        "972": [],
    }  # fmt: skip
    runs.write_text(json.dumps(body_runs))
    branch = _branch(tmp_path, opened, ticks, fetched_at=datetime(2026, 12, 2, tzinfo=UTC))
    body, _ = shadowread.read(SLUG, branch, runs)
    assert body["failed_runs"] == [
        {
            "run_id": 971,
            "started": "2026-11-30T00:45:00.000000Z",
            "conclusion": "cancelled",
            "failed": [{"job": "shadow", "steps": ["Shadow template"]}],
        }
    ]

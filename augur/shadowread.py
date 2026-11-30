"""A shadow round read from outside, by one command (M20).

``augur shadowread --round SLUG --branch DIR --runs RUNS.json --json OUT [--check]``
reads only public data: a copy of the ``ledger`` branch (its ``shadow/`` exports and
``standings/`` snapshots) and the Tournament workflow's runs list
(``scripts/fetch_runs.py``). It writes one byte-stable snapshot with

- the first two ticks whose ``shadow`` job wrote an export, and whether the second
  forecast any question the first did;
- the chain's spacing since M17's merge: every gap, and the gaps after a run whose
  tick forecast at least one question;
- per UTC day the round's questions opened against the questions holding Augur's
  aggregate, a ``template``, a ``stat`` and a ``blend`` row (M17's ``--by-day``),
  and the ticks that started that day;
- for each question without all four, its cause from the exported
  ``question_outcomes``, or "no tick while open";
- the leakage scan of the rebuilt shadow ledger and the rows that are not dry runs;
- failed runs with their failed jobs and steps, where the runs list carries them;
- P70 to P72 as PLAN.md's ``m20-registration`` block defines them.

It decides nothing about the floor: the floor rule is ``augur floor``.
"""

from __future__ import annotations

import itertools
import json
import shutil
import sqlite3
import statistics
import tempfile
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from augur.clock import FixedClock, parse_iso, to_iso
from augur.errors import ConfigError
from augur.export import read_jsonl
from augur.importer import import_exports
from augur.leakage import scan_ledger
from augur.roundcov import ROLES, by_day, held_posts, utc_day
from augur.standings import RoundStandings, load_snapshot, read_outcomes

SNAPSHOT_DIR = Path("data/shadow")
SNAPSHOT_VERSION = 1
M17_MERGE = datetime(2026, 11, 27, 17, 46, 24, tzinfo=UTC)
WORKFLOW = "Tournament"
EVENTS = ("schedule", "workflow_dispatch")
P70_MINUTES = 60
P71_RANGE = (30.0, 50.0)
P71_MIN_GAPS = 5
P72_RANGE = (0.60, 0.90)
P72_MIN_N = 20
NO_TICK = "no tick while open"


# -- inputs ---------------------------------------------------------------------------


@dataclass
class Tick:
    """One export on the branch: ``shadow/<day>/<STAMP>-<RUN>-<ATTEMPT>.jsonl``."""

    name: str
    stamp: datetime
    run_id: int | None
    path: Path
    forecast: dict[int, str] = field(default_factory=dict)  # question id -> recorded_at

    def summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "started": to_iso(self.stamp),
            "run_id": self.run_id,
            "forecast": sorted(self.forecast),
        }


def _stamp(name: str) -> datetime:
    head = name.split("-", 1)[0]
    try:
        return datetime.strptime(head, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ConfigError(
            f"shadow export {name!r} does not start with its UTC stamp (YYYYMMDDTHHMMSSZ); "
            "is DIR a copy of the ledger branch?"
        ) from None


def _run_id(name: str) -> int | None:
    parts = name.split("-")
    return int(parts[1]) if len(parts) >= 3 and parts[1].isdigit() else None


def exports(branch: Path) -> list[Path]:
    """Every shadow export under ``branch/shadow``, oldest stamp first."""
    return sorted((branch / "shadow").glob("*/*.jsonl"), key=lambda p: (p.name, str(p)))


def read_tick(path: Path) -> Tick:
    """The questions a tick forecast: Augur's aggregates in runs that are not unrestricted."""
    name = path.name.removesuffix(".jsonl")
    tick = Tick(name=name, stamp=_stamp(name), run_id=_run_id(name), path=path)
    modes: dict[str, str] = {}
    aggregates: list[tuple[str, int, str]] = []
    for table, row in read_jsonl(path):
        if table == "runs":
            modes[str(row["run_id"])] = str(row["mode"])
        elif table == "forecasts" and row.get("kind") == "aggregate":
            aggregates.append(
                (str(row["run_id"]), int(row["question_id"]), str(row["recorded_at"]))
            )
    for run_id, qid, recorded in aggregates:
        if modes.get(run_id) != "unrestricted":
            known = tick.forecast.get(qid)
            tick.forecast[qid] = recorded if known is None else min(known, recorded)
    return tick


def _matches(snapshot: RoundStandings, slug: str) -> bool:
    if snapshot.round.slug == slug:
        return True
    start = (snapshot.round.start_date or "")[:10]
    return snapshot.round.slug == "minibench" and bool(start) and slug == f"minibench-{start}"


def round_snapshot(branch: Path, slug: str) -> tuple[RoundStandings | None, Path | None]:
    """The latest standings snapshot of the round on the branch, if any."""
    best: tuple[RoundStandings, Path] | None = None
    for path in sorted((branch / "standings").glob("*/*.json")):
        try:
            snap = load_snapshot(path)
        except ConfigError:
            continue
        if _matches(snap, slug) and (best is None or snap.fetched_at > best[0].fetched_at):
            best = (snap, path)
    return (best[0], best[1]) if best else (None, None)


def load_runs(path: Path) -> dict[str, Any]:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(
            f"cannot read the runs list {path} ({exc}); save it with "
            "python3 scripts/fetch_runs.py --since 2026-11-27T17:46:24Z --out PATH"
        ) from None
    if not isinstance(body, dict) or not isinstance(body.get("workflow_runs"), list):
        raise ConfigError(f"{path} has no workflow_runs list; save it with scripts/fetch_runs.py")
    return body


def _when(text: Any) -> datetime:
    return parse_iso(str(text)) if text else M17_MERGE


def kept_runs(runs: dict[str, Any], since: datetime = M17_MERGE) -> list[dict[str, Any]]:
    """Runs on ``main`` started by the schedule or a dispatch since ``since``, oldest first."""
    out = []
    for run in runs["workflow_runs"]:
        if run.get("event") not in EVENTS or run.get("head_branch") != "main":
            continue
        if run.get("name") != WORKFLOW:
            continue
        start = _when(run.get("run_started_at") or run.get("created_at"))
        if start >= since:
            out.append({**run, "_start": start})
    return sorted(out, key=lambda r: (r["_start"], int(r.get("id") or 0)))


# -- the reading ----------------------------------------------------------------------


def _median(values: Sequence[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def spacing(runs: list[dict[str, Any]], ticks: Sequence[Tick]) -> dict[str, Any]:
    """All gaps between consecutive kept runs, and those after a run whose tick forecast."""
    forecasting = {t.run_id for t in ticks if t.forecast and t.run_id is not None}
    gaps: list[float] = []
    after: list[float] = []
    for a, b in itertools.pairwise(runs):
        gap = round((b["_start"] - a["_start"]).total_seconds() / 60, 1)
        gaps.append(gap)
        if a.get("id") in forecasting:
            after.append(gap)
    return {
        "since": to_iso(M17_MERGE),
        "runs": len(runs),
        "gaps": len(gaps),
        "median": _median(gaps),
        "largest": max(gaps) if gaps else None,
        "smallest": min(gaps) if gaps else None,
        "within_10_of_30": sum(1 for g in gaps if abs(g - 30) <= 10),
        "after_forecast": {"gaps": len(after), "median": _median(after), "values": after},
    }


def _failures(runs: list[dict[str, Any]], jobs: dict[str, Any]) -> list[dict[str, Any]]:
    """Failed runs, and cancelled runs a job of which was cut off after it started.

    A job past its ``timeout-minutes`` is reported as cancelled, so a tick cut off by its
    timeout is a cancelled run; a run the concurrency group replaced before it started
    has no job with a step, and is not a failure."""
    bad = ("failure", "timed_out", "cancelled")
    out = []
    for run in runs:
        conclusion = run.get("conclusion")
        if conclusion not in bad:
            continue
        failed = []
        for job in jobs.get(str(run.get("id")), []):
            if job.get("conclusion") in bad:
                steps = [s["name"] for s in job.get("steps") or [] if s.get("conclusion") in bad]
                failed.append({"job": job.get("name"), "steps": steps})
        if conclusion == "cancelled" and not any(f["steps"] for f in failed):
            continue
        out.append(
            {
                "run_id": run.get("id"),
                "started": to_iso(run["_start"]),
                "conclusion": run.get("conclusion"),
                "failed": failed if str(run.get("id")) in jobs else None,
            }
        )
    return out


def _non_dry(db: Path) -> dict[str, int]:
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        runs = conn.execute("SELECT COUNT(*) FROM runs WHERE mode != 'dry_run'").fetchone()[0]
        subs = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE status != 'dry_run'"
        ).fetchone()[0]
    return {"runs": int(runs), "submissions": int(subs)}


def _verdict_range(value: float, low: float, high: float) -> str:
    return "held" if low <= value <= high else "failed"


def predictions(
    snapshot: RoundStandings | None,
    as_of: datetime,
    first_forecast: datetime | None,
    after: dict[str, Any],
    complete: bool,
    covered: int,
) -> list[dict[str, str]]:
    """P70 to P72 under PLAN.md's ``m20-registration`` block."""
    opens = sorted(
        parse_iso(q.opens_at) for q in (snapshot.questions if snapshot else []) if q.opens_at
    )
    if not opens:
        p70 = ("not yet readable", "the round has not opened")
    else:
        deadline = opens[0] + timedelta(minutes=P70_MINUTES)
        if first_forecast is not None:
            minutes = (first_forecast - opens[0]).total_seconds() / 60
            reading = f"first aggregate {minutes:.1f} min after the first opens_at"
            p70 = ("held" if first_forecast <= deadline else "failed", reading)
        elif as_of > deadline:
            p70 = ("failed", f"no round question forecast by {to_iso(deadline)}")
        else:
            p70 = ("not yet readable", "the round opened less than 60 minutes ago")
    median = after["median"]
    if median is None or after["gaps"] < P71_MIN_GAPS:
        reading = f"{after['gaps']} gap(s) after a forecasting tick"
        if median is not None:
            reading += f", median {median:.1f} min"
        p71 = ("not readable" if complete else "not yet readable", reading)
    else:
        reading = f"median {median:.1f} min over {after['gaps']} gaps"
        verdict = _verdict_range(median, *P71_RANGE) if complete else "not yet readable"
        p71 = (verdict, reading)
    n = len(snapshot.questions) if snapshot else 0
    share = covered / n if n else 0.0
    reading = f"{covered} of {n} hold all four ({100 * share:.1f}%)" if n else "no question yet"
    if complete:
        ok = P72_RANGE[0] <= share <= P72_RANGE[1] and covered >= P72_MIN_N
        p72 = ("held" if ok else "failed", reading)
    else:
        p72 = ("not yet readable", reading)
    return [
        {"id": "P70", "rule": "first aggregate within 60 min of the first opens_at",
         "verdict": p70[0], "reading": p70[1]},
        {"id": "P71", "rule": "median gap after a forecasting tick in [30, 50] min",
         "verdict": p71[0], "reading": p71[1]},
        {"id": "P72", "rule": "60% to 90% of the round's questions hold all four, and at least 20",
         "verdict": p72[0], "reading": p72[1]},
    ]  # fmt: skip


def _cause(has: dict[str, bool], rows: list[Any], question_id: int | None) -> str:
    if question_id is not None and rows:
        latest = max(rows, key=lambda r: (r.recorded_at, r.run_id))
        if latest.status != "forecast":
            return f"{latest.status}: {latest.reason}"
    if not has["augur"] and not rows:
        return NO_TICK
    missing = [role for role in ROLES if not has[role]]
    return "no " + ", ".join(missing) + " row"


def read(slug: str, branch: Path, runs_path: Path) -> tuple[dict[str, Any], Path | None]:
    """The snapshot, and the standings file it read (for ``--keep``)."""
    ticks = [read_tick(p) for p in exports(branch)]
    snapshot, snapshot_path = round_snapshot(branch, slug)
    runs_body = load_runs(runs_path)
    runs = kept_runs(runs_body)
    newest = max((r["_start"] for r in runs), default=None)
    stamps = [t for t in (snapshot.fetched_at if snapshot else None, newest) if t is not None]
    as_of = max(stamps) if stamps else M17_MERGE
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "shadow.sqlite"
        import_exports([branch / "shadow"] if ticks else [], db, FixedClock(as_of))
        violations = scan_ledger(db)
        non_dry = _non_dry(db)
        outcomes = read_outcomes([db])
        days = by_day(snapshot, [db]) if snapshot else []
        held = _held_by_post(snapshot, db) if snapshot else {}
    round_qids = {q.question_id for q in snapshot.questions} if snapshot else set()
    first_forecast = min(
        (parse_iso(at) for t in ticks for q, at in t.forecast.items() if q in round_qids),
        default=None,
    )
    ticks_by_day: dict[str, int] = {}
    for t in ticks:
        ticks_by_day[t.stamp.date().isoformat()] = (
            ticks_by_day.get(t.stamp.date().isoformat(), 0) + 1
        )
    day_rows = [
        {
            "day": d.day,
            "opened": d.opened,
            **{role: d.held[role] for role in ROLES},
            "all_four": d.all_four,
            "ticks": ticks_by_day.get(d.day, 0) if d.day != "total" else len(ticks),
        }
        for d in days
    ]
    without: list[dict[str, Any]] = []
    covered = 0
    for q in snapshot.questions if snapshot else []:
        has = held[q.post_id]
        if all(has.values()):
            covered += 1
            continue
        rows = outcomes.get(q.question_id, []) if q.question_id is not None else []
        without.append(
            {
                "post_id": q.post_id,
                "opened": utc_day(q.opens_at) or "unknown",
                "rows": [role for role in ROLES if has[role]],
                "cause": _cause(has, rows, q.question_id),
            }
        )
    closes = [
        parse_iso(q.closes_at) for q in (snapshot.questions if snapshot else []) if q.closes_at
    ]
    complete = bool(
        snapshot
        and snapshot.questions
        and len(closes) == len(snapshot.questions)
        and max(closes) < snapshot.fetched_at
    )
    space = spacing(runs, ticks)
    first_two = ticks[:2]
    overlap = (
        sorted(set(first_two[0].forecast) & set(first_two[1].forecast))
        if len(first_two) == 2
        else None
    )
    body = {
        "version": SNAPSHOT_VERSION,
        "round": slug,
        "as_of": to_iso(as_of),
        "runs_fetched_at": runs_body.get("fetched_at"),
        "standings": {
            "file": snapshot_path.name if snapshot_path else None,
            "fetched_at": to_iso(snapshot.fetched_at) if snapshot else None,
            "questions": len(snapshot.questions) if snapshot else 0,
            "first_opens_at": min(
                (q.opens_at for q in snapshot.questions if q.opens_at), default=None
            )
            if snapshot
            else None,
            "complete": complete,
        },
        "ticks": {
            "exports": len(ticks),
            "forecasting": sum(1 for t in ticks if t.forecast),
            "first_two": [t.summary() for t in first_two],
            "second_repeats_first": overlap,
            "first_two_forecasting": [t.summary() for t in ticks if t.forecast][:2],
        },
        "spacing": space,
        "by_day": day_rows,
        "without_all_four": without,
        "leakage_violations": len(violations),
        "not_dry_run": non_dry,
        "failed_runs": _failures(runs, runs_body.get("jobs") or {}),
        "predictions": predictions(
            snapshot, as_of, first_forecast, space["after_forecast"], complete, covered
        ),
    }
    return body, snapshot_path


def _held_by_post(snapshot: RoundStandings, db: Path) -> dict[int, dict[str, bool]]:
    held, _opened = held_posts([db])
    return {
        q.post_id: {role: q.post_id in held[role] for role in ROLES} for q in snapshot.questions
    }


def dumps(body: dict[str, Any]) -> str:
    return json.dumps(body, sort_keys=True, indent=1, ensure_ascii=False) + "\n"


def keep_inputs(
    branch: Path, runs_path: Path, standings: Path | None, out: Path
) -> tuple[Path, Path]:
    """Copy what the reading read (the shadow tree, the round's one standings snapshot and
    the runs list) to ``out``, so ``--check`` re-reads exactly these bytes."""
    kept_branch = out / "branch"
    if kept_branch.exists():
        shutil.rmtree(kept_branch)
    (kept_branch / "shadow").mkdir(parents=True)
    if (branch / "shadow").is_dir():
        shutil.copytree(branch / "shadow", kept_branch / "shadow", dirs_exist_ok=True)
    if standings is not None:
        target = kept_branch / "standings" / standings.parent.name
        target.mkdir(parents=True)
        shutil.copy2(standings, target / standings.name)
    kept_runs_path = out / "runs.json"
    shutil.copy2(runs_path, kept_runs_path)
    return kept_branch, kept_runs_path


# -- text -----------------------------------------------------------------------------


def lines(body: dict[str, Any]) -> list[str]:
    st = body["standings"]
    out = [
        f"{body['round']} read from outside, as of {body['as_of']} "
        f"(standings {st['file'] or 'none yet'}; {st['questions']} question(s), "
        f"{'all closed' if st['complete'] else 'not all closed'})",
    ]
    tk = body["ticks"]
    out.append(f"shadow exports: {tk['exports']}, of which {tk['forecasting']} forecast a question")
    for t in tk["first_two"]:
        out.append(f"  tick {t['name']}: forecast {len(t['forecast'])}")
    if tk["second_repeats_first"] is not None:
        rep = tk["second_repeats_first"]
        out.append(f"  second tick repeats {len(rep)} of the first's questions")
    sp = body["spacing"]
    out.append(
        f"chain since {sp['since']}: {sp['runs']} runs, {sp['gaps']} gaps, median "
        f"{sp['median']} min, largest {sp['largest']}, {sp['within_10_of_30']} within 10 of 30; "
        f"after a forecasting tick {sp['after_forecast']['gaps']} gaps, median "
        f"{sp['after_forecast']['median']}"
    )
    for d in body["by_day"]:
        cells = ", ".join(f"{role} {d[role]}" for role in ROLES)
        out.append(
            f"  {d['day']}: opened {d['opened']}; {cells}; all four {d['all_four']}; "
            f"ticks {d['ticks']}"
        )
    for w in body["without_all_four"]:
        out.append(f"  post {w['post_id']} ({w['opened']}): {w['cause']}")
    nd = body["not_dry_run"]
    out.append(
        f"leakage violations {body['leakage_violations']}; not dry runs: {nd['runs']} run(s), "
        f"{nd['submissions']} submission(s)"
    )
    for f in body["failed_runs"]:
        out.append(f"  failed run {f['run_id']} ({f['started']}): {f['failed']}")
    for p in body["predictions"]:
        out.append(f"{p['id']}: {p['verdict']} ({p['reading']})")
    return out

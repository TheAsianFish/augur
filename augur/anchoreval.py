"""M24's offline reading: reach on the 97 in-sample titles, and the anchored ones scored.

``augur anchor --record`` (network; ``METACULUS_TOKEN`` for the posts) writes
three inputs: ``data/anchor/questions.json`` (each numeric and discrete post's
title, open time and scaling), ``data/ledgers/m24-anchor.sqlite`` (every
reached question's values as of its open, admitted through the leakage gate
in a backtest run) and ``data/anchor/outcomes.json`` (what each source
published for the target, read after it). ``augur anchor [--check]`` reads
only those, rebuilds every CDF from the admitted values and writes
``data/anchor/m24-anchor.json``; ``--check`` compares, as ``make eval`` does.

Everything here is labelled in-sample (the registry was written by reading
these titles) and descriptive (PLAN.md, ``m24-registration`` item 4).
"""

from __future__ import annotations

import json
import re
import sqlite3
import statistics
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from augur.anchor import (
    ANCHOR,
    CLASSES,
    REPO,
    AnchorAbstain,
    AnchorForecast,
    Match,
    Registry,
    anchor_cdf,
    load_registry,
    match_title,
    score_outcome,
)
from augur.clock import to_iso
from augur.errors import AugurError, ConfigError, SearchError
from augur.leakage import RunMode, admit_source
from augur.ledger import Ledger
from augur.questions import CONTINUOUS_TYPES, Question, question_from_post

QUESTIONS_PATH = REPO / "data" / "anchor" / "questions.json"
OUTCOMES_PATH = REPO / "data" / "anchor" / "outcomes.json"
LEDGER_PATH = REPO / "data" / "ledgers" / "m24-anchor.sqlite"
SNAPSHOT_PATH = REPO / "data" / "anchor" / "m24-anchor.json"
TOURNAMENT = "m24-anchor"
MIN_SCORED = 10
"""P86 and P87 are not readable below this many scored questions."""
IN_SAMPLE_REACH = 22
"""P84's count by construction."""

_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\S+)$", re.M)


# -- the posts ---------------------------------------------------------------------------


def slim_post(post: Mapping[str, Any]) -> dict[str, Any]:
    """What :func:`question_from_post` needs from a post, and nothing a bot token hides."""
    q = post["question"]
    keep = (
        "id",
        "type",
        "title",
        "status",
        "open_time",
        "scheduled_close_time",
        "scheduled_resolve_time",
        "unit",
        "open_lower_bound",
        "open_upper_bound",
    )
    scaling = {k: v for k, v in (q.get("scaling") or {}).items() if k != "continuous_range"}
    return {
        "id": post["id"],
        "title": post.get("title", ""),
        "question": {**{k: q.get(k) for k in keep}, "scaling": scaling},
    }


def in_sample_posts(registry: Registry) -> list[int]:
    """The 97 numeric and discrete post ids of the three in-sample snapshots."""
    ids: list[int] = []
    for rel in registry.snapshots:
        data = json.loads((REPO / rel).read_text(encoding="utf-8"))
        ids.extend(
            int(q["post_id"]) for q in data["questions"] if q.get("type") in CONTINUOUS_TYPES
        )
    return sorted(ids)


def _round_name(value: Any) -> str:
    if isinstance(value, Mapping):
        return str(value.get("slug") or value.get("name") or "")
    return str(value or "")


def reach(snapshot: Mapping[str, Any], registry: Registry) -> dict[str, Any]:
    """P85's reading: how many of a round's numeric and discrete titles the frozen registry reaches.

    Reads only the titles of a standings snapshot (``augur standings --round R --out F``);
    no value is fetched and no outcome read.
    """
    titles = [
        (int(q["post_id"]), str(q.get("title", "")))
        for q in snapshot["questions"]
        if q.get("type") in CONTINUOUS_TYPES
    ]
    by_rule: dict[str, int] = {}
    reached: list[dict[str, Any]] = []
    for pid, title in titles:
        m = match_title(title, registry)
        if m is not None:
            by_rule[m.rule] = by_rule.get(m.rule, 0) + 1
            reached.append({"post_id": pid, "rule": m.rule, "series": m.key, "title": title})
    n = len(titles)
    share = len(reached) / n if n else None
    held = None if share is None else (0.10 <= share <= 0.25 and share < IN_SAMPLE_REACH / 97)
    return {
        "round": _round_name(snapshot.get("round")),
        "questions": n,
        "reached": len(reached),
        "share": None if share is None else round(share, 4),
        "by_rule": dict(sorted(by_rule.items())),
        "rows": reached,
        "P85": _verdict(held),
    }


P88_MIN_N = 5


def versus_template(posts: set[int], ledgers: Sequence[Path]) -> dict[str, Any]:
    """P88's reading: the anchor row against the shadow template's, as the floor rule scores.

    On each resolved numeric or discrete question of ``posts`` whose pooled ledgers hold
    both an ``anchor`` and a ``template`` reference row: Metaculus's head-to-head of the
    anchor's CDF against the template's, the mean and its 90% bootstrap interval (the
    floor rule's resamples and seed). Reported, never a rule that changes a default.
    """
    from augur import floor, scorecard
    from augur.score import clustered_bootstrap, head_to_head

    rows: list[dict[str, Any]] = []
    for s in scorecard.load(ledgers).scored:
        if s.post_id not in posts or s.question_type not in CONTINUOUS_TYPES:
            continue
        mine, theirs = s.references.get(ANCHOR), s.references.get(floor.TEMPLATE)
        if mine is None or theirs is None:
            continue
        h = head_to_head(s.question_type, s.p(mine), s.p(theirs))
        rows.append({"post_id": s.post_id, "question_id": s.question_id, "h": round(h, 4)})
    rows.sort(key=lambda r: r["post_id"])
    hs = [r["h"] for r in rows]
    est = (
        clustered_bootstrap(hs, level=floor.LEVEL, resamples=floor.RESAMPLES, seed=floor.SEED)
        if hs
        else None
    )
    held = None if est is None or len(hs) < P88_MIN_N else est.mean > 0
    return {
        "n": len(hs),
        "mean": None if est is None else round(est.mean, 4),
        "low": None if est is None else round(est.low, 4),
        "high": None if est is None else round(est.high, 4),
        "rows": rows,
        "P88": _verdict(held),
    }


def load_questions(path: Path = QUESTIONS_PATH) -> list[Question]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [question_from_post(p) for p in data["posts"]]


# -- recording ---------------------------------------------------------------------------


@dataclass
class RecordReport:
    run_id: str
    recorded: int = 0
    failed: int = 0
    unreached: int = 0


async def record(
    *,
    questions: Sequence[Question],
    registry: Registry,
    fetcher: Any,
    ledger: Ledger,
    code_version: str,
    out: Callable[[str], None] = print,
    done: set[int] | None = None,
    previous: Mapping[str, Any] | None = None,
) -> tuple[RecordReport, dict[str, Any]]:
    """Each reached question's values as of its open, then its outcome (no model call).

    Resumable: a question in ``done`` (it already has admitted values in the
    ledger) is not asked again, and ``previous`` outcomes are kept.
    """
    run_id = ledger.start_run(
        mode=RunMode.BACKTEST,
        tournament=TOURNAMENT,
        provider="anchor",
        model="none",
        settings={"registry_sha256": registry.sha256, "questions": len(questions)},
        code_version=code_version,
    )
    report = RecordReport(run_id)
    outcomes: dict[str, Any] = dict(previous or {})
    for q in questions:
        m = match_title(q.title, registry)
        if m is None:
            report.unreached += 1
            continue
        have = q.post_id in (done or set())
        if not have:
            ledger.record_question(run_id, q, q.open_time, {"post_id": q.post_id, "rule": m.rule})
            try:
                fetched = await fetcher.fetch(m, q.open_time)
            except (SearchError, AugurError) as exc:
                report.failed += 1
                _skip(ledger, run_id, q, f"the lookup failed: {exc}")
                out(f"post {q.post_id}: {m.describe()}: lookup failed ({exc})")
            else:
                ledger.record_source(fetched.source)
                admission = admit_source(fetched.source, q.open_time, RunMode.BACKTEST)
                ledger.record_admission(run_id, q.question_id, admission)
                if admission.admitted:
                    report.recorded += 1
                else:
                    _skip(ledger, run_id, q, f"refused by the leakage gate: {admission.reason}")
                out(
                    f"post {q.post_id}: {m.describe()}: {len(fetched.values)} values, "
                    f"{'admitted' if admission.admitted else 'refused'} ({admission.reason})"
                )
        if have and (outcomes.get(str(q.post_id)) or {}).get("value") is not None:
            continue
        try:
            got = await fetcher.outcome(m, q.open_time)
            outcomes[str(q.post_id)] = {
                "value": got.value,
                "evidence": got.evidence,
                "read_at": to_iso(got.read_at),
            }
        except (SearchError, AugurError) as exc:
            outcomes[str(q.post_id)] = {"value": None, "evidence": f"lookup failed: {exc}"}
        out(f"post {q.post_id}: outcome {outcomes[str(q.post_id)]['value']}")
    return report, outcomes


def _skip(ledger: Ledger, run_id: str, q: Question, reason: str) -> None:
    ledger.record_outcome(
        run_id=run_id,
        question_id=q.question_id,
        post_id=q.post_id,
        question_type=q.type,
        status="skipped",
        reason=reason[:300],
        submitted=False,
        closes_at=None,
        minutes_left=None,
        cost_usd=0.0,
        seconds=0.0,
    )


# -- the reading -------------------------------------------------------------------------


def admitted_values(path: Path) -> dict[int, list[tuple[date, float]]]:
    """Each question's admitted values (the latest admitted source), read back from the ledger."""
    out: dict[int, list[tuple[date, float]]] = {}
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT q.post_id, s.excerpt FROM source_uses u "
            "JOIN questions q ON q.run_id = u.run_id AND q.question_id = u.question_id "
            "JOIN sources s ON s.source_id = u.source_id "
            "WHERE u.admitted = 1 ORDER BY u.recorded_at, u.rowid"
        ).fetchall()
    for post_id, excerpt in rows:
        out[int(post_id)] = [
            (date.fromisoformat(d), float(v)) for d, v in _LINE.findall(str(excerpt))
        ]
    return out


def ledger_reasons(path: Path) -> dict[int, str]:
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT post_id, reason FROM question_outcomes ORDER BY recorded_at, rowid"
        ).fetchall()
    return {int(p): str(r) for p, r in rows}


def _verdict(held: bool | None) -> str:
    return "not yet readable" if held is None else ("held" if held else "failed")


def build(
    *,
    registry: Registry,
    questions: Sequence[Question],
    ledger_path: Path,
    outcomes: Mapping[str, Any],
) -> dict[str, Any]:
    """The reach table, the scored table and P84 to P87, from the committed inputs only."""
    values = admitted_values(ledger_path) if ledger_path.exists() else {}
    reasons = ledger_reasons(ledger_path) if ledger_path.exists() else {}
    rows: list[dict[str, Any]] = []
    for q in sorted(questions, key=lambda x: x.post_id):
        cls = registry.classes.get(q.post_id, "unlabelled")
        row: dict[str, Any] = {"post_id": q.post_id, "class": cls, "title": q.title}
        rows.append(row)
        m: Match | None = match_title(q.title, registry)
        if m is None:
            row["outcome"] = "not reached"
            continue
        row.update(rule=m.rule, series=m.key, target=m.target.isoformat())
        if q.scaling is None:
            row["outcome"] = "abstains: no usable scaling"
            continue
        got = values.get(q.post_id)
        if got is None:
            row["outcome"] = f"abstains: {reasons.get(q.post_id, 'no admitted values')}"
            continue
        arm = anchor_cdf(got, m, q.scaling)
        if isinstance(arm, AnchorAbstain):
            row["outcome"] = f"abstains: {arm.reason}"
            continue
        assert isinstance(arm, AnchorForecast)
        row.update(
            outcome="forecast",
            last=arm.last,
            last_day=arm.last_day.isoformat(),
            h=arm.h,
            changes=arm.changes,
            band=[round(arm.percentiles[0][1], 6), round(arm.percentiles[2][1], 6)],
            median=round(arm.percentiles[1][1], 6),
        )
        result = outcomes.get(str(q.post_id), {})
        value = result.get("value")
        row["evidence"] = result.get("evidence", "not read")
        if value is None:
            continue
        result_score = score_outcome(arm.cdf, q.scaling, float(value), q.type)
        row.update(
            resolved=float(value),
            baseline=round(result_score.baseline, 4),
            in_band=result_score.in_band,
        )
    by_class = []
    for cls in (*CLASSES, "unlabelled"):
        members = [r for r in rows if r["class"] == cls]
        if not members:
            continue
        by_class.append(
            {
                "class": cls,
                "questions": len(members),
                "reached": sum(1 for r in members if "rule" in r),
                "forecast": sum(1 for r in members if r["outcome"] == "forecast"),
            }
        )
    by_rule = []
    for rule in ("quoted", "vintaged", "counter"):
        members = [r for r in rows if r.get("rule") == rule]
        by_rule.append(
            {
                "rule": rule,
                "reached": len(members),
                "forecast": sum(1 for r in members if r["outcome"] == "forecast"),
                "scored": sum(1 for r in members if "baseline" in r),
            }
        )
    scored = [r for r in rows if "baseline" in r]
    reached = sum(1 for r in rows if "rule" in r)
    forecast = sum(1 for r in rows if r["outcome"] == "forecast")
    mean = statistics.fmean(r["baseline"] for r in scored) if scored else None
    share = sum(1 for r in scored if r["in_band"]) / len(scored) if scored else None
    readable = len(scored) >= MIN_SCORED
    predictions = [
        {
            "id": "P84",
            "rule": f"reach {IN_SAMPLE_REACH} of 97 by construction; forecasts on 15 to 20",
            "reading": f"reached {reached}, forecast on {forecast}",
            "verdict": _verdict(reached == IN_SAMPLE_REACH and 15 <= forecast <= 20),
        },
        {
            "id": "P85",
            "rule": "the 2026-12-14 round: 10% to 25% reached, a smaller share than 22 of 97",
            "reading": "the round has no snapshot yet",
            "verdict": _verdict(None),
        },
        {
            "id": "P86",
            "rule": "mean baseline score above 0 (n at least 10)",
            "reading": f"{mean:+.2f} on {len(scored)}" if mean is not None else "none scored",
            "verdict": _verdict(None if not readable or mean is None else mean > 0),
        },
        {
            "id": "P87",
            "rule": "10% to 90% band holds 60% to 95% of outcomes (n at least 10)",
            "reading": (
                f"{sum(1 for r in scored if r['in_band'])} of {len(scored)} ({share:.0%})"
                if share is not None
                else "none scored"
            ),
            "verdict": _verdict(None if not readable or share is None else 0.6 <= share <= 0.95),
        },
        {
            "id": "P88",
            "rule": "the 2026-12-14 round: anchor beats the shadow template head to head (n 5+)",
            "reading": "the round has not opened",
            "verdict": _verdict(None),
        },
    ]
    return {
        "version": 1,
        "registry_sha256": registry.sha256,
        "label": "in-sample (the registry was written by reading these titles); descriptive",
        "questions": len(rows),
        "reached": reached,
        "forecast": forecast,
        "scored": len(scored),
        "mean_baseline": None if mean is None else round(mean, 4),
        "band_share": None if share is None else round(share, 4),
        "by_class": by_class,
        "by_rule": by_rule,
        "predictions": predictions,
        "rows": rows,
    }


def render(snapshot: Mapping[str, Any]) -> str:
    return json.dumps(snapshot, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def run(*, check: bool, path: Path = SNAPSHOT_PATH) -> tuple[int, str]:
    """Build the snapshot from the committed inputs; with ``check``, compare instead of write."""
    registry = load_registry()
    if not QUESTIONS_PATH.exists():
        raise ConfigError(f"{QUESTIONS_PATH} is missing: run `augur anchor --record` first")
    questions = load_questions()
    outcomes = (
        json.loads(OUTCOMES_PATH.read_text(encoding="utf-8")) if OUTCOMES_PATH.exists() else {}
    )
    fresh = render(
        build(registry=registry, questions=questions, ledger_path=LEDGER_PATH, outcomes=outcomes)
    )
    if check:
        committed = path.read_text(encoding="utf-8") if path.exists() else ""
        if committed != fresh:
            return 1, f"{path} differs from a fresh `augur anchor` run"
        return 0, f"{path}: equal to a fresh run"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(fresh, encoding="utf-8")
    return 0, f"wrote {path}"


def summary_lines(snapshot: Mapping[str, Any]) -> list[str]:
    lines = [
        f"M24 anchor ({snapshot['label']}): {snapshot['reached']} of {snapshot['questions']} "
        f"reached, {snapshot['forecast']} forecast, {snapshot['scored']} scored"
    ]
    for p in snapshot["predictions"]:
        lines.append(f"{p['id']}: {p['verdict']} ({p['reading']})")
    return lines

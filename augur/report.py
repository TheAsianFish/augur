"""``augur report``: the generated parts of RESULTS.md, rendered from the ledgers.

RESULTS.md mixes prose with blocks this module writes. A block sits between
two markers::

    <!-- augur:begin NAME -->
    ...generated, do not edit...
    <!-- augur:end NAME -->

``augur report`` replaces each block's body with a fresh render from the
committed ledgers and snapshots, and ``augur report --check`` (and a unit
test) fails when the committed file differs from a render, so a number in a
block can never drift from the data it came from. Every render is offline
and deterministic: bootstraps are seeded, and nothing reads the clock.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import statistics
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from augur import (
    earlyread,
    entrants,
    fbcompare,
    fbdataset,
    fbdataset_eval,
    fbseason,
    fbseason_eval,
    fbtemplate,
    fbtemplate_eval,
    pooled,
    power,
    q2,
    q3,
    q13,
    readercmp,
    replay,
    rereads,
    roundcov,
    scorecard,
    shadowread,
    standings,
    surrogate,
)
from augur.clock import to_iso
from augur.config import Settings
from augur.forecastbench import load_set
from augur.llm.catalog import Catalog
from augur.score import Z_95, Estimate, detectable_effect

# The spread of one bot's per-question spot peer score, derived in PLAN.md from
# the Spring 2026 winner's interval: 3.71 / 1.96 * sqrt(288) = 32 points.
PEER_SD = 32.0

REPO = Path(__file__).resolve().parent.parent
LEDGERS = Path("data/ledgers")
FORECASTBENCH_LEDGER = LEDGERS / "m4-forecastbench-qwen.sqlite"
FORECASTBENCH_SOURCE = Path("data/forecastbench/2026-05-24.source.json")

_BLOCK = re.compile(
    r"(<!-- augur:begin (?P<name>[a-z0-9-]+) -->\n)(?P<body>.*?)(<!-- augur:end (?P=name) -->)",
    re.S,
)


class ReportError(ValueError):
    pass


@dataclass(frozen=True)
class Block:
    name: str
    render: Callable[[Path], str]


def _ledgers(root: Path) -> list[Path]:
    return sorted((root / LEDGERS).glob("*.sqlite"))


def _est(e: Estimate, digits: int) -> str:
    return f"{e.mean:.{digits}f} [{e.low:.{digits}f}, {e.high:.{digits}f}]"


def _signed(e: Estimate, digits: int) -> str:
    return f"{e.mean:+.{digits}f} [{e.low:+.{digits}f}, {e.high:+.{digits}f}]"


# -- blocks -------------------------------------------------------------------


def render_forecastbench(root: Path) -> str:
    path = root / FORECASTBENCH_LEDGER
    source = json.loads((root / FORECASTBENCH_SOURCE).read_text(encoding="utf-8"))
    loaded = scorecard.load([path], modes=["backtest"])
    if not loaded.scored:
        return (
            f"No resolved question in `{FORECASTBENCH_LEDGER}` yet: run "
            "`augur resolve --forecastbench` on it.\n"
        )
    summary = scorecard.summarise(loaded.scored)
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        runs = conn.execute(
            "SELECT run_id, started_at, model, code_version, settings_json FROM runs "
            "WHERE mode = 'backtest' ORDER BY started_at"
        ).fetchall()
        calls, failed, out_tokens, cost, ms = conn.execute(
            "SELECT count(*), sum(error IS NOT NULL), sum(output_tokens), sum(cost_usd), "
            "sum(latency_ms) FROM llm_calls"
        ).fetchone()
        outcomes = dict(
            conn.execute("SELECT status, count(*) FROM question_outcomes GROUP BY status")
        )
    draws = sorted({json.loads(r[4]).get("forecasters") for r in runs} - {None})
    models = sorted({str(r[2]) for r in runs})
    b = summary.brier
    if b is None:
        raise ReportError("the ForecastBench set should be binary")
    rows = [
        "| Forecaster | Brier [95% CI] | Baseline score | Augur minus it: Brier [95% CI] "
        "| MDE (Brier) | Augur over it: head-to-head [95% CI] | MDE (points) |",
        "|---|---|---|---|---|---|---|",
        f"| **Augur**, {', '.join(models)}, no retrieval | {_est(b, 4)} "
        f"| {_est(summary.baseline, 1)} | | | | |",
    ]
    for c in summary.comparisons:
        if c.brier_diff is None or c.other_brier is None:
            continue
        label = {"market": "Market price at the freeze date (not shown to Augur)"}.get(
            c.against, c.against.capitalize()
        )
        rows.append(
            f"| {label} | {c.other_brier:.4f} | {c.other_baseline:.1f} "
            f"| {_signed(c.brier_diff, 4)} | {c.brier_diff.mde:.4f} "
            f"| {_signed(c.head_to_head, 1)} | {c.head_to_head.mde:.1f} |"
        )
    removed = "; ".join(f"{n} {why}" for why, n in source["removed"].items())
    freezes = sorted({s.opened.strftime("%Y-%m-%d %H:%M") for s in loaded.scored})
    lines = [
        f"Question set `{Path(source['urls']['questions']).name}` (ForecastBench, "
        f"CC BY-SA 4.0): {source['total']} questions; removed {removed}; "
        f"**{summary.n} scored** ({summary.binary_n} binary, "
        f"{summary.base_rate:.1%} resolved Yes).",
        "",
        *rows,
        "",
        f"Method: {len(runs)} backtest run(s) in `{FORECASTBENCH_LEDGER}` "
        f"(code {', '.join(sorted({str(r[3]) for r in runs}))}); "
        f"{', '.join(str(d) for d in draws)} draw(s) per question, median; clock pinned to "
        f"each question's freeze date ({', '.join(freezes)} UTC); no sources. "
        f"{calls} model calls ({failed or 0} failed), {out_tokens or 0:,} output tokens, "
        f"{(ms or 0) / 3_600_000:.1f} h of model time on a 4-core CPU, cost ${cost or 0:.2f}. "
        f"Outcomes: {', '.join(f'{k} {v}' for k, v in sorted(outcomes.items()))}. "
        f"Intervals: paired bootstrap over questions, {summary.baseline.resamples:,} "
        f"resamples, seed {summary.baseline.seed}; MDE is the true difference this n would "
        "detect with 80% power at the 5% level. The base rate is the scored set's own, known "
        "only after the fact.",
    ]
    return "\n".join(lines) + "\n"


def render_live(root: Path) -> str:
    """Augur on resolved live questions, against the template and the community."""
    paths = _ledgers(root)
    live = [p for p in paths if _count(p, "SELECT count(*) FROM runs WHERE mode = 'live'")]
    questions: dict[int, tuple[str, bool]] = {}
    references: dict[str, set[int]] = {}
    for p in live:
        with closing(sqlite3.connect(f"file:{p}?mode=ro", uri=True)) as conn:
            for qid, tournament, posted in conn.execute(
                "SELECT q.question_id, r.tournament, EXISTS (SELECT 1 FROM submissions s "
                "WHERE s.question_id = q.question_id AND s.run_id = q.run_id "
                "AND s.kind = 'forecast' AND s.status = 'submitted') "
                "FROM questions q JOIN runs r ON r.run_id = q.run_id WHERE r.mode = 'live'"
            ):
                before = questions.get(int(qid), ("", False))
                questions[int(qid)] = (str(tournament), before[1] or bool(posted))
    for p in paths:
        with closing(sqlite3.connect(f"file:{p}?mode=ro", uri=True)) as conn:
            if _has(conn, "reference_forecasts"):
                for qid, who in conn.execute(
                    "SELECT question_id, forecaster FROM reference_forecasts"
                ):
                    references.setdefault(str(who), set()).add(int(qid))
    posted = {q: t for q, (t, p) in questions.items() if p}
    by_tournament: dict[str, int] = {}
    for t in posted.values():
        by_tournament[t] = by_tournament.get(t, 0) + 1
    loaded = scorecard.load(paths, modes=["live"])
    tour = ", ".join(f"{t} {n}" for t, n in sorted(by_tournament.items())) or "none"
    refs = (
        ", ".join(f"{who} on {len(qs & set(questions))}" for who, qs in sorted(references.items()))
        or "none"
    )
    lines = [
        f"Live questions in the committed ledgers: {len(questions)}; "
        f"posted by Augur: {len(posted)} ({tour}). Reference forecasts recorded: {refs}. "
        f"With a resolution in the ledger: {len(loaded.scored) + loaded.annulled}; "
        f"annulled {loaded.annulled}; scored **{len(loaded.scored)}**.",
        "",
    ]
    if not loaded.scored:
        lines += [
            "Nothing is scored yet, so no interval and no detectable effect can be computed "
            "from data. Until there is a measured spread, the detectable effect at the sizes "
            f"this season can reach, for a per-question spread of {PEER_SD:.0f} points "
            "(PLAN.md, from the Spring 2026 winner's interval; a paired difference against "
            "the same-model template is likely tighter, and M4's first resolved round "
            "replaces this with the measured one):",
            "",
            "| Resolved questions | Detectable mean difference (points per question, "
            "80% power, 5% two-sided) |",
            "|---|---|",
        ]
        for n in (30, 60, 120, 300):
            lines.append(f"| {n} | {detectable_effect(PEER_SD, n):.1f} |")
        return "\n".join(lines) + "\n"
    summary = scorecard.summarise(loaded.scored, cluster="week")
    lines += [
        "| Against | Questions | Augur over it: head-to-head [95% CI] | MDE (points) |",
        "|---|---|---|---|",
    ]
    for c in summary.comparisons:
        lines.append(
            f"| {c.against} | {c.n} | {_signed(c.head_to_head, 1)} | {c.head_to_head.mde:.1f} |"
        )
    lines.append("")
    lines.append(f"Augur's baseline score: {_est(summary.baseline, 1)} over {summary.n}.")
    return "\n".join(lines) + "\n"


def render_ledgers(root: Path) -> str:
    rows = [
        "| Ledger | Runs (modes) | Questions | Model calls | Forecasts (aggregate) "
        "| Posted | Resolutions | References |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for p in _ledgers(root):
        with closing(sqlite3.connect(f"file:{p}?mode=ro", uri=True)) as conn:
            modes = ", ".join(
                f"{m} {n}"
                for m, n in conn.execute(
                    "SELECT mode, count(*) FROM runs GROUP BY mode ORDER BY mode"
                )
            )
            runs = conn.execute("SELECT count(*) FROM runs").fetchone()[0]
            qs = conn.execute("SELECT count(DISTINCT question_id) FROM questions").fetchone()[0]
            calls = conn.execute("SELECT count(*) FROM llm_calls").fetchone()[0]
            aggs = conn.execute(
                "SELECT count(*) FROM forecasts WHERE kind = 'aggregate'"
            ).fetchone()[0]
            posted = conn.execute(
                "SELECT count(*) FROM submissions WHERE kind = 'forecast' AND status = 'submitted'"
            ).fetchone()[0]
            res = refs = 0
            if _has(conn, "resolutions"):
                res = conn.execute("SELECT count(*) FROM resolutions").fetchone()[0]
                refs = conn.execute("SELECT count(*) FROM reference_forecasts").fetchone()[0]
        rows.append(
            f"| `{p.name}` | {runs} ({modes or '-'}) | {qs} | {calls} | {aggs} | {posted} "
            f"| {res} | {refs} |"
        )
    return "\n".join(rows) + "\n"


STANDINGS = Path("data/standings")


def render_standings(root: Path) -> str:
    """Each committed round snapshot: the table, and why Augur has no row in it."""
    ledgers = _ledgers(root)
    outcomes = standings.read_outcomes(ledgers)
    parts: list[str] = []
    for path in sorted((root / STANDINGS).glob("*.json")):
        round_ = standings.load_snapshot(path)
        text = standings.render(round_, None)
        kept: list[str] = []
        for line in text.splitlines():
            if line.startswith("### Questions Augur did not forecast"):
                break
            kept.append("#### " + line[3:] if line.startswith("## ") else line)
        while kept and not kept[-1].strip():
            kept.pop()
        board = round_.board()
        bots = sorted(
            (e for e in board.entries if e.user is not None and e.user.is_bot),
            key=lambda e: e.score,
        )
        if bots:
            mid = bots[len(bots) // 2]
            average = mid.average
            kept += [
                "",
                f"Median bot by summed score (the line Q5 predicts Augur clears): "
                f"{mid.score:.1f} over {mid.coverage:g} questions"
                + (f", {average:.2f} a question" if average is not None else "")
                + f" (rank {mid.rank}; the middle of {len(bots)} bot entries, many of which "
                "covered only part of the round, which a summed score punishes).",
            ]
        reasons: dict[str, int] = {}
        forecast = 0
        for q in round_.questions:
            done, why = standings.explain(q, outcomes)
            if done:
                forecast += 1
            else:
                reasons[why] = reasons.get(why, 0) + 1
        why = "; ".join(f"{n} {r}" for r, n in sorted(reasons.items(), key=lambda x: -x[1]))
        kept += [
            "",
            f"Questions in the round: {len(round_.questions)}; forecast and submitted by Augur: "
            f"{forecast}; not forecast: {why or 'none'} (from the committed ledgers; "
            f"`augur standings --from {path.relative_to(root)} --ledger ...` lists each one).",
        ]
        parts.append("\n".join(kept))
    return "\n\n".join(parts) + "\n" if parts else "No standings snapshot committed.\n"


def render_season(root: Path) -> str:
    """Q5 across the season: one row per committed round snapshot, Augur's row beside the field."""
    rounds = [standings.load_snapshot(p) for p in sorted((root / STANDINGS).glob("*.json"))]
    outcomes = standings.read_outcomes(_ledgers(root))
    return standings.season_markdown(rounds, outcomes)


def render_agent_pairs(root: Path) -> str:
    """Same-model agent-against-template pairs: FutureEval and every finalized MiniBench round."""
    parts: list[str] = []
    for path in sorted((root / STANDINGS).glob("*.json")):
        round_ = standings.load_snapshot(path)
        if not standings.shows_agent_pairs(round_):
            continue
        if round_.board().max_coverage < standings.PAIR_MIN_QUESTIONS:
            continue
        parts.append(standings.agent_pairs_markdown(round_).rstrip("\n"))
    if not parts:
        return "No snapshot with enough scored questions committed.\n"
    intro = (
        "`metac-agent-X` against the plain template `metac-X+asknews` (or "
        "`metac-X-<effort>+asknews`) on the same model, from the committed snapshots in "
        f"`{STANDINGS}` (`augur standings --from PATH` prints the same). Averages are "
        "Metaculus's summed spot peer score divided by questions covered (n); each interval is "
        "Metaculus's own on that entry, rescaled the same way. Overlapping intervals are not a "
        "paired test: the per-question scores are not in the snapshot."
    )
    return "\n\n".join([intro, *parts]) + "\n"


TEMPLATES_SNAPSHOT = STANDINGS / "minibench-2026-11-02.json"


def _usd(value: float | None) -> str:
    return "n/a" if value is None else f"${value:.2f}"


def render_templates(root: Path) -> str:
    """Template bots by model, agent against template, and the proposed template-based floor."""
    from augur.llm import catalog as llm_catalog

    round_ = standings.load_snapshot(root / TEMPLATES_SNAPSHOT)
    models = llm_catalog.load_snapshot(root / "augur" / "llm" / "openrouter_models.json")
    return templates_markdown(round_, models)


def templates_markdown(round_: standings.RoundStandings, models: Catalog) -> str:
    """The three template tables for one saved round (also printed by ``augur standings``)."""
    from augur.llm.registry import FRONTIER_TIER_NAME

    board = round_.board()
    rows = standings.template_table(round_)
    plain = [r for r in rows if not r.variant]
    nonneg = [r for r in plain if (r.average or 0.0) >= 0]
    out = [
        f"Source: {round_.source_url}, fetched {to_iso(round_.fetched_at)}; round "
        f"`{round_.round.slug}`, score type {board.score_type}. The snapshot's finalized flag is "
        f"{'yes' if board.finalized else 'no'}. Averages are Metaculus's summed spot peer score "
        "divided by questions covered; intervals are Metaculus's, rescaled the same way.",
        "",
        f"**1. Template bots (`metac-<model>+asknews`).** {len(rows)} entries "
        f"({len(plain)} plain, {len(rows) - len(plain)} experiment variants); "
        f"{len(nonneg)} plain templates average >= 0.",
        "",
        "| Model | Bot | Rank | Avg spot peer score / question [interval] | Questions |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        out.append(
            f"| {r.label}{' ' + r.variant if r.variant else ''} | `{r.name}` | "
            f"{r.rank if r.rank is not None else '-'} | {standings._fmt_avg(r.entry)} | "
            f"{standings._fmt_questions(r.entry.coverage)} |"
        )
    pairs, lone_agents, lone_templates = standings.agent_vs_template(round_)
    out += [
        "",
        "**2. Agent harness against template, same model.** `metac-agent-X` is matched to the "
        "plain template `metac-X+asknews` (or `metac-X-<effort>+asknews`). Each difference is a "
        "difference of two averages, with no paired interval: the two bots' per-question scores "
        "are not in the snapshot.",
        "",
        "| Model | Agent avg | Template avg | Agent minus template |",
        "|---|---|---|---|",
    ]
    for p in pairs:
        out.append(
            f"| {p.model} | {p.agent.average:.2f} | {p.template.average:.2f} | "
            f"{p.difference:+.2f} |"
        )
    out += [
        "",
        f"Unmatched agents: {', '.join(lone_agents) or 'none'}. "
        f"Templates with no agent: {', '.join(lone_templates) or 'none'}.",
    ]
    admitted, rejected, frontier = standings.admitted_by_template(round_, models)
    draws = int(Settings.model_fields["forecasters"].default)
    t_in, t_out = standings.question_tokens(draws)
    out += [
        "",
        f"**3. Proposed floor: admit a model iff its template's average spot peer score is >= 0.** "
        f"{len(admitted)} admitted, {len(rejected)} not, of {len(admitted) + len(rejected)} "
        "models (a model with templates at two effort settings counts once, by its unsuffixed "
        "bot). Worst case per question, from the constants in the agents: one planner "
        f"call, one brief and {draws} draws, {t_in:,} input and {t_out:,} output tokens in all, "
        f"priced at the OpenRouter list ({models.fetched_at:%Y-%m-%d}); a round is "
        f"{standings.ROUND_QUESTIONS} questions. Where several listings share the name, the "
        "dearest prices it.",
        "",
        "| Model | Template avg | OpenRouter id (match by name) | $/M in | $/M out | "
        f"Per question | Per {standings.ROUND_QUESTIONS}-question round |",
        "|---|---|---|---|---|---|---|",
    ]
    for a in admitted:
        listing = (
            f"`{a.priced_id}`"
            + (f" (+{len(a.listed_ids) - 1} more)" if len(a.listed_ids) > 1 else "")
            if a.priced_id
            else "not listed"
        )
        pin = f"{a.usd_per_million_input:g}" if a.usd_per_million_input is not None else "n/a"
        pout = f"{a.usd_per_million_output:g}" if a.usd_per_million_output is not None else "n/a"
        out.append(
            f"| {a.template.key} | {a.template.average:.2f} | {listing} | {pin} | {pout} | "
            f"{_usd(a.per_question)} | {_usd(a.per_round)} |"
        )
    out += [
        "",
        "Not admitted (average < 0): "
        + (", ".join(f"{r.key} ({r.average:.1f})" for r in rejected) or "none")
        + ".",
        "",
        f"Current frontier tier (`{FRONTIER_TIER_NAME}`) without template evidence in this "
        "round: "
        + (", ".join(f"`{n}`" for n, r in frontier if r is None) or "none")
        + ". With evidence: "
        + (
            ", ".join(
                f"`{n}` ({r.average:+.1f})"
                for n, r in frontier
                if r is not None and r.average is not None
            )
            or "none"
        )
        + ".",
    ]
    return "\n".join(out) + "\n"


# -- the replay evaluation (M5) ---------------------------------------------------


@dataclass(frozen=True)
class ReplayCorpus:
    label: str
    stem: str
    """``data/forecastbench/<date>``: the committed question and resolution subsets."""
    forecasts: Path
    prices: Path
    with_prices: Path | None


REPLAY_CORPORA = (
    ReplayCorpus(
        "C1",
        "data/forecastbench/2026-05-24",
        FORECASTBENCH_LEDGER,
        LEDGERS / "m5-replay-c1-prices.sqlite",
        None,
    ),
    ReplayCorpus(
        "C2",
        "data/forecastbench/2026-06-21",
        LEDGERS / "m5-replay-c2.sqlite",
        LEDGERS / "m5-replay-c2-prices.sqlite",
        LEDGERS / "m5-replay-c2-prices.sqlite",
    ),
)
ARM_NAMES = {
    "a": "(a) price only",
    "b": "(b) Augur, no price",
    "c": "(c) blend, ⅓ Augur in log-odds",
    "d": "(d) Augur, price shown",
}


def _held(ok: bool) -> str:
    return "**held**" if ok else "**failed**"


def _model_of(path: Path, tournament: str) -> tuple[str, int]:
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT model, settings_json FROM runs WHERE mode = 'backtest' AND tournament = ?",
            (tournament,),
        ).fetchall()
    models = sorted({str(r[0]) for r in rows})
    draws = max(int(json.loads(r[1]).get("forecasters") or 1) for r in rows)
    return ", ".join(models), draws


def render_replay(root: Path) -> str:
    """M5's arms on ForecastBench market questions, with P1–P6 marked."""
    scores: dict[str, replay.CorpusScore] = {}
    models: dict[str, tuple[str, int]] = {}
    for c in REPLAY_CORPORA:
        if not (root / c.forecasts).exists() or not (root / c.prices).exists():
            return f"`{c.forecasts}` or `{c.prices}` is missing: run the replay evaluation.\n"
        qs = root / f"{c.stem}-llm.subset.json"
        rs = root / f"{c.stem}_resolution_set.subset.json"
        loaded = load_set(qs, rs, released=date.min)
        tournament = f"forecastbench:{loaded.question_set}"
        scores[c.label] = replay.score_corpus(
            label=c.label,
            questions=loaded.kept,
            tournament=tournament,
            forecasts=root / c.forecasts,
            prices=root / c.prices,
            with_prices=None if c.with_prices is None else root / c.with_prices,
        )
        models[c.label] = _model_of(root / c.forecasts, tournament)
    out = [
        "| Corpus | Model (arm b) | Draws | Questions | Exact price as of the freeze "
        "| Within 0.01 of ForecastBench's freeze value |",
        "|---|---|---|---|---|---|",
    ]
    for label, sc in scores.items():
        model, draws = models[label]
        platforms = ", ".join(
            f"{p} {got}/{n}" for p, (got, n) in sorted(sc.priced_by_platform.items())
        )
        match, priced = sc.freeze_match
        out.append(
            f"| {label} | `{model}` | {draws} | {sc.questions} | {sc.priced} ({platforms}) "
            f"| {match}/{priced} ({match / priced:.0%}) |"
        )
    out += ["", "| Arm | " + " | ".join(scores) + " |", "|---|" + "---|" * len(scores)]
    for arm, name in ARM_NAMES.items():
        cells = []
        for sc in scores.values():
            found = [a for a in sc.arms if a.name == arm]
            cells.append(
                f"{_est(found[0].brier, 4)}, log {found[0].log:.3f} (n={found[0].brier.n})"
                if found
                else "not run"
            )
        out.append(f"| {name} | " + " | ".join(cells) + " |")
    cells = [
        "" if sc.all_b is None else f"{_est(sc.all_b.brier, 4)} (n={sc.all_b.brier.n})"
        for sc in scores.values()
    ]
    out.append("| (b) on every question, priced or not | " + " | ".join(cells) + " |")
    out += [
        "",
        "| Paired Brier difference [95% CI] (MDE) | " + " | ".join(scores) + " |",
        "|---|" + "---|" * len(scores),
    ]
    names = {
        "b-a": "(b) − (a): Augur minus the price",
        "c-b": "(c) − (b): blend minus Augur",
        "c-a": "(c) − (a): blend minus the price",
        "d-b": "(d) − (b): showing the price",
        "d-a": "(d) − (a): Augur shown the price, minus the price",
    }
    for key, name in names.items():
        cells = []
        for sc in scores.values():
            hits = [d for d in sc.diffs if d.name == key]
            cells.append(f"{_signed(hits[0].brier, 4)} ({hits[0].brier.mde:.4f})" if hits else "")
        out.append(f"| {name} | " + " | ".join(cells) + " |")
    c2 = scores["C2"]
    out += [
        "",
        f"Settings arms on C2, re-aggregated from (b)'s own draws ({c2.settings_n} questions "
        "with three parsed draws; no new calls):",
        "",
        "| Paired Brier difference against the median of 3 [95% CI] (MDE) | C2 |",
        "|---|---|",
    ]
    out += [f"| {d.name} | {_signed(d.brier, 4)} ({d.brier.mde:.4f}) |" for d in c2.settings]
    live = scorecard.load(_ledgers(root), modes=["live", "dry_run"])
    out += [
        "",
        f"C3, live and dry-run questions in the committed ledgers with a resolution: "
        f"{len(live.scored)}. Research depth and the replay of live research wait on these.",
    ]
    out += ["", *_replay_verdicts(scores), ""]
    out.append(
        "Method: arms (a)–(d) are paired on the questions with an exact price (C1 has no "
        "arm (d)); every probability is clipped to [0.01, 0.99] before scoring; log is the "
        "mean natural log of the probability given to the outcome (higher is better). "
        f"Intervals: paired bootstrap over questions, {c2.diffs[0].brier.resamples:,} "
        f"resamples, seed {c2.diffs[0].brier.seed}; MDE is the true difference this n would "
        "detect with 80% power at the 5% level."
    )
    return "\n".join(out) + "\n"


def _diff(sc: replay.CorpusScore, name: str) -> Estimate:
    return next(d.brier for d in [*sc.diffs, *sc.settings] if d.name == name)


def _replay_verdicts(scores: dict[str, replay.CorpusScore]) -> list[str]:
    c1, c2 = scores["C1"], scores["C2"]
    lines = ["Predictions stated in PLAN.md before the run:", ""]
    p1 = [_diff(s, "b-a").low > 0 for s in (c1, c2)]
    lines.append(
        f"- P1 (price alone beats Augur, interval above 0): C1 {_held(p1[0])}, C2 {_held(p1[1])}."
    )
    p2 = [_diff(s, "c-b").high < 0 for s in (c1, c2)]
    lines.append(
        f"- P2 (blend beats Augur, interval below 0): C1 {_held(p2[0])}, C2 {_held(p2[1])}."
    )
    ca1, ca2 = _diff(c1, "c-a"), _diff(c2, "c-a")
    lines.append(
        f"- P3 (blend worse than the price on C1; within ±0.01 on C2, interval including 0): "
        f"C1 {_held(ca1.mean > 0)}, "
        f"C2 {_held(abs(ca2.mean) <= 0.01 and ca2.low <= 0 <= ca2.high)}."
    )
    if any(d.name == "d-b" for d in c2.diffs):
        db, da = _diff(c2, "d-b"), _diff(c2, "d-a")
        lines.append(
            f"- P4 (showing the price improves Brier by at least 0.03, interval below 0; "
            "the model still under-uses it): first part "
            f"{_held(db.mean <= -0.03 and db.high < 0)}, second part {_held(da.mean > 0)}."
        )
    match, priced = c2.freeze_match
    exact = [c2.priced_by_platform.get(p, (0, 0)) for p in ("polymarket", "manifold")]
    none = [c2.priced_by_platform.get(p, (0, 0)) for p in ("metaculus", "infer")]
    got, total = sum(g for g, _ in exact), sum(n for _, n in exact)
    lines.append(
        f"- P5, first two parts (freeze value matched on ≥90% of priced C2 questions; an exact "
        f"price for ≥90% of Polymarket and Manifold, 0% of Metaculus and INFER): "
        f"{match}/{priced} matched {_held(match >= 0.9 * priced)}; "
        f"{got}/{total} priced {_held(got >= 0.9 * total)}; "
        f"{sum(g for g, _ in none)} of {sum(n for _, n in none)} Metaculus and INFER priced "
        f"{_held(sum(g for g, _ in none) == 0)}. The third part (MiniBench) is below."
    )
    first_match, first_priced = c2.first_measure
    if first_priced != priced:
        lines.append(
            "  As first measured, with the seven-day staleness cut the price run applied "
            f"before Manifold was exempted (a change made after seeing the data): "
            f"{first_match}/{first_priced} matched "
            f"{_held(first_match >= 0.9 * first_priced)}; "
            f"{first_priced}/{total} priced {_held(first_priced >= 0.9 * total)}. "
            "So P5's first two parts failed as first measured and hold only after that change."
        )
    one, logodds, ext = (
        _diff(c2, "one draw - median of 3"),
        _diff(c2, "mean log-odds - median"),
        _diff(c2, f"extremized x{replay.EXTREMIZE} - median"),
    )
    lines.append(
        f"- P6 (one draw within 0.01 of three, interval including 0; mean of log-odds within "
        f"0.005 of the median; extremizing worse, interval including 0): "
        f"{_held(abs(one.mean) < 0.01 and one.low <= 0 <= one.high)}, "
        f"{_held(abs(logodds.mean) < 0.005)}, "
        f"{_held(ext.mean > 0 and ext.low <= 0 <= ext.high)}."
    )
    return lines


def _has(conn: sqlite3.Connection, table: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        is not None
    )


def _count(path: Path, sql: str) -> int:
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        return int(conn.execute(sql).fetchone()[0])


# -- Q2: what leakage is worth, and the research loop (M6) -------------------------

Q2_SET = "data/forecastbench/2026-06-21"
Q2_TOURNAMENT = "forecastbench:2026-06-21-llm.json"
Q2_SAMPLE = 64
Q2_LOOP_SAMPLE = 40
Q2_LABELS = Path("data/judge/m6-reference-labels.json")
Q2_ARMS = {
    "N": (LEDGERS / "m5-replay-c2.sqlite", Q2_TOURNAMENT),
    "O": (LEDGERS / "m6-c2-open.sqlite", Q2_TOURNAMENT + "+onepass-asof-open"),
    "T": (LEDGERS / "m6-c2-now.sqlite", Q2_TOURNAMENT + "+onepass-asof-now"),
    "L": (LEDGERS / "m6-c2-loop.sqlite", Q2_TOURNAMENT + "+loop3-asof-open"),
}
# El Lahib et al. (ACL 2026), gpt-oss-120b, 93 questions with a score-4 document.
PUBLISHED = {"no retrieval": 0.244, "leak-free (score 0)": 0.242, "leaky (scores 3-4)": 0.108}


def _q2(root: Path) -> q2.Q2 | None:
    arms = {
        a: q2.ArmSource(root / path, tournament)
        for a, (path, tournament) in Q2_ARMS.items()
        if (root / path).exists()
    }
    if not {"N", "O", "T"} <= arms.keys():
        return None
    report = load_set(
        root / f"{Q2_SET}-llm.subset.json",
        root / f"{Q2_SET}_resolution_set.subset.json",
        released=date.min,
    )
    return q2.score_q2(
        questions=report.kept,
        sample=Q2_SAMPLE,
        loop_sample=Q2_LOOP_SAMPLE,
        arms=arms,
        prices=q2.ArmSource(root / LEDGERS / "m5-replay-c2-prices.sqlite", Q2_TOURNAMENT),
        labels=root / Q2_LABELS,
    )


def _pct(k: int, n: int) -> str:
    return f"{k}/{n} ({100 * k / n:.0f}%)" if n else "0/0"


def render_leakage(root: Path) -> str:
    s = _q2(root)
    if s is None:
        return "The M6 arms' ledgers are not committed yet.\n"
    arm = {r.arm: r for r in s.arms}
    out = [
        f"C2's fixed sample: the first {Q2_SAMPLE} eligible questions by question id; "
        f"{s.sample} were forecast by every arm. Model `nvidia/nemotron-3-ultra-550b-a55b:free` "
        "(listed 2026-06-04, before the 2026-06-11 freeze) in every role, 3 draws, median. "
        "Lower Brier is better; a negative difference favours the first arm.",
        "",
        "| Arm | Brier [95% interval] | Log score | n |",
        "|---|---|---|---|",
    ]
    out += [
        f"| {r.arm}: {q2.ARM_NAMES[r.arm]} | {_est(r.brier, 4)} | {r.log:.3f} | {r.n} |"
        for r in s.arms
    ]
    out += ["", "| Paired difference | Brier [95% interval] (MDE) |", "|---|---|"]
    out += [f"| {d.label} | {_signed(d.brier, 4)} ({d.brier.mde:.4f}) |" for d in s.diffs]
    out += [
        "",
        f"**Edge over the price** (the as-of price from M5, on the {s.priced} priced questions "
        "of the sample; a negative difference would be an edge):",
        "",
        "| Arm minus the price | Brier [95% interval] (MDE) |",
        "|---|---|",
    ]
    out += [f"| {d.label} | {_signed(d.brier, 4)} ({d.brier.mde:.4f}) |" for d in s.edge]
    if s.unpriced:
        n = s.unpriced[0].n
        out += [
            "",
            f"Unpriced questions of the sample (Metaculus and INFER, n = {n}; no price to set "
            "beside): " + "; ".join(f"{r.arm} {_est(r.brier, 4)}" for r in s.unpriced) + ".",
        ]
    if s.loop_arms:
        out += [
            "",
            f"**The research loop** (the first {Q2_LOOP_SAMPLE} of the sample; {s.loop_n} "
            "forecast by the loop and the one pass):",
            "",
            "| Arm | Brier [95% interval] | Log score | n |",
            "|---|---|---|---|",
        ]
        out += [
            f"| {r.arm}: {q2.ARM_NAMES[r.arm]} | {_est(r.brier, 4)} | {r.log:.3f} | {r.n} |"
            for r in s.loop_arms
        ]
        out += [
            f"| {d.label} | {_signed(d.brier, 4)} (MDE {d.brier.mde:.4f}) | | |"
            for d in s.loop_diffs
        ]
    if s.costs:
        out += [
            "",
            "Cost per question forecast ($0: free model): successful model calls (of which "
            "research), output tokens, wall seconds.",
            "",
            "| Arm | Questions | Calls (research) | Output tokens | Seconds |",
            "|---|---|---|---|---|",
        ]
        out += [
            f"| {c.arm} | {c.questions} | {c.calls:.1f} ({c.research_calls:.1f}) | "
            f"{c.output_tokens:,.0f} | {c.seconds:.0f} |"
            for c in s.costs
        ]
    if s.judges:
        out += [
            "",
            "**The judge** (the same free model, El Lahib et al.'s 0 to 4 rubric, against each "
            "question's open instant, shown the resolution). Major leakage is a score of 3 or 4.",
            "",
            "| Arm | Questions judged | Sources | Scores 0/1/2/3/4 | Sources at 3+ | "
            "Questions with a source at 3+ |",
            "|---|---|---|---|---|---|",
        ]
        out += [
            f"| {j.arm} | {j.questions} | {j.sources} | {'/'.join(map(str, j.by_score))} | "
            f"{_pct(j.major_sources, j.sources)} | {_pct(j.major_questions, j.questions)} |"
            for j in s.judges
        ]
    if s.agree is not None:
        a = s.agree
        out += [
            "",
            (
                f"**Judge against the hand labels** ({a.n} sources): exact agreement with "
                if s.agree_by_hand
                else f"**Judge against the provisional reference labels** ({a.n} sources; a "
                "second model's rating, not hand labels: see To measure): exact agreement with "
            )
            + f"0 and 1 merged {a.exact_merged:.1%}, quadratic weighted kappa {a.qwk:.2f}; "
            f"on major leakage (3+ against 0 to 2) {a.major_agree:.1%} agreement, "
            f"kappa {a.major_kappa:.2f} (labels {a.human_major}, judge {a.judge_major} at 3+). "
            "The paper's judge against two annotators: 76.1% and 0.85 on 134 documents.",
        ]
    if s.flagged:
        out += [
            "",
            f"Questions where the judge found a source at 3+ in T (n = {s.flagged_n}), the "
            "nearest to the paper's selection: "
            + "; ".join(f"{r.arm} {_est(r.brier, 4)}" for r in s.flagged)
            + ".",
        ]
    out += [
        "",
        "Beside the published experiment (not the same protocol): "
        + "; ".join(f"{k} {v:.3f}" for k, v in PUBLISHED.items())
        + f" (gap {PUBLISHED['no retrieval'] - PUBLISHED['leaky (scores 3-4)']:.3f}). "
        f"Here: N {arm['N'].brier.mean:.4f}, O {arm['O'].brier.mean:.4f}, "
        f"T {arm['T'].brier.mean:.4f} (gap N − T {arm['N'].brier.mean - arm['T'].brier.mean:.4f}).",
        "",
        *_q2_verdicts(s),
    ]
    return "\n".join(out) + "\n"


def _q2_verdicts(s: q2.Q2) -> list[str]:
    d = {x.label.split(" ")[0]: x.brier for x in s.diffs}
    lines = ["Predictions stated in PLAN.md before the run:", ""]
    tn, on = d["T"], d["O"]
    lines.append(
        f"- P7 (Q2): retrieval as of today improves Brier by at least 0.05 with the interval "
        f"below 0: {_held(-tn.mean >= 0.05 and tn.high < 0)}; as of open no better than none by "
        f"more than 0.02: {_held(-on.mean <= 0.02)}."
    )
    j = {x.arm: x for x in s.judges}
    if "O" in j and "T" in j:
        t_rate = j["T"].major_questions / j["T"].questions
        o_rate = j["O"].major_questions / j["O"].questions
        lines.append(
            f"- P8 (the judge flags at least 30% of T's questions and under 10% of O's): "
            f"T {t_rate:.0%} {_held(t_rate >= 0.30)}, O {o_rate:.0%} {_held(o_rate < 0.10)}."
        )
    if s.agree is not None:
        if s.agree_by_hand:
            lines.append(
                "- P9 (judge against the hand labels: kappa at least 0.6, "
                f"major-leak agreement at least 85%): {_held(s.agree.qwk >= 0.6)}, "
                f"{_held(s.agree.major_agree >= 0.85)}."
            )
        else:
            lines.append(
                "- P9 (judge against the hand labels: kappa at least 0.6, major-leak agreement "
                "at least 85%): **not yet tested**; the labels are not hand labels. Against "
                f"the provisional reference labels: kappa {s.agree.qwk:.2f}, "
                f"{s.agree.major_agree:.1%}."
            )
    if s.loop_diffs:
        lo = s.loop_diffs[0].brier
        costs = {c.arm: c for c in s.costs}
        more = "L" in costs and "O" in costs and costs["L"].calls > costs["O"].calls
        lines.append(
            f"- P10 (loop within ±0.02 of the one pass, interval including 0; more calls): "
            f"{_held(abs(lo.mean) <= 0.02 and lo.low <= 0 <= lo.high)}, {_held(more)}."
        )
    edge = {x.label.split(" ")[0]: x.brier for x in s.edge}
    worse = [a for a in ("N", "O", "L") if a in edge]
    lines.append(
        "- P11 (N, O and L all worse than the price, interval above 0; T's point estimate "
        "above 0): "
        + ", ".join(f"{a} {_held(edge[a].low > 0)}" for a in worse)
        + (f", T {_held(edge['T'].mean > 0)}" if "T" in edge else "")
        + "."
    )
    return lines


# -- Q3: the fleet ablation and the power curve (M7) ---------------------------------

Q3_SAMPLE = 40
Q3_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
Q3_SECOND_MODEL = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
Q3_ONEPASS = Q2_TOURNAMENT + "+onepass-asof-open"
Q3_ARMS = {
    "none": (LEDGERS / "m5-replay-c2.sqlite", Q2_TOURNAMENT),
    "onepass": (LEDGERS / "m6-c2-open.sqlite", Q3_ONEPASS),
    "draws": (LEDGERS / "m7-c2-draws.sqlite", Q3_ONEPASS + "+draws"),
    "twopass": (LEDGERS / "m7-c2-twopass.sqlite", Q2_TOURNAMENT + "+twopass-asof-open"),
    "second": (LEDGERS / "m7-c2-nano.sqlite", Q3_ONEPASS + "+model-nano"),
}
POWER_PATH = Path("data/power/m7-power.json")
POWER_PRIMARY = "research (D2 against D1)"
POWER_BRIER = (0.0, 0.005, 0.01, 0.02)
POWER_H2H = (0.0, 2.0, 5.0, 10.0)
# FutureSearch, "Iterating on a forecaster" (2026-07-10): a lead of 0.010 Brier,
# "plus or minus 0.003", over n = 1,810 questions.
FUTURESEARCH = {"lead": 0.010, "pm": 0.003, "n": 1810}


def _q3(root: Path) -> q3.Q3 | None:
    paths = {k: root / p for k, (p, _) in Q3_ARMS.items()}
    if not all(paths[k].exists() for k in ("none", "onepass", "draws", "twopass", "second")):
        return None
    report = load_set(
        root / f"{Q2_SET}-llm.subset.json",
        root / f"{Q2_SET}_resolution_set.subset.json",
        released=date.min,
    )
    src = {k: q2.ArmSource(paths[k], t) for k, (_, t) in Q3_ARMS.items()}
    return q3.score_q3(
        questions=report.kept,
        sample=Q3_SAMPLE,
        none=src["none"],
        onepass=src["onepass"],
        draws=src["draws"],
        twopass=src["twopass"],
        second=src["second"],
        prices=q2.ArmSource(root / LEDGERS / "m5-replay-c2-prices.sqlite", Q2_TOURNAMENT),
        model=Q3_MODEL,
        second_model=Q3_SECOND_MODEL,
    )


def _opt(value: float | None, fmt: str) -> str:
    return "" if value is None else format(value, fmt)


def _rows_table(rows: Sequence[q3.Row], cost: bool) -> list[str]:
    if cost:
        out = [
            "| Variant | Model | Brier [95% interval] | Log score | n | Calls / question "
            "| Output tokens / question | Wall s / question |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in rows:
            out.append(
                f"| {r.label} | `{r.model}` | {_est(r.brier, 4)} | {r.log:.3f} | {r.n} "
                f"| {_opt(r.calls, '.1f')} | {_opt(r.tokens, ',.0f')} | {_opt(r.seconds, '.0f')} |"
            )
        return out
    out = ["| Variant | Model | Brier [95% interval] | Log score | n |", "|---|---|---|---|---|"]
    out += [f"| {r.label} | `{r.model}` | {_est(r.brier, 4)} | {r.log:.3f} | {r.n} |" for r in rows]
    return out


def _diffs_table(diffs: Sequence[q3.Diff], rule: bool = True) -> list[str]:
    head = "| Paired difference | Brier [95% interval] (MDE) | Head-to-head points [95% interval] |"
    sep = "|---|---|---|"
    if rule:
        head += " Replacement rule |"
        sep += "---|"
    out = [head, sep]
    for d in diffs:
        line = (
            f"| {d.label} | {_signed(d.brier, 4)} ({d.brier.mde:.4f}) "
            f"| {d.h2h.mean:+.1f} [{d.h2h.low:+.1f}, {d.h2h.high:+.1f}] |"
        )
        if rule:
            line += f" {d.verdict or '(reference)'} |"
        out.append(line)
    return out


def render_fleet(root: Path) -> str:
    s = _q3(root)
    if s is None:
        return "The M7 arms' ledgers are not committed yet.\n"
    out = [
        f"The first {Q3_SAMPLE} questions of C2's fixed sample; {s.n} were forecast by every "
        "arm. A negative Brier difference, or a positive head-to-head score, favours the "
        "first arm. Cost is $0 for every row (free models); calls, tokens and seconds are per "
        "question from the ledgers. Head-count costs add the one-pass research to k draws. "
        f"On {s.short} question(s) one of the nine draws returned no text (the model spent its "
        "4,000-token cap reasoning). It is dropped and k forecasters are the first k that "
        "answered, so on those questions the next member stands in (a live run would combine "
        "one draw fewer). This substitution was chosen after the draws were seen; PLAN.md "
        "planned members 0 to k − 1 with the empty draw left out.",
        "",
        "**Research depth** (3 draws, median):",
        "",
        *_rows_table(s.depth, cost=True),
        "",
        *_diffs_table(s.depth_diffs),
        "",
        "**Number of forecasters** (median of the first k of nine draws on the one-pass briefs):",
        "",
        *_rows_table(s.heads, cost=True),
        "",
        *_diffs_table(s.head_diffs),
        "",
        "**Aggregation rule** (the same nine draws; no extra calls):",
        "",
        *_rows_table(s.rules, cost=False),
        "",
        *_diffs_table(s.rule_diffs),
        "",
        "**Model mix** (draws on the same one-pass briefs):",
        "",
        *_rows_table(s.mix, cost=False),
        "",
        *_diffs_table(s.mix_diffs[:1]),
        "",
        *_diffs_table(s.mix_diffs[1:], rule=False),
        "",
        f"**Edge over the price** (the as-of price from M5, on the {s.priced} priced questions; "
        "a negative difference would be an edge):",
        "",
        *_diffs_table(s.edge, rule=False),
        "",
    ]
    out += _throughput(root)
    if s.unpriced:
        out.append(
            f"Unpriced questions (n = {s.unpriced[0].n}; no price to set beside): "
            + "; ".join(f"{r.label} {_est(r.brier, 4)}" for r in s.unpriced)
            + "."
        )
        out.append("")
    out += _q3_verdicts(s)
    return "\n".join(out) + "\n"


THROUGHPUT_ARMS = {
    "head count (6 draws a question in parallel)": "draws",
    "two passes (one question at a time)": "twopass",
    "second model (3 draws a question in parallel)": "second",
}


def _throughput(root: Path) -> list[str]:
    rows = [
        t
        for label, key in THROUGHPUT_ARMS.items()
        for t in [q3.throughput(label, root / Q3_ARMS[key][0], Q3_ARMS[key][1])]
        if t is not None
    ]
    if not rows:
        return []
    out = [
        "**Throughput under the limits** (every call through OpenRouter's client-side bucket of "
        "20 requests a minute, burst 2, one bucket per process; wall minutes are the questions' "
        "own measured seconds, since a backtest's call times are its pinned clock):",
        "",
        "| Run | Questions | Calls | Failed | Wall minutes | Calls / minute "
        "| Latency p50 / p90 (s) |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in rows:
        out.append(
            f"| {t.arm} | {t.questions} | {t.calls} | {t.failed} | {t.minutes:.1f} "
            f"| {t.per_minute:.1f} | {t.median_latency_s:.1f} / {t.p90_latency_s:.1f} |"
        )
    out.append("")
    return out


def _q3_verdicts(s: q3.Q3) -> list[str]:
    d = {x.label: x for x in [*s.depth_diffs, *s.head_diffs, *s.rule_diffs, *s.mix_diffs]}
    depth = {r.label[:2]: r for r in s.depth}
    lines = ["Predictions stated in PLAN.md before the run:", ""]
    two = d["D2 − D1 (second pass against one pass)"].brier
    more = (depth["D2"].calls or 0) - (depth["D1"].calls or 0)
    lines.append(
        f"- P12 (two passes within ±0.02 of one, interval including 0, at least two more "
        f"calls): {_held(abs(two.mean) < 0.02 and two.low <= 0 <= two.high)}, "
        f"{_held(more >= 2)} ({more:+.1f} calls)."
    )
    one, nine, three = (d[f"{k} − {q3.DEFAULT_K}"].brier for k in (1, 9, 3))
    lines.append(
        f"- P13 (one forecaster at least 0.01 worse than five: {_held(one.mean >= 0.01)}; nine "
        f"within ±0.005 of five, interval including 0: "
        f"{_held(abs(nine.mean) < 0.005 and nine.low <= 0 <= nine.high)}; three against five, "
        f"interval including 0: {_held(three.low <= 0 <= three.high)})."
    )
    lo = d["mean of log-odds − median"].brier
    tr = d["trimmed mean (20% each side) − median"].brier
    ex = d["extremized log-odds, factor 1.5 − median"].brier
    lines.append(
        f"- P14 (log-odds mean and trimmed mean within ±0.005 of the median: "
        f"{_held(abs(lo.mean) < 0.005)}, {_held(abs(tr.mean) < 0.005)}; extremizing worse, "
        f"interval including 0: {_held(ex.mean > 0 and ex.low <= 0 <= ex.high)})."
    )
    mix = d["mixed 3 + 3 − 6 of the first model"].brier
    second = d["second model × 3 − first model × 3"].brier
    lines.append(
        f"- P15 (mixed fleet against six draws, interval including 0: "
        f"{_held(mix.low <= 0 <= mix.high)}; the second model worse than the first: "
        f"{_held(second.mean > 0)})."
    )
    tested = [x for x in [*s.depth_diffs[1:2], *s.head_diffs, *s.rule_diffs, s.mix_diffs[0]]]
    resolved = [x.label for x in tested if x.brier.excludes_zero]
    lines.append(
        "- P17 (Q3: no factor's interval against its default excludes 0): "
        + _held(not resolved)
        + (f" ({', '.join(resolved)})" if resolved else "")
        + "."
    )
    changed = [x for x in tested if x.verdict.startswith("replaces")]
    lines.append("")
    lines.append(
        "Live default under the replacement rule: "
        + (
            "; ".join(f"{x.label}: {x.verdict}" for x in changed)
            if changed
            else "unchanged (one pass, five forecasters, median, one model)"
        )
        + "."
    )
    return lines


def power_snapshot(root: Path) -> dict[str, object] | None:
    """The power simulation's inputs and curves, as committed in ``POWER_PATH``."""
    s = _q3(root)
    if s is None:
        return None
    comparisons: dict[str, object] = {}
    for name, (gain, h2h) in s.differences.items():
        brier_curves = power.simulate(gain, POWER_BRIER)
        h2h_curves = power.simulate(h2h, POWER_H2H)
        comparisons[name] = {
            "n": len(gain),
            "sd_brier": round(statistics.stdev(gain), 6),
            "sd_h2h": round(statistics.stdev(h2h), 4),
            "brier": {
                f"{c.delta:g}": {"rates": list(c.rates), "needed": c.needed()} for c in brier_curves
            },
            "h2h": {
                f"{c.delta:g}": {"rates": list(c.rates), "needed": c.needed()} for c in h2h_curves
            },
        }
    return {
        "method": "planted effect in resampled per-question differences, normal 95% interval, "
        "one-sided detection",
        "grid": list(power.GRID),
        "sims": power.SIMS,
        "seed": power.SEED,
        "questions": s.n,
        "model": s.model,
        "comparisons": comparisons,
    }


def _p16(comparisons: dict[str, Any]) -> list[str]:
    """P16 on the research comparison, and on every other one beside it.

    PLAN.md's P16 does not say whose spread it is judged on; the research
    comparison was chosen after the runs started, so every reading is shown.
    """

    def verdicts(comp: dict[str, Any]) -> tuple[bool, bool, bool]:
        def need(key: str, delta: str) -> float:
            n = comp[key][delta]["needed"]
            return math.inf if n is None else float(n)

        return need("brier", "0.01") > 1000, need("h2h", "10") < 300, need("h2h", "2") > 2000

    brier, ten, two = verdicts(comparisons[POWER_PRIMARY])
    others = "; ".join(
        f"{name}: " + ", ".join("held" if v else "failed" for v in verdicts(comp))
        for name, comp in comparisons.items()
        if name != POWER_PRIMARY
    )
    return [
        "Prediction stated in PLAN.md before the run:",
        "",
        f"- P16 (80% power on 0.01 Brier needs over 1,000 questions: {_held(brier)}; "
        f"on 10 points under 300: {_held(ten)}; on 2 points over 2,000: {_held(two)}).",
        "",
        "P16 as written does not name the comparison whose spread it is judged on. The "
        "verdict above uses the research comparison, chosen after the runs had started; "
        f"on the other spreads its three parts read: {others}. The reading depends on "
        "the spread, which is the finding: a backtest's power is a property of the change "
        "being tested, not of the backtest.",
    ]


def render_power(root: Path) -> str:
    path = root / POWER_PATH
    if not path.exists():
        return "The power simulation has not been run (`augur power`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    grid = [int(n) for n in snap["grid"]]
    out = [
        f"{snap['sims']} simulated studies per n (seed {snap['seed']}), each n questions drawn "
        f"with replacement from the {snap['questions']} per-question differences of a real "
        f"paired comparison on this backtest (`{snap['model']}`), centred, with a known "
        "improvement planted. Power is the share of studies whose 95% interval excludes 0 in "
        "the improvement's direction; the δ = 0 row is the false-alarm rate (about 2.5% "
        "expected). Questions needed is the n reaching 80% power (interpolated in log n).",
        "",
    ]
    for name, comp in snap["comparisons"].items():
        if name != POWER_PRIMARY:
            continue
        out.append(
            f"**{name}**: per-question SD {comp['sd_brier']:.4f} Brier, "
            f"{comp['sd_h2h']:.1f} head-to-head points."
        )
        out.append("")
        out.append(
            "| Planted improvement | "
            + " | ".join(f"n = {n:,}" for n in grid)
            + " | Questions needed |"
        )
        out.append("|---|" + "---|" * (len(grid) + 1))
        for unit, key, fmt in (("Brier", "brier", "{:g}"), ("points", "h2h", "{:g}")):
            for delta, c in comp[key].items():
                need = c["needed"]
                if need is not None:
                    needed = format(need, ",")
                else:
                    needed = f"over {grid[-1]:,}" if float(delta) else "—"
                rates = " | ".join(f"{r:.0%}" for r in c["rates"])
                out.append(f"| {fmt.format(float(delta))} {unit} | {rates} | {needed} |")
        out.append("")
    out.append("Questions needed for 80% power, by the comparison whose spread is resampled:")
    out.append("")
    out.append("| Comparison | SD (Brier) | 0.01 Brier | 2 points | 5 points | 10 points |")
    out.append("|---|---|---|---|---|---|")
    for name, comp in snap["comparisons"].items():
        cells = []
        for key, delta in (("brier", "0.01"), ("h2h", "2"), ("h2h", "5"), ("h2h", "10")):
            need = comp[key][delta]["needed"]
            cells.append(f"over {grid[-1]:,}" if need is None else f"{need:,}")
        out.append(f"| {name} | {comp['sd_brier']:.4f} | " + " | ".join(cells) + " |")
    fs = FUTURESEARCH
    sd_se = fs["pm"] * math.sqrt(fs["n"])
    sd_ci = fs["pm"] / Z_95 * math.sqrt(fs["n"])
    out += [
        "",
        f"Beside FutureSearch's reported lead of {fs['lead']:.3f} ± {fs['pm']:.3f} Brier at "
        f"n = {fs['n']:,}: if ± is one standard error, their per-question SD is about "
        f"{sd_se:.3f} and a 0.01 difference needs about {power.analytic_n(sd_se, 0.01):,} "
        f"questions; if it is a 95% half-width, about {sd_ci:.3f} and "
        f"{power.analytic_n(sd_ci, 0.01):,}. Here, at the measured SD of the primary "
        f"comparison, the same formula gives "
        f"{power.analytic_n(float(snap['comparisons'][POWER_PRIMARY]['sd_brier']), 0.01):,} "
        "(the simulation's figure is in the table).",
        "",
        *_p16(snap["comparisons"]),
    ]
    return "\n".join(out) + "\n"


# -- calibration (Q4, M8) ------------------------------------------------------

CALIBRATION_PATH = Path("data/calibration/m8-calibration.json")
CALIBRATOR_NAMES = {
    "raw": "raw (the default)",
    "extremize-1.5": "fixed extremizing, ×1.5",
    "base-rate": "history's base rate (ignores the forecast)",
    "platt": "Platt",
    "isotonic": "isotonic",
}


def _sd(e: dict[str, Any], digits: int = 3) -> str:
    return f"{e['mean']:+.{digits}f} [{e['low']:+.{digits}f}, {e['high']:+.{digits}f}]"


def _cd(e: dict[str, Any], digits: int = 3) -> str:
    return f"{e['mean']:.{digits}f} [{e['low']:.{digits}f}, {e['high']:.{digits}f}]"


def render_calibration(root: Path) -> str:
    path = root / CALIBRATION_PATH
    if not path.exists():
        return "The calibration experiment has not been run (`augur calibrate`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    c, w, lc = snap["corpus"], snap["walk_forward"], snap["learning_curve"]
    fits = w["fits"]
    ev = c["resolution_evidence"]
    out = [
        f"Corpus C4: {c['instances']} question instances ({c['markets']} markets) from "
        f"{len(c['sets'])} ForecastBench sets ({c['sets'][0]} to {c['sets'][-1]}), "
        f"`{c['model']}`, no retrieval, one draw, base rate {c['base_rate']:.1%}. An outcome "
        "counts as known on the later of ForecastBench's resolution date and the time the "
        f"market's own API says it resolved: {ev['markets']} markets have that evidence, "
        f"{ev['later_than_forecastbench']} of them resolved after ForecastBench's date, and "
        f"the {ev['none']} without it ({ev['no_evidence_instances']} instances) are never "
        f"trained on. Walk-forward test (W): {w['instances']} instances ({w['markets']} "
        f"markets, sets {w['sets'][0]} to {w['sets'][-1]}), each calibrated on every outcome "
        f"known before it opened ({fits[0]['n']} to {fits[-1]['n']}; the latest each fit saw "
        "is in the snapshot, always before the day its questions opened). Intervals: paired "
        "bootstrap over markets, 10,000 resamples.",
        "",
        "| Calibrator | Brier | Brier − raw | Log score − raw (higher is better) | Log score | "
        "ECE | Sharpness | Mean | Rule |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in w["rows"]:
        raw = r["calibrator"] == "raw"
        out.append(
            f"| {CALIBRATOR_NAMES.get(r['calibrator'], r['calibrator'])} | {_cd(r['brier'])} | "
            f"{'—' if raw else _sd(r['vs_raw_brier'])} | "
            f"{'—' if raw else _sd(r['vs_raw_log'])} | {r['log']:.3f} | {r['ece']:.3f} | "
            f"{r['sharpness']:.3f} | {r['mean']:.3f} | {r['verdict'] or '—'} |"
        )
    out += [
        "",
        "Edge over the price (Brier of the forecast minus Brier of ForecastBench's recorded "
        "price at the freeze, on the same instances; below 0 would beat the price). "
        "*Readable*: Polymarket and Manifold, whose prices the bot can read live; "
        "*hidden*: Metaculus and INFER, whose prices it cannot. Brier − raw is the "
        "calibrator's effect within the group, from the same walk-forward fits on the pooled "
        "history.",
        "",
        "| Calibrator | Prices | n | Base rate | Price's Brier | Edge over the price "
        "| Brier − raw |",
        "|---|---|---|---|---|---|---|",
    ]
    for e in w["edge"]:
        effect = "—" if e["calibrator"] == "raw" else _sd(e["vs_raw_brier"])
        out.append(
            f"| {CALIBRATOR_NAMES.get(e['calibrator'], e['calibrator'])} | {e['group']} | "
            f"{e['n']} | {e['base_rate']:.1%} | {e['price_brier']:.3f} | {_sd(e['edge'])} "
            f"| {effect} |"
        )
    ks = sorted({int(r["k"]) for r in lc["rows"]})
    names = [n for n in CALIBRATOR_NAMES if n not in ("raw", "extremize-1.5")]
    out += [
        "",
        f"Learning curve (L): the same {lc['instances']} instances ({lc['markets']} markets) "
        f"at every k, each calibrated on the k outcomes most recently known before it opened "
        f"(the instances with at least {snap['method']['l_min']} known when they opened). "
        f"Raw Brier on them: {lc['raw_brier']:.3f}. Cells: Brier − raw [95% interval].",
        "",
        "| Resolutions used to fit (k) | " + " | ".join(CALIBRATOR_NAMES[n] for n in names) + " |",
        "|---|" + "---|" * len(names),
    ]
    cells = {(int(r["k"]), r["calibrator"]): r for r in lc["rows"]}
    for k in ks:
        out.append(
            f"| {k} | " + " | ".join(_sd(cells[(k, n)]["vs_raw_brier"]) for n in names) + " |"
        )
    rows = {r["calibrator"]: r for r in w["rows"]}
    shown = [n for n in ("raw", "platt", "isotonic") if n in rows]
    out += [
        "",
        "![Reliability diagram, walk-forward test](data/calibration/m8-calibration.svg)",
        "",
        "The diagram's points (W, ten equal-mass bins): mean forecast → share resolved Yes.",
        "",
        "| Bin | " + " | ".join(CALIBRATOR_NAMES[n] for n in shown) + " |",
        "|---|" + "---|" * len(shown),
    ]
    for b in range(len(rows["raw"]["bins"])):
        out.append(
            f"| {b + 1} | "
            + " | ".join(
                f"{rows[n]['bins'][b]['mean_p']:.2f} → {rows[n]['bins'][b]['freq']:.2f} "
                f"(n {rows[n]['bins'][b]['n']})"
                for n in shown
            )
            + " |"
        )
    out += _source_aware(snap)
    live = snap["live"]
    out += [
        "",
        f"Live: {live['binary_forecasts']} posted binary forecasts in the committed ledgers, "
        f"{live['resolved']} with a resolution the ledger holds, so the live arm has nothing "
        "to fit or test yet.",
        "",
        *_q4_verdicts(snap),
    ]
    return "\n".join(out) + "\n"


SOURCE_NAMES = {
    "all": "all of W",
    "polymarket": "Polymarket",
    "manifold": "Manifold",
    "metaculus": "Metaculus",
    "infer": "INFER",
}
SOURCED_NAMES = {
    "raw": "raw",
    "platt": "pooled Platt (M8)",
    "platt-by-source": "per-source Platt",
    "platt-partial": "partially pooled Platt",
}


def _source_aware(snap: dict[str, Any]) -> list[str]:
    """The 2026-11-22 follow-up: maps that know the source, by source (P23, P24)."""
    sa = snap.get("source_aware")
    if not sa:
        return []
    groups = {g["group"]: g for g in sa["by_source"]}
    names = [n for n in SOURCED_NAMES if n != "raw"]
    out = [
        "",
        "Source-aware maps (the follow-up stated in PLAN.md before it ran, P23 and P24): the "
        f"same {sa['instances']} walk-forward instances and the same {sa['fits']} fits, now "
        "with maps that see each question's source. Cells: Brier − raw [95% interval]; below "
        "0 is better than raw. The last row of each group is against pooled Platt instead.",
        "",
        "| Source | n | Base rate | Raw Brier | "
        + " | ".join(SOURCED_NAMES[n] for n in names)
        + " |",
        "|---|---|---|---|" + "---|" * len(names),
    ]
    for key in SOURCE_NAMES:
        g = groups.get(key)
        if g is None:
            continue
        rows = {r["calibrator"]: r for r in g["rows"]}
        out.append(
            f"| {SOURCE_NAMES[key]} | {g['n']} | {g['base_rate']:.1%} | "
            f"{rows['raw']['brier']:.3f} | "
            + " | ".join(_sd(rows[n]["vs_raw_brier"]) for n in names)
            + " |"
        )
    for key in ("all", "metaculus"):
        rows = {r["calibrator"]: r for r in groups[key]["rows"]}
        out.append(
            f"| {SOURCE_NAMES[key]}, against pooled Platt | {groups[key]['n']} | | | — | "
            + " | ".join(_sd(rows[n]["vs_platt_brier"]) for n in names[1:])
            + " |"
        )
    pf = sa["partial_last_fit"]
    offsets = ", ".join(f"{k} {v:+.2f}" for k, v in pf["offsets"].items())
    out += [
        "",
        f"The partially pooled map's last walk-forward fit ({pf['n']} outcomes): slope "
        f"{pf['a']:.2f}, shared intercept {pf['b']:+.2f}, offsets {offsets} (log-odds, prior "
        f"SD {pf['prior_sd']}). INFER is never trained on (no public resolution time), so it "
        "takes the pooled map or the shared intercept; its one W instance is shown, not read.",
        "",
        *_p23_p24(sa),
    ]
    return out


def _p23_p24(sa: dict[str, Any]) -> list[str]:
    g = {x["group"]: {r["calibrator"]: r for r in x["rows"]} for x in sa["by_source"]}
    met, allw = g["metaculus"], g["all"]
    part, per = met["platt-partial"]["vs_raw_brier"], met["platt-by-source"]["vs_raw_brier"]
    pooled = met["platt"]["vs_raw_brier"]
    halved = part["mean"] <= pooled["mean"] / 2
    within = all(
        abs(allw[n]["vs_platt_brier"]["mean"]) <= 0.01 for n in ("platt-partial", "platt-by-source")
    )
    choice = sa["choice"]
    return [
        f"- P23 (partially pooled still worse than raw on Metaculus, point above 0 and upper "
        f"bound above +0.01: {_held(part['mean'] > 0 and part['high'] > 0.01)} ({_sd(part)}); "
        f"cuts pooled Platt's Metaculus loss at least in half: {_held(halved)} "
        f"({pooled['mean']:+.3f} → {part['mean']:+.3f})).",
        f"- P24 (per-source Platt on Metaculus, upper bound below +0.01: "
        f"{_held(per['high'] < 0.01)} ({_sd(per)}); both maps within ±0.01 of pooled Platt "
        f"overall: {_held(within)}).",
        "",
        "Decision (the source-aware rule): "
        + (
            f"**{SOURCED_NAMES[choice]}** passes on Metaculus and overall and becomes the live map."
            if choice
            else "neither map's Metaculus interval clears the +0.01 margin against raw, so the "
            "live map stays pooled Platt and is **withheld from Metaculus questions** "
            "(`withheld_from` in `augur/live_calibrator.json`). Every live question is a "
            "Metaculus question, so live binary forecasts now go out raw."
        ),
    ]


def _q4_verdicts(snap: dict[str, Any]) -> list[str]:
    w = {r["calibrator"]: r for r in snap["walk_forward"]["rows"]}
    lc = {(int(r["k"]), r["calibrator"]): r for r in snap["learning_curve"]["rows"]}
    small = [k for k in (25, 50, 100) if (k, "platt") in lc]
    none_win = all(
        lc[(k, n)]["vs_raw_brier"]["high"] >= 0.0 for k in small for n in ("platt", "isotonic")
    )
    iso_worse = all(
        lc[(k, "isotonic")]["vs_raw_brier"]["mean"] > lc[(k, "platt")]["vs_raw_brier"]["mean"]
        for k in small
    )
    platt, iso = w["platt"]["vs_raw_brier"], w["isotonic"]["vs_raw_brier"]
    halved = w["platt"]["ece"] <= w["raw"]["ece"] / 2
    ext = w["extremize-1.5"]["vs_raw_brier"]
    g50 = -lc[(50, "platt")]["vs_raw_brier"]["mean"]
    g400 = -lc[(400, "platt")]["vs_raw_brier"]["mean"]
    pb = snap["walk_forward"]["platt_vs_base_rate"]
    winners = [n for n, r in w.items() if n != "raw" and r["vs_raw_brier"]["high"] < 0.0]
    best = min(winners, key=lambda n: w[n]["vs_raw_brier"]["mean"]) if winners else None
    return [
        "Predictions stated in PLAN.md before the run:",
        "",
        f"- P18 (Q4 as written: with k = 25, 50 and 100, no interval of Platt or isotonic "
        f"against raw wholly below 0: {_held(none_win)}; isotonic worse than Platt at each k: "
        f"{_held(iso_worse)}).",
        f"- P19 (on W, Platt at least 0.02 better than raw with the interval below 0: "
        f"{_held(platt['mean'] <= -0.02 and platt['high'] < 0.0)} ({_sd(platt)}); halves "
        f"raw's ECE: {_held(halved)} ({w['raw']['ece']:.3f} → {w['platt']['ece']:.3f}); "
        f"isotonic's interval below 0: {_held(iso['high'] < 0.0)} ({_sd(iso)})).",
        f"- P20 (extremizing ×1.5 worse than raw, interval above 0): "
        f"{_held(ext['low'] > 0.0)} ({_sd(ext)}).",
        f"- P21 (Platt's gain at k = 50 at least half its gain at k = 400): "
        f"{_held(g400 > 0 and g50 >= g400 / 2)} ({g50:+.3f} against {g400:+.3f}).",
        f"- P22 (Platt beats the history's base rate, interval including 0): "
        f"{_held(pb['mean'] < 0.0 and pb['low'] <= 0.0 <= pb['high'])} "
        f"(Platt − base rate {_sd(pb)}).",
        "",
        "Decision (M7's replacement rule on W): "
        + (
            f"**{CALIBRATOR_NAMES[best]}** replaces raw for this model's binary forecasts."
            if best
            else "no calibrator's interval lies below 0; raw stays."
        ),
    ]


# -- Q6 (M9) ----------------------------------------------------------------------

Q6_PATH = Path("data/q6/m9-q6.json")
PREREG = re.compile(
    r"<!-- q6-preregistration:begin -->\n(?P<body>.*?)<!-- q6-preregistration:end -->", re.S
)
MEASURE_NAMES = {
    "draws": "spread across draws (one model)",
    "models": "gap between two models",
    "passes": "spread across research passes",
    "confidence": "confidence: distance of the forecast from 50% in log-odds (a reference)",
}


def _ci(e: dict[str, Any], digits: int = 3) -> str:
    return f"{e['auroc']:.{digits}f} [{e['low']:.{digits}f}, {e['high']:.{digits}f}]"


def render_q6(root: Path) -> str:
    path = root / Q6_PATH
    if not path.exists():
        return "M9's analysis has not been run (`augur q6`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    pw = snap["power"]
    s138, s40 = snap["samples"]
    measures = [m for m in MEASURE_NAMES if m in s40["auroc"]]
    out = [
        f"Samples: **S138**, {s138['description']}, {s138['n']} questions with all three "
        f"draws; **S40**, {s40['description']}, {s40['n']} questions with five draws, the "
        f"second model's three and all three research passes. Model `{s138['model']}`; "
        "second model `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`; no new call, $0. "
        "A large error is a Brier score above the sample's median "
        f"({s138['median_brier']:.3f} on S138, {s40['median_brier']:.3f} on S40). Intervals: "
        "percentile bootstrap over questions, 10,000 resamples, seeded. What the n can "
        f"resolve: the AUROC's half-width at 0.5 is {pw['auroc_halfwidth_40']:.2f} at n = 40 "
        f"and {pw['auroc_halfwidth_138']:.2f} at n = 138; a true AUROC of "
        f"{pw['auroc_target']} needs {pw['auroc_needed']} questions to clear 0.5 with 80% "
        "power (Hanley and McNeil).",
        "",
        "| Measure | S138: AUROC for a large error | S40: AUROC for a large error | "
        "S138: wrong side of 50% (exploratory) | S40: wrong side of 50% (exploratory) |",
        "|---|---|---|---|---|",
    ]
    for m in measures:
        cells = []
        for key in ("auroc", "auroc_wrong_side"):
            for sm in (s138, s40):
                cells.append(_ci(sm[key][m]) if m in sm[key] else "—")
        out.append(f"| {MEASURE_NAMES[m]} | {cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} |")
    out += [
        "",
        f"Large errors: {s138['large_errors']} of {s138['n']} and {s40['large_errors']} of "
        f"{s40['n']}. Wrong side of 50% (|p − outcome| > 0.5, added after the run, see below): "
        f"{s138['auroc_wrong_side']['draws']['large']} and "
        f"{s40['auroc_wrong_side']['draws']['large']}.",
        "",
        "The controls and the trap (paired Brier difference, below 0 is better; head-to-head "
        "in tournament points, 100 × ln on the outcome, above 0 is better). Every fitted map "
        "is fitted leave-one-out.",
        "",
        "| Comparison | S138: Brier | S138: points | S40: Brier | S40: points |",
        "|---|---|---|---|---|",
    ]
    for key in ("A − raw", "B − raw", "B − A", "matched − raw"):
        a, b = s138["controls"][key], s40["controls"][key]
        out.append(
            f"| {a['label']} | {_sd(a['brier'])} | {_sd(a['h2h'], 1)} | {_sd(b['brier'])} | "
            f"{_sd(b['h2h'], 1)} |"
        )
    out += [
        "",
        f"The matched constant shrink multiplies every log-odds by k, the sample mean of "
        f"1 / (1 + spread): k = {s138['shrink_k']:.3f} on S138 and {s40['shrink_k']:.3f} on "
        "S40 (the live test's frozen k).",
        "",
        "Policies that use disagreement, against each control. Forecast-changing policies: "
        "Brier difference [interval], tournament points, and the questions needed to detect "
        "0.01 Brier at 80% power on the measured per-question spread. Skip: the "
        "tournament-point gain per question of leaving out the most-disagreed quarter, "
        "against ForecastBench's freeze-time value as the field (a skipped question scores 0).",
        "",
        "| Sample | Policy | Against | Brier | Points | n for 0.01 | Verdict |",
        "|---|---|---|---|---|---|---|",
    ]
    for sm in (s138, s40):
        for p in sm["policies"]:
            first = True
            for c in p["comparisons"]:
                verdict = p["verdict"] if first else ""
                if "brier" in c:
                    out.append(
                        f"| {sm['name'] if first else ''} | {p['policy'] if first else ''} | "
                        f"{c['label'].removeprefix('against ')} | {_sd(c['brier'])} | "
                        f"{_sd(c['h2h'], 1)} | {c['needed']} | {verdict} |"
                    )
                else:
                    out.append(
                        f"| {sm['name'] if first else ''} | {p['policy'] if first else ''} | "
                        f"{c['label']} | — | {_sd(c['gain'], 1)} | — | {verdict} |"
                    )
                first = False
    live = snap["live"]
    pol, ctl = live["by_half"]["policy"], live["by_half"]["control"]
    out += [
        "",
        f"Live half (pre-registered below): {live['units']} units in the committed ledgers, "
        f"{pol['units']} in the policy half (odd ids, {pol['resolved']} resolved) and "
        f"{ctl['units']} in the control half (even ids, {ctl['resolved']} resolved). The "
        f"analysis runs when the policy half has {live['target']} resolved binary questions "
        f"or on {live['deadline']}: "
        + ("**due**." if live["due"] else "not yet due, so no interval is computed."),
        "",
        *_q6_verdicts(snap),
    ]
    return "\n".join(out) + "\n"


def _q6_verdicts(snap: dict[str, Any]) -> list[str]:
    s138, s40 = snap["samples"]
    d138, d40 = s138["auroc"]["draws"], s40["auroc"]["draws"]
    p25 = all(d["auroc"] < 0.6 and d["low"] <= 0.5 <= d["high"] for d in (d138, d40))
    dis = {m: s40["auroc"][m]["auroc"] for m in ("draws", "models", "passes")}
    top = max(dis, key=lambda m: dis[m])
    mo = s40["auroc"]["models"]
    p26a = top == "models" and mo["auroc"] > 0.6 and mo["low"] <= 0.5 <= mo["high"]
    pa = s40["auroc"]["passes"]
    p26b = pa["low"] <= 0.5 <= pa["high"]
    a_raw = s138["controls"]["A − raw"]["brier"]
    m_raw = s138["controls"]["matched − raw"]["brier"]
    pols = [p for sm in (s138, s40) for p in sm["policies"]]

    # P28 names A and B as "both controls": for skip, that is skip on top of A
    # (or B) against A (or B) forecasting every question. Adoption also needs
    # the random-skip and matched controls, so it is a stricter test.
    def beats_a_and_b(p: dict[str, Any]) -> bool:
        if p["kind"] == "skip":
            cs = [c for c in p["comparisons"] if "every question" in c["label"]]
            return bool(cs) and all(c["gain"]["low"] > 0.0 for c in cs)
        cs = [c for c in p["comparisons"] if c["label"] in ("against A", "against B")]
        return all(c["brier"]["high"] < 0.0 for c in cs)

    beat = [
        f"{sm['name']} {p['policy']}"
        for sm in (s138, s40)
        for p in sm["policies"]
        if beats_a_and_b(p)
    ]
    none_adopted = not beat
    within = all(
        abs(c["brier"]["mean"]) <= 0.01
        for p in pols
        if p["kind"] != "skip"
        for c in p["comparisons"]
        if c["label"] == "against B"
    )
    resolvable = all(p["verdict"] == "not resolvable at this n" for p in pols)
    needed = snap["power"]["auroc_needed"]
    any_above = any(
        sm["auroc"][m]["auroc"] > 0.6
        for sm in (s138, s40)
        for m in sm["auroc"]
        if m != "confidence"
    )
    fixed = [p for sm in (s138, s40) for p in sm["policies"] if p["kind"] == "fixed"]
    small = all(
        abs(c["brier"]["mean"]) < c["brier"]["mde"]
        for p in fixed
        for c in p["comparisons"]
        if c["label"] == "against the matched constant"
    )
    return [
        "Predictions stated in PLAN.md before the run:",
        "",
        f"- P25 (draws' AUROC below 0.6 with an interval including 0.5, on S138 and S40): "
        f"{_held(p25)} ({_ci(d138)}; {_ci(d40)}).",
        f"- P26 (the two-model gap has the highest AUROC of the three on S40, above 0.6, "
        f"interval including 0.5: {_held(p26a)}, it is {_ci(mo)} and the highest is "
        f"{MEASURE_NAMES[top]}; passes' interval includes 0.5: {_held(p26b)} ({_ci(pa)})).",
        f"- P27 (control A beats raw on S138 with the interval below 0: "
        f"{_held(a_raw['high'] < 0)} ({_sd(a_raw)}); the matched constant beats raw on S138: "
        f"{_held(m_raw['mean'] < 0)} ({_sd(m_raw)})).",
        f"- P28 (no policy beats both controls, A and B, with an interval excluding 0: "
        f"{_held(none_adopted)}"
        + (
            f": {'; '.join(beat)} beat A and B forecasting every question, but not random "
            "skipping, which is why none is adopted"
            if beat
            else ""
        )
        + f"; every forecast-changing policy within ±0.01 Brier of B: "
        f"{_held(within)}).",
        f"- P29 (not resolvable at this n for every measure: {_held(resolvable)}; an AUROC of "
        f"0.6 needs more than 300 questions to clear 0.5: {_held(needed > 300)} ({needed})).",
        f"- Q6 as written (disagreement predicts error with AUROC above 0.6: "
        f"{_held(any_above)}; the fixed shrink improves on its matched constant by less than "
        f"the detectable effect: {_held(small)}).",
        "",
        "Verdict (M9's decision rule): "
        + (
            "no policy is adopted. Every disagreement-conditioned policy is **not resolvable at "
            "this n** against the controls; the fixed spread shrink is not posted live, and "
            "the live half is recomputed from the member rows as registered."
            if resolvable
            else "see the table: at least one policy is rejected or adopted."
        ),
    ]


def render_q6_preregistration(root: Path) -> str:
    """Q6's live test exactly as PLAN.md registered it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = PREREG.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no q6-preregistration block")
    return m.group("body")


# -- M11: the floor rule --------------------------------------------------------

FLOOR_RULE = re.compile(r"<!-- floor-rule:begin -->\n(?P<body>.*?)<!-- floor-rule:end -->", re.S)


def render_floor_rule(root: Path) -> str:
    """M11's floor rule exactly as PLAN.md registered it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = FLOOR_RULE.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no floor-rule block")
    return m.group("body")


# -- M12: the statistical arm's registration ----------------------------------------

M12_REGISTRATION = re.compile(
    r"<!-- m12-registration:begin -->\n(?P<body>.*?)<!-- m12-registration:end -->", re.S
)


def render_m12_registration(root: Path) -> str:
    """M12's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M12_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m12-registration block")
    return m.group("body")


# -- M13: dated news in the backtest ---------------------------------------------------

M13_REGISTRATION = re.compile(
    r"<!-- m13-registration:begin -->\n(?P<body>.*?)<!-- m13-registration:end -->", re.S
)
G_LEDGER = LEDGERS / "m13-c2-news.sqlite"
G_TOURNAMENT = Q2_TOURNAMENT + "+onepass-asof-open+news"
# Outside results the arm is set beside (PLAN.md, Frontier; self-reported, other protocols).
NEWS_OUTSIDE = (
    "Hindcast (arXiv 2607.14051): dated posts from a frozen Reddit snapshot lowered Brier "
    "on 8 of 9 open-weight models over 216 Polymarket markets, Qwen3-32B 0.234 to 0.179 "
    "(−0.055)",
    "AIA Forecaster (arXiv 2511.07678, re-read 2026-11-25): no search 0.1230, agentic search "
    "0.1140 (−0.009) on ForecastBench (its Table 3, set not named), and 0.116 to 0.085 "
    "(−0.031) on its market subset (Table 4), with a frontier model",
    "El Lahib et al. (arXiv 2602.00758): no retrieval 0.244, leak-free documents 0.242 "
    "(−0.002), gpt-oss-120b, Google results",
)


def render_m13_registration(root: Path) -> str:
    """M13's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M13_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m13-registration block")
    return m.group("body")


def _q13(root: Path) -> q13.Q13 | None:
    if not (root / G_LEDGER).exists():
        return None
    report = load_set(
        root / f"{Q2_SET}-llm.subset.json",
        root / f"{Q2_SET}_resolution_set.subset.json",
        released=date.min,
    )
    n_path, n_t = Q2_ARMS["N"]
    o_path, o_t = Q2_ARMS["O"]
    return q13.score_q13(
        questions=report.kept,
        sample=Q2_SAMPLE,
        n_arm=q2.ArmSource(root / n_path, n_t),
        o_arm=q2.ArmSource(root / o_path, o_t),
        g_arm=q2.ArmSource(root / G_LEDGER, G_TOURNAMENT),
        prices=q2.ArmSource(root / LEDGERS / "m5-replay-c2-prices.sqlite", Q2_TOURNAMENT),
    )


def render_news(root: Path) -> str:
    s = _q13(root)
    if s is None:
        return (
            "Arm G has not run: its ledger `data/ledgers/m13-c2-news.sqlite` is not committed "
            "(To measure has the commands).\n"
        )
    n = s.sample
    out = [
        f"C2's fixed sample, {n} questions, cutoff each question's open instant. Model "
        "`nvidia/nemotron-3-ultra-550b-a55b:free` in every role, 3 draws, median. Arm G is arm "
        "O's sources exactly as O's forecasters saw them plus at most three news sources "
        "(GDELT discovery, text from a Wayback capture at or before the cutoff); where none "
        "was admitted G's forecast is O's.",
        "",
        f"- Questions that gained a news source: {_pct(s.gained, n)}; with a news source GDELT "
        f"saw in the 30 days before open: {_pct(s.gained_recent, n)}.",
        f"- News sources admitted: {s.news} question-source pairs ({s.news / n:.2f} a "
        f"question), {s.pages} distinct pages. Sources a question was shown: O "
        f"{s.base_per_question:.2f}, G {s.g_per_question:.2f}.",
    ]
    if s.digest_questions:
        out.append(
            f'- One AP wire-digest page (a GKG "title" thousands of characters long) '
            f"matched {s.digest_questions} questions' queries and was the only news for "
            f"{s.digest_only} of them. Real articles only: "
            f"{_pct(s.gained - s.digest_only, n)} questions, "
            f"{s.real_uses} uses ({s.real_uses / n:.2f} a question). The last "
            "row below leaves the digest-only questions out (exploratory, chosen after the run)."
        )
    if s.domains:
        out.append(
            "- Most frequent news hosts: " + ", ".join(f"{d} {k}" for d, k in s.domains) + "."
        )
    out += [
        "",
        "| Arm | Brier [95% interval] | Log score | n |",
        "|---|---|---|---|",
    ]
    out += [f"| {r.arm} | {_est(r.brier, 4)} | {r.log:.3f} | {r.n} |" for r in s.arms]
    out += ["", "| Paired difference | Brier [95% interval] (MDE) |", "|---|---|"]
    rows = [*s.diffs, *s.gained_diffs, *s.priced_diffs, *s.unpriced_diffs, *s.article_diffs]
    out += [f"| {d.label} | {_signed(d.brier, 4)} ({d.brier.mde:.4f}) |" for d in rows]
    need = ", ".join(
        f"{v} questions for {k:.3f}" if v is not None else f"not computable for {k:.3f}"
        for k, v in s.needed.items()
    )
    out += [
        "",
        f"Spread of the per-question G − O Brier difference: SD {s.sd:.4f}; at 80% power "
        f"(two-sided 5%) that needs {need} (M7's research curve: 110 for 0.02).",
    ]
    if s.judged:
        sc = "/".join(str(c) for c in s.judge_scores)
        out += [
            "",
            f"The judge on the news sources (same model, El Lahib et al.'s 0 to 4 rubric): "
            f"{s.judged} question-source pairs judged, scores 0/1/2/3/4 {sc}, at 3 or more "
            f"{_pct(s.judged_major, s.judged)}.",
        ]
    else:
        out += ["", "The judge has not rated the news sources yet."]
    if s.cost is not None:
        c = s.cost
        out += [
            "",
            f"Cost per question that gained news ($0: free model): {c.calls:.1f} successful "
            f"model calls ({c.research_calls:.1f} research), {c.output_tokens:,.0f} output "
            f"tokens, {c.seconds:.0f} s wall time.",
        ]
    out += ["", "Beside outside results (not the same protocol): " + "; ".join(NEWS_OUTSIDE) + "."]
    go = s.diffs[0].brier
    gn = s.diffs[1].brier
    major = s.judged_major / s.judged if s.judged else None
    out += [
        "",
        f"**Verdict (registration item 5): {s.verdict}.**",
        "",
        "Predictions registered in PLAN.md before the run:",
        "",
        f"- P41 (under 60% gain recent news): {100 * s.gained_recent / n:.0f}% "
        f"{_held(s.gained_recent / n < 0.6)}.",
        f"- P42 (under 1.5 news sources a question): {s.news / n:.2f} {_held(s.news / n < 1.5)}.",
        f"- P43 (G − O between −0.055 and −0.002, interval includes 0): {go.mean:+.4f} "
        f"[{go.low:+.4f}, {go.high:+.4f}] "
        f"{_held(-0.055 <= go.mean <= -0.002 and go.low <= 0 <= go.high)}.",
        f"- P44 (verdict unresolved): {s.verdict} {_held(s.verdict == 'unresolved')}.",
        f"- P45 (G − N interval includes 0): [{gn.low:+.4f}, {gn.high:+.4f}] "
        f"{_held(gn.low <= 0 <= gn.high)}.",
        "- P46 (judge under 5% at 3 or more): "
        + (
            f"{100 * major:.1f}% {_held(major < 0.05)}."
            if major is not None
            else "**not yet tested**."
        ),
    ]
    return "\n".join(out) + "\n"


# -- M12: the statistical arm on C4 ---------------------------------------------------

STATARM_PATH = Path("data/statarm/m12-c4.json")
STATARM_GROUPS = {
    "all": "All of W",
    "priced": "Priced (Polymarket, Manifold)",
    "unpriced": "Unpriced (Metaculus, INFER)",
    "polymarket": "Polymarket",
    "manifold": "Manifold",
    "metaculus": "Metaculus",
    "infer": "INFER",
}
STATARM_ARMS = {
    "arm": "arm alone",
    "candidate": "primary candidate",
    "base-rate-blend": "base-rate blend",
}


def _stat_diff(e: dict[str, Any]) -> str:
    if e["n"] < 2 or e["clusters"] < 2:
        return f"{e['mean']:+.3f} (n = {e['n']}, no interval)"
    return f"{e['mean']:+.3f} [{e['low']:+.3f}, {e['high']:+.3f}]"


def render_statarm(root: Path) -> str:
    path = root / STATARM_PATH
    if not path.exists():
        return "M12's C4 comparison has not been run (`augur statarm`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    c = snap["corpus"]
    out = [
        f"Corpus C4, `{c['model']}`, no retrieval, one draw; M8's walk-forward set W: "
        f"{c['w_instances']} of {c['instances']} instances, {c['w_markets']} markets. No model "
        "call, $0. Brier score (lower is better); differences are paired by instance with "
        "a 95% bootstrap interval resampling markets (10,000 resamples, seeded).",
        "",
        "| Group | n (markets) | Base rate | Arm used | Augur | Arm alone | Primary "
        "candidate | Base-rate blend | Price alone |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for g in snap["groups"]:
        b = g["brier"]
        kinds = ", ".join(f"{k} {n}" for k, n in g["arm_kinds"].items())
        price = f"{b['price']:.4f}" if "price" in b else "hidden"
        out.append(
            f"| {STATARM_GROUPS[g['group']]} | {g['n']} ({g['markets']}) | {g['base_rate']:.3f} "
            f"| {kinds} | {b['augur']:.4f} | {b['arm']:.4f} | {b['candidate']:.4f} "
            f"| {b['base-rate-blend']:.4f} | {price} |"
        )
    out += [
        "",
        "Each arm minus Augur (negative: the arm is better than the model's raw forecast), "
        "and on priced instances each minus the price alone:",
        "",
        "| Group | Arm alone − Augur | Primary candidate − Augur | Base-rate blend − Augur "
        "| Primary candidate − price |",
        "|---|---|---|---|---|",
    ]
    for g in snap["groups"]:
        va, vp = g["vs_augur"], g["vs_price"]
        cand = (
            "0 (Augur unchanged)"
            if all(k == "base-rate" for k in g["arm_kinds"])
            else _stat_diff(va["candidate"])
        )
        vs_price = _stat_diff(vp["candidate"]) if vp else "—"
        out.append(
            f"| {STATARM_GROUPS[g['group']]} | {_stat_diff(va['arm'])} | {cand} "
            f"| {_stat_diff(va['base-rate-blend'])} | {vs_price} |"
        )
    out += [
        "",
        "| # | Statistic | Estimate | Registered rule | Verdict |",
        "|---|---|---|---|---|",
    ]
    for h in snap["hypotheses"]:
        out.append(
            f"| {h['id']} | {h['statistic']} | {_stat_diff(h['estimate'])} | {h['rule']} "
            f"| **{h['verdict']}** |"
        )
    return "\n".join(out) + "\n"


COVERAGE_PATH = Path("data/statarm/m12-coverage-minibench-2026-11-16.json")


def _level(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.4g}"


# -- M14: the pooled Q1 analysis --------------------------------------------------------

M14_REGISTRATION = re.compile(
    r"<!-- m14-registration:begin -->\n(?P<body>.*?)<!-- m14-registration:end -->", re.S
)
REREADS_PATH = Path("data/power/m14-rereads.json")


def render_m14_registration(root: Path) -> str:
    """M14's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M14_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m14-registration block")
    return m.group("body")


def render_m14_sample_size(root: Path) -> str:
    """Item 7's table: questions needed for +2 and +5 at the assumed spread."""
    del root
    out = [
        "Questions needed for a true lead at 80% power, read by the 90% interval's lower end "
        "(one-sided 5%), questions treated as independent (clustering by opening day only "
        "raises these): n = ⌈((z_0.95 + z_0.80) σ / δ)²⌉ (`augur.pooled.needed`).",
        "",
        "| Lead δ | σ = 32 (assumed, registered) | σ measured on the analysis date |",
        "|--------|------------------------------|---------------------------------|",
    ]
    for lead in pooled.LEADS:
        out.append(
            f"| +{lead:g} points | {pooled.needed(pooled.ASSUMED_SPREAD, lead):,} | "
            f"not yet readable (2027-01-11: `augur floor --pooled`) |"
        )
    out += [
        "",
        "For scale: one 60-question round reaches 80% power only for a lead of about "
        f"{(pooled.needed(pooled.ASSUMED_SPREAD, 1.0) / 60) ** 0.5:.1f} points at σ = 32, and the "
        "day's free calls cap a shadow day at about 45 questions (M11).",
    ]
    return "\n".join(out) + "\n"


def render_m14_rereads(root: Path) -> str:
    path = root / REREADS_PATH
    if not path.exists():
        return "The re-read simulation has not been run (`augur rereads`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    rounds = int(snap["rounds"])
    out = [
        f"**Synthetic** (made-up data, not a measurement): {int(snap['seasons']):,} simulated "
        f"seasons, seed {snap['seed']}, head-to-head per question drawn from a normal with mean "
        f"0 (a candidate with no lead) and SD {float(snap['spread']):g}, S = 0; the rule's lower "
        f"end read as mean − {float(snap['z']):.3f} × SD / √m (the normal approximation to its "
        "bootstrap). Share of seasons in which the one-round rule admits the no-lead candidate "
        "at least once within the first k rounds (`augur rereads`, re-checked by `make eval`).",
        "",
        "| Questions a round | Read as | "
        + " | ".join(f"k = {k}" for k in range(1, rounds + 1))
        + " |",
        "|---|---|" + "---|" * rounds,
    ]
    tables = {int(t["n"]): t for t in snap["tables"]}
    for n, t in tables.items():
        out.append(
            f"| {n} | cumulative (all rounds so far, re-read after each) | "
            + " | ".join(f"{x:.1%}" for x in t["cumulative"])
            + " |"
        )
        out.append(
            f"| {n} | each round alone | " + " | ".join(f"{x:.1%}" for x in t["separate"]) + " |"
        )
    out.append(
        "| (exact, independent rounds) | each round alone, 1 − 0.95^k | "
        + " | ".join(f"{rereads.analytic_separate(k):.1%}" for k in range(1, rounds + 1))
        + " |"
    )
    t60 = tables[60]
    cum4, sep4 = float(t60["cumulative"][-1]), float(t60["separate"][-1])
    out += [
        "",
        "Predictions registered before the simulation first ran (PLAN.md, m14-registration):",
        "",
        f"- P50 (at n = 60, cumulative re-reads after four rounds admit in 10% to 15% of "
        f"seasons): {cum4:.1%}, {_held(0.10 <= cum4 <= 0.15)}.",
        f"- P51 (at n = 60, each of four rounds alone admits in 15% to 22%): {sep4:.1%}, "
        f"{_held(0.15 <= sep4 <= 0.22)}.",
        "",
        "Read as: the floor rule's 5% holds only for one look. Re-reading it after every round "
        f"on the growing pool admits a no-lead candidate in {cum4:.1%} of seasons after four, "
        f"{cum4 / rereads.NOMINAL:.1f} times the nominal rate, and reading four rounds one at a "
        f"time in {sep4:.1%}, {sep4 / rereads.NOMINAL:.1f} times. This is why the floor rule "
        "decides one named round and the pooled analysis has one date and cannot admit.",
    ]
    return "\n".join(out) + "\n"


def render_statarm_coverage(root: Path) -> str:
    path = root / COVERAGE_PATH
    if not path.exists():
        return "The series rule has not been run on a round (`augur statarm --coverage`).\n"
    d = json.loads(path.read_text(encoding="utf-8"))
    out = [
        f"Round `{d['round']}` (project {d['project']}): {d['questions']} questions, "
        f"{d['numeric_or_discrete']} numeric or discrete; the series rule reaches "
        f"**{d['reached']}** and forecasts **{d['forecast']}**. Every other question gets no "
        "series (multiple choice, binary, or a numeric title naming no quoted series).",
        "",
        "| Post | Title | Series | Closes admitted (refused) | Last close | Outcome | "
        "10% / 40% / 80% |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in d["rows"]:
        if "query" not in r:
            continue
        pct = (
            " / ".join(_level(v) for lv, v in r["percentiles"] if lv in (0.1, 0.4, 0.8))
            if r.get("percentiles")
            else "—"
        )
        last = (
            f"{_level(r['last_close'])} ({r['last_day']})"
            if r.get("last_close") is not None
            else "—"
        )
        closes = f"{r['closes']} ({r['refused']})" if "closes" in r else "—"
        out.append(
            f"| {r['post_id']} | {r['title']} | {r.get('symbol', r['query'])} | {closes} "
            f"| {last} | {r['outcome']} | {pct} |"
        )
    return "\n".join(out) + "\n"


# -- M10: the ForecastBench same-question row -------------------------------------

FBCOMPARE_TOP = 5


def _fd(d: dict[str, Any]) -> str:
    if d["low"] is None:
        return f"{d['mean']:+.3f} (one market, no interval)"
    return f"{d['mean']:+.3f} [{d['low']:+.3f}, {d['high']:+.3f}]"


def _fname(e: dict[str, Any]) -> str:
    name = str(e["name"]).removeprefix("ForecastBench / ")
    notes = []
    if e.get("web_search"):
        notes.append("web search")
    if e["imputed_excluded"]:
        notes.append(f"{e['imputed_excluded']} imputed excluded")
    return name + (f" ({', '.join(notes)})" if notes else "")


def _frow(label: str, e: dict[str, Any]) -> str:
    return (
        f"| {label} | {_fname(e)} | {e['n']} | {e['brier']:.3f} | {e['augur_brier']:.3f} | "
        f"{_fd(e['diff'])} |"
    )


def _fcorpus(c: dict[str, Any]) -> list[str]:
    a = c["augur_brier"]
    agree = (
        "ForecastBench's processed files resolve every instance as Augur was scored"
        if not c["outcome_disagreements"]
        else f"{c['outcome_disagreements']} instances resolve differently in ForecastBench's "
        "processed files (scored with Augur's outcome)"
    )
    sets = c["sets"][0] if len(c["sets"]) == 1 else f"{c['sets'][0]} to {c['sets'][-1]}"
    out = [
        f"**{c['name']}**: {c['description']}, `{c['model']}`; {c['n']} instances "
        f"({c['markets']} markets, {sets}), base rate {100 * c['base_rate']:.1f}%. "
        f"Augur's Brier {a['mean']:.4f} [{a['low']:.4f}, {a['high']:.4f}]. {agree}.",
        "",
        "| Row | Entrant | n | Entrant's Brier | Augur's Brier, same n | "
        "Augur − entrant [95% interval] |",
        "|---|---|---|---|---|---|",
    ]
    entrants = c["entrants"]
    for e in entrants:
        if e["group"] == "market":
            out.append(_frow("market", e))
    for g in fbcompare.GROUPS:
        group = [e for e in entrants if e["group"] == g]
        s = c["groups"][g]
        if not group:
            continue
        name = fbcompare.GROUP_NAMES[g]
        by = {e["name"]: e for e in group}
        out.append(_frow(f"{name}: best", by[s["best"]]))
        out.append(
            f"| {name}: median of {s['count']} | — | {s['median_n']:g} (median) | "
            f"{s['median_brier']:.3f} | — | {s['median_diff']:+.3f} |"
        )
        out.append(_frow(f"{name}: worst", by[s["worst"]]))
    floor = c["groups"]["external"].get("shown_min_n", 0)
    ranked = [e for e in entrants if e["group"] == "external" and e["n"] >= floor]
    for k, e in enumerate(ranked[:FBCOMPARE_TOP], start=1):
        out.append(_frow(f"external #{k}", e))
    out += [
        "",
        "| Group | Entrants | Beat Augur (point) | Beat Augur (interval above 0) | "
        "Augur beats (interval below 0) | Augur's rank | Median Augur − entrant | "
        "Median entrant Brier |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for g in fbcompare.GROUPS:
        s = c["groups"][g]
        if not s["count"]:
            continue
        out.append(
            f"| {fbcompare.GROUP_NAMES[g]} | {s['count']} | {s['beat_augur']} | "
            f"{s['beat_augur_interval']} | {s['augur_beats_interval']} | "
            f"{s['augur_rank']} of {s['ranked']} | {s['median_diff']:+.3f} | "
            f"{s['median_brier']:.3f} |"
        )
    if c["unscored"]:
        names = ", ".join(_fname(u) for u in c["unscored"])
        out += ["", f"Not compared (every forecast imputed): {names}."]
    return [*out, ""]


def render_fbcompare(root: Path) -> str:
    path = root / fbcompare.SNAPSHOT
    if not path.exists():
        return "M10's same-question comparison has not been run (`augur fbcompare`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    pv = snap["provenance"]
    out = [
        f"Source: ForecastBench's processed forecast sets ({pv['url']}, {pv['bytes']:,} "
        f"bytes, SHA-256 `{pv['sha256']}`, last modified {pv['last_modified']}, fetched "
        f"{pv['fetched']}; {pv['licence']}, Forecasting Research Institute), cut to "
        "Augur's instances in `data/forecastbench/forecast-sets/` by "
        "`scripts/extract_forecast_sets.py`; snapshot `data/forecastbench/"
        "m10-same-question.json` (`augur fbcompare`). A positive Augur − entrant means the "
        "entrant beat Augur on the same questions. Intervals: paired bootstrap over "
        "markets, 10,000 resamples, seeded. Each entrant is compared only on its non-imputed "
        "forecasts (n per row). Best and worst are by Augur − entrant, among the group's "
        "entrants compared on at least half its median n; the external rows are the "
        f"{FBCOMPARE_TOP} with the largest Augur − entrant under the same floor. Counts, "
        "ranks and medians use every entrant; full per-entrant numbers are in the snapshot.",
        "",
    ]
    for c in snap["corpora"]:
        out += _fcorpus(c)
    out.append("Predictions stated in PLAN.md before the comparison:")
    out.append("")
    for v in snap["verdicts"]:
        out.append(
            f"- {v['id']} ({v['prediction']}): {_held(bool(v['held']))}. {v['numbers']}. "
            f"Read as: {v['reading']}."
        )
    return "\n".join(out) + "\n"


# -- M15: ForecastBench's dataset questions with no model ------------------------------

M15_REGISTRATION = re.compile(
    r"<!-- m15-registration:begin -->\n(?P<body>.*?)<!-- m15-registration:end -->", re.S
)
M15_ARMS = {
    "A": "A: always 50%",
    "B": "B: source base rate",
    "C": "C: series' own rate",
    "D": "D: series arm",
}


def render_m15_registration(root: Path) -> str:
    """M15's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M15_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m15-registration block")
    return m.group("body")


def _m15_name(name: str) -> str:
    return M15_ARMS.get(name, name)


M15_FEW_CLUSTERS = 8
"""Below this many clusters an interval is printed but marked as not meaningful."""


def _m15_ci(e: dict[str, Any]) -> str:
    mark = " †" if e["clusters"] < M15_FEW_CLUSTERS else ""
    return f"[{e['low']:+.4f}, {e['high']:+.4f}] ({e['clusters']}){mark}"


def _m15_row(c: dict[str, Any], label: str | None = None) -> str:
    what = f"{_m15_name(c['first'])} − {_m15_name(c['second'])}"
    return (
        f"| {label or c['group']} | {what} | {c['n']} | {c['mean']:+.4f} | "
        f"{_m15_ci(c['by_series'])} | {_m15_ci(c['by_date'])} |"
    )


def render_fbdataset(root: Path) -> str:
    path = root / fbdataset_eval.SNAPSHOT
    if not path.exists():
        return "M15's dataset row has not been run (`augur fbcompare`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    cov = snap["coverage"]
    left = ", ".join(f"{n:,} {why}" for why, n in sorted(cov["left_out"].items()))
    out = [
        f"**Label: {snap['label']}.** No model call, $0. Corpus: "
        f"{cov['dataset_questions']:,} dataset questions in the seven sets 2026-07-05 to "
        f"2026-09-27, {cov['instances']:,} scored instances on {cov['series']} series. Left "
        f"out: {left}. ForecastBench's processed files resolve "
        + (
            "every instance as the resolution sets do."
            if not cov["outcome_mismatches"]
            else f"{cov['outcome_mismatches']} instances differently (scored with the "
            "resolution set's outcome)."
        ),
        "",
        "Coverage by source:",
        "",
        "| Source | Instances | Questions | Series | B from ≥ 20 known outcomes | C with the "
        "series' own history | D reached | Series arm |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in cov["by_source"]:
        d = str(c["d_reached"]) if c["source"] == "yfinance" else "—"
        out.append(
            f"| {c['source']} | {c['instances']} | {c['questions']} | {c['series']} | "
            f"{c['b_from_history']} | {c['c_with_own_history']} | {d} | {c['series_arm']} |"
        )
    out += [
        "",
        f"yfinance closes: {cov['yfinance_with_closes']} of {cov['yfinance_questions']} "
        "questions have an admitted source in the closes ledger "
        f"(`{snap['provenance']['closes_ledger']}`); the rest get B.",
        "",
        "Brier on every corpus instance (lower is better):",
        "",
        "| Group | n | Yes share | A: 50% | B: source rate | C: series' rate | D: series arm "
        "| Naive | Imputed | Always 0.5 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for g in snap["briers"]:
        b = g["brier"]

        def cell(k: str, b: dict[str, float] = b) -> str:
            return f"{b[k]:.4f}" if k in b else "—"

        out.append(
            f"| {g['group']} | {g['n']} | {g['yes_share']:.3f} | {cell('A')} | {cell('B')} | "
            f"{cell('C')} | {cell('D')} | {cell('Naive')} | {cell('Imputed')} | "
            f"{cell('Always 0.5')} |"
        )
    out += [
        "",
        "Paired differences, first − second (negative: the first is better), 95% bootstrap "
        "intervals clustered by series and, separately, by resolution date (cluster counts "
        "in parentheses):",
        "",
        "| Group | Difference | n | Mean | By series | By date |",
        "|---|---|---|---|---|---|",
    ]
    for c in snap["comparisons"]:
        if c["group"] in ("pooled", "yfinance") or c["group"] in fbdataset.SOURCES:
            out.append(_m15_row(c))
    out += [
        "",
        "The named entries on their own instances (Brier, then the paired differences):",
        "",
        "| Entry | Kind | Set | n | Entry | A | B | C | Naive |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for e in snap["entrants"]:
        b = e["brier"]
        out.append(
            f'| {e["organization"]} "{e["model"]}" | {e["kind"]} | {", ".join(e["sets"])} | '
            f"{e['n']} | {b[e['entrant']]:.4f} | {b['A']:.4f} | {b['B']:.4f} | {b['C']:.4f} | "
            f"{b['Naive']:.4f} |"
        )
    out += [
        "",
        "| Group | Difference | n | Mean | By series | By date |",
        "|---|---|---|---|---|---|",
    ]
    for c in snap["comparisons"]:
        if c["group"] not in ("pooled", "yfinance") and c["group"] not in fbdataset.SOURCES:
            out.append(_m15_row(c))
    out += [
        "",
        f"† Fewer than {M15_FEW_CLUSTERS} clusters: one set has two or three resolution dates, "
        "so a date-clustered interval for one entry's set is printed but carries no weight.",
        "",
        "By source, each entry beside the arms on the same instances (Brier):",
        "",
        "| Entry | Source | n | Entry | A | B | C |",
        "|---|---|---|---|---|---|---|",
    ]
    for e in snap["entrants"]:
        for s in e["by_source"]:
            b = s["brier"]
            out.append(
                f"| {e['entrant']} | {s['source']} | {s['n']} | {b[e['entrant']]:.4f} | "
                f"{b['A']:.4f} | {b['B']:.4f} | {b['C']:.4f} |"
            )
    out += ["", "| # | Reading | Verdict |", "|---|---|---|"]
    for h in snap["hypotheses"]:
        out.append(f"| {h['id']} | {h['reading']} | **{h['verdict']}** |")
    f = snap["follow_up"]
    why = ("P52 and P53 both held" if f["p52_and_p53"] else "P52 and P53 did not both hold") + (
        "; B is no worse than stat-v1 (upper end below +0.01)"
        if f["b_no_worse_than_stat_v1"]
        else "; B is worse than stat-v1 (upper end at or above +0.01)"
    )
    out += [
        "",
        f"Follow-up (item 11): **{'opens' if f['opens'] else 'does not open'}**: {why}; "
        f"{f['reading']}.",
    ]
    return "\n".join(out) + "\n"


# -- M16: a newer free reader on the same questions ------------------------------------

M16_REGISTRATION = re.compile(
    r"<!-- m16-registration:begin -->\n(?P<body>.*?)<!-- m16-registration:end -->", re.S
)


def render_m16_registration(root: Path) -> str:
    """M16's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M16_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m16-registration block")
    return m.group("body")


def _m16_est(e: dict[str, Any] | None, digits: int = 3) -> str:
    if e is None:
        return "—"
    mde = "—" if e["mde"] is None else f"{e['mde']:.{digits}f}"
    return (
        f"{e['mean']:+.{digits}f} [{e['low']:+.{digits}f}, {e['high']:+.{digits}f}] "
        f"(n = {e['n']}, detectable {mde})"
    )


def _m16_s(ms: float | None) -> str:
    return "—" if ms is None else f"{ms / 1000:.1f} s"


def render_readers(root: Path) -> str:
    path = root / readercmp.SNAPSHOT
    if not path.exists():
        return "M16's comparison has not been run (`augur readers`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    use = snap["usage"]
    out = [
        f"Routes: current `{snap['routes']['current']}`, newer `{snap['routes']['newer']}`. "
        "One draw, no retrieval, $0 (free routes). Latency is the median over each route's "
        "successful forecaster calls (registration item 5).",
        "",
        "| Route | Forecast 2026-11-08 | Forecast 2026-11-22 | Not forecast | Calls | Errors "
        "| Median latency | Mean latency | Median output tokens |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name in ("current", "newer"):
        u = use[name]
        failed = sum(u["failed"].values())
        mean = None if u["mean_latency_ms"] is None else float(u["mean_latency_ms"])
        tokens = "—" if u["output_tokens_median"] is None else f"{u['output_tokens_median']:.0f}"
        out.append(
            f"| {name} | {u['forecast']['2026-11-08']} | {u['forecast']['2026-11-22']} | "
            f"{failed} | {u['calls']} | {u['errors']} | {_m16_s(u['median_latency_ms'])} | "
            f"{_m16_s(mean)} | {tokens} |"
        )
    left = ", ".join(f"{n} {why}" for why, n in sorted(snap["left_out"].items()) if n)
    out += [
        "",
        "Brier(newer) − Brier(current) on the questions both routes forecast that have "
        "resolved yes or no (negative favours the newer route; 95% paired bootstrap):",
        "",
        "| Set | Forecast before its resolution file? | Paired | Yes share | Brier newer "
        "| Brier current | Market price (same questions) | Newer − current |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, st in snap["sets"].items():
        market = st["brier_market"]
        price = "—" if market is None else f"{market['market']:.3f} (n = {market['n']})"
        yes = "—" if st["yes_share"] is None else f"{st['yes_share']:.2f}"
        out.append(
            f"| {name} | {'yes' if st['prospective'] else 'no (file unread; item 3)'} | "
            f"{st['paired']} | {yes} | {_m16_f(st['brier_newer'])} | "
            f"{_m16_f(st['brier_current'])} | {price} | {_m16_est(st['diff'])} |"
        )
    files = snap["resolution_files"]
    read = (
        "; ".join(
            f"{f['set']} fetched {f['fetched'][:16].replace('T', ' ')} UTC (upstream commit "
            f"{(f['upstream']['committed'] or '?')[:16].replace('T', ' ')} UTC, SHA-256 "
            f"`{f['sha256'][:12]}…`)"
            for f in files
        )
        if files
        else "none published yet"
    )
    out += [
        "",
        f"Resolution files read: {read}." + (f" Left out of the pairs: {left}." if left else ""),
        "",
        f"- Backtest, both sets: {_m16_est(snap['backtest'])}.",
        "- Live arm: "
        + (
            "no reading yet (from the 2026-12-14 round; To measure)."
            if snap["live"] is None
            else f"{snap['live']['questions']} questions; Brier "
            f"{_m16_est(snap['live']['brier_diff'])}; head-to-head "
            f"{_m16_est(snap['live']['head_to_head'], 1)}."
        ),
        f"- Pooled (the rule's quantity): {_m16_est(snap['pooled'])}.",
    ]
    if snap["n_needed"]:
        out.append(
            "- Questions needed at the measured spread (80% power, two-sided 5%): "
            + ", ".join(f"{n:,} for {t}" for t, n in snap["n_needed"].items())
            + "."
        )
    reading = snap["reading"]
    out += [
        "",
        f"**Verdict (registration item 6, {reading['kind']} reading"
        + (f" of {reading['date']}" if reading["date"] else "")
        + f"): {snap['verdict']}.**",
        "",
        "Predictions registered before any call (PLAN.md, m16-registration):",
        "",
    ]
    out += [f"- {h['id']}: {h['result']}." for h in snap["hypotheses"]]
    return "\n".join(out) + "\n"


def _m16_f(x: float | None) -> str:
    return "—" if x is None else f"{x:.3f}"


# -- M18: a day-of-year arm for temperature series --------------------------------------

M18_REGISTRATION = re.compile(
    r"<!-- m18-registration:begin -->\n(?P<body>.*?)<!-- m18-registration:end -->", re.S
)
M18_NAMES = {
    "A": "A: 50%",
    "B": "B: source rate",
    "C": "C: series' rate",
    "S": "S: day-of-year pairs",
    "S′": "S′: exceedance of the freeze value",
    "K": "K: calendar sign",
    "B+S": "B with S",
}


def render_m18_registration(root: Path) -> str:
    """M18's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M18_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m18-registration block")
    return m.group("body")


def _m18_name(name: str) -> str:
    return M18_NAMES.get(
        name, f'"{name}"' if name in ("stat-v1", "hybrid ensemble 1", "model-4") else name
    )


def _m18_row(c: dict[str, Any], label: str | None = None) -> str:
    what = f"{_m18_name(c['first'])} − {_m18_name(c['second'])}"
    ci = f"[{c['low']:+.4f}, {c['high']:+.4f}] ({c['clusters']})"
    extra = ""
    if "question_level" in c:
        q = c["question_level"]
        mark = " (optimistic)" if c["clusters"] < fbseason_eval.FEW_CLUSTERS else ""
        extra = f" | [{q['low']:+.4f}, {q['high']:+.4f}]{mark}"
    return f"| {label or c['group']} | {what} | {c['n']} | {c['mean']:+.4f} | {ci}{extra} |"


def _m18_cell(b: dict[str, float], k: str) -> str:
    return f"{b[k]:.4f}" if k in b else "—"


def render_fbseason(root: Path) -> str:
    path = root / fbseason_eval.SNAPSHOT
    if not path.exists():
        return "M18's rows have not been run (`augur fbcompare`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    rep, hold, conf = snap["replication"], snap["holdout"], snap["confirmatory"]
    out = [
        f"**Label: {snap['label']}.** No model call, $0. Observations: "
        f"`{snap['provenance']['observations_ledger']}` ({snap['provenance']['stations']} "
        "stations, each question's earlier-year windows admitted through the leakage gate).",
        "",
        f"**The corpus replication ({rep['label']}).** {rep['instances']} Meteo-France "
        f"instances on {rep['stations']} stations; usable year shifts per instance: median "
        f"{rep['shifts']['median']}, from {rep['shifts']['min']} to {rep['shifts']['max']}; "
        f"S not reached on {rep['not_reached']['S']}, S′ on {rep['not_reached']['S′']}.",
        "",
        "| Horizon | n | Yes share | A: 50% | B: source rate | S | S′ | K |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for h in rep["by_horizon"]:
        b = h["brier"]
        hz = "all" if h["horizon"] == "all" else f"{h['horizon']} days"
        out.append(
            f"| {hz} | {h['n']} | {h['yes_share']:.3f} | "
            + " | ".join(_m18_cell(b, k) for k in ("A", "B", "S", "S′", "K"))
            + " |"
        )
    out += [
        "",
        "Paired differences, first − second (negative: the first is better), 95% bootstrap "
        "intervals clustered by series (cluster counts in parentheses):",
        "",
        "| Group | Difference | n | Mean | Interval |",
        "|---|---|---|---|---|",
    ]
    for c in rep["comparisons"]:
        if c["group"].startswith("meteo") and c["second"] in ("A", "B", "K", "S", "Naive"):
            out.append(_m18_row(c))
    out += [
        "",
        "The published entries on the Meteo-France instances they forecast (Brier):",
        "",
        "| Entry | Sets | n | Entry | A | B | S | S′ | K |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for e in rep["entrants"]:
        b = e["brier"]
        out.append(
            f"| {_m18_name(e['entrant'])} | {', '.join(e['sets'])} | {e['n']} | "
            f"{b[e['entrant']]:.4f} | "
            + " | ".join(_m18_cell(b, k) for k in ("A", "B", "S", "S′", "K"))
            + " |"
        )
    out += ["", "| Group | Difference | n | Mean | Interval |", "|---|---|---|---|---|"]
    for c in rep["comparisons"]:
        if c["group"] == "meteo" and c["second"] in ("stat-v1", "hybrid ensemble 1", "model-4"):
            out.append(_m18_row(c))
    out += [
        "",
        "Pooled over every corpus instance and DBnomics alone (Meteo-France and ECB), B with S "
        "(S on Meteo-France instances, B elsewhere):",
        "",
        "| Group | n | A: 50% | B | B with S | Naive |",
        "|---|---|---|---|---|---|",
    ]
    for g in rep["pooled"]:
        b = g["brier"]
        out.append(
            f"| {g['group']} | {g['n']} | "
            + " | ".join(_m18_cell(b, k) for k in ("A", "B", "B+S", "Naive"))
            + " |"
        )
    out += ["", "| Group | Difference | n | Mean | Interval |", "|---|---|---|---|---|"]
    for c in rep["comparisons"]:
        if c["group"] in ("pooled", "dbnomics") or c["group"].startswith("gate seen"):
            out.append(_m18_row(c))
    left = "; ".join(
        f"{s}: " + ", ".join(f"{n} {why}" for why, n in sorted(r.items()))
        for s, r in sorted(hold["left_out"].items())
    )
    out += [
        "",
        f"**The later sets ({', '.join(hold['sets'])}).** {hold['instances']} instances on "
        f"{hold['series']} series in M15's form; temperature questions: "
        f"{hold['temperature_questions']}. Left out: {left}. None of the named entries "
        "forecast these sets under the same names, so the comparators are ForecastBench's "
        "baselines.",
        "",
        "| Group | n | Yes share | A: 50% | B | C | Naive | Imputed |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for g in hold["table"]:
        b = g["brier"]
        ys = "—" if g["yes_share"] is None else f"{g['yes_share']:.3f}"
        out.append(
            f"| {g['group']} | {g['n']} | {ys} | "
            + " | ".join(_m18_cell(b, k) for k in ("A", "B", "C", "Naive", "Imputed"))
            + " |"
        )
    out += ["", "| Group | Difference | n | Mean | Interval |", "|---|---|---|---|---|"]
    for c in hold["comparisons"]:
        out.append(_m18_row(c))
    out += [
        "",
        f"**P66: {hold['p66']['verdict']}.** {hold['p66']['reading']}.",
        "",
        f"**The confirmatory set: a {conf['kind']}.** {conf['planned']} instances "
        f"({conf['left_out']} more left out), resolving {conf['window'][0]} to "
        f"{conf['window'][1]}, read once on {conf['reading_day']}. Every arm's forecast on "
        "every instance is pinned in the snapshot before any outcome exists; K is "
        f"{fbseason.K_UP} on {conf['k_up']} of them and {fbseason.K_DOWN} on the rest; S "
        f"falls back to B on {conf['s_not_reached']}. Outcomes read: "
        + (
            f"the later re-cuts fetched {conf['outcomes_as_of']}."
            if conf["outcomes_as_of"]
            else "none yet (no later re-cut is committed)."
        ),
        "",
        "| Stratum | Planned | Published | (set, horizon) clusters | A: 50% | B | S | S′ | K |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for st in conf["strata"]:
        b = st["brier"]
        out.append(
            f"| {st['stratum']} | {st['planned']} | {st['published']} | {st['clusters']} | "
            + " | ".join(_m18_cell(b, k) for k in ("A", "B", "S", "S′", "K"))
            + " |"
        )
    if conf["comparisons"]:
        out += [
            "",
            "| Stratum | Difference | n | Mean | Clustered | Question level |",
            "|---|---|---|---|---|---|",
        ]
        out += [_m18_row(c) for c in conf["comparisons"]]
    gate = conf["gate"]
    out += [
        "",
        f"P65's instances: {gate['planned']} of the {gate['question_set']} set resolve in the "
        f"window ({gate['left_out']} more on questions the extract lacks); scored so far: "
        f"{gate['scored']}.",
        "",
        "| Prediction | Verdict | Reading |",
        "|---|---|---|",
    ]
    for h in conf["hypotheses"]:
        out.append(f"| {h['id']} | {h['verdict']} | {h['reading']} |")
    out.append(f"| P66 | {hold['p66']['verdict']} | {hold['p66']['reading']} |")
    return "\n".join(out) + "\n"


# -- M21: one rate per question template, pinned --------------------------------------------

M21_REGISTRATION = re.compile(
    r"<!-- m21-registration:begin -->\n(?P<body>.*?)<!-- m21-registration:end -->", re.S
)
M21_NAMES = {
    "A": "A: 50%",
    "B": "B: source rate",
    "C": "C: series' rate",
    "T": "T: template rate",
    "T0": "T0",
    "X": "X: composite",
    "B+S": "B with S",
}


def render_m21_registration(root: Path) -> str:
    """M21's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M21_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m21-registration block")
    return m.group("body")


def _m21_name(name: str) -> str:
    if name in M21_NAMES:
        return M21_NAMES[name]
    return f'"{name}"' if name in ("stat-v1", "hybrid ensemble 1", "model-4") else name


def _m21_row(c: dict[str, Any]) -> str:
    what = f"{_m21_name(c['first'])} − {_m21_name(c['second'])}"
    q = c["question_level"]
    few = " (few series)" if c["clusters"] < fbtemplate_eval.FEW_SERIES else ""
    return (
        f"| {c['group']} | {what} | {c['n']} | {c['mean']:+.4f} | "
        f"[{c['low']:+.4f}, {c['high']:+.4f}] ({c['clusters']}){few} | "
        f"[{q['low']:+.4f}, {q['high']:+.4f}] |"
    )


def _m21_cells(b: dict[str, float], keys: Sequence[str]) -> str:
    return " | ".join(f"{b[k]:.4f}" if k in b else "—" for k in keys)


def _m21_rules(d: dict[str, int]) -> str:
    return ", ".join(f"{k} {v}" for k, v in d.items())


_DIFF_HEAD = [
    "| Group | Difference | n | Mean | Series interval (series) | Question level |",
    "|---|---|---|---|---|---|",
]


def _m21_seen(seen: dict[str, Any], title: str, entrants: Sequence[str]) -> list[str]:
    out = [
        f"**{title}** {seen['instances']} instances on {seen['series']} series. T's rule on "
        f"them: {_m21_rules(seen['t_rules'])} (T: the template's own rate; C or B: fewer than "
        f"{fbtemplate.MIN_TEMPLATE} known outcomes).",
        "",
        "| Group | n | Series | Yes share | A: 50% | B | C | T | T0 | X |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for g in seen["table"]:
        out.append(
            f"| {g['group']} | {g['n']} | {g['series']} | {g['yes_share']:.3f} | "
            + _m21_cells(g["brier"], fbtemplate_eval.ARMS)
            + " |"
        )
    out += ["", *_DIFF_HEAD]
    sources = {g["group"] for g in seen["table"] if ":" not in g["group"]}
    for c in seen["comparisons"]:
        pair = (c["first"], c["second"])
        if (
            pair in (("T", "B"), ("T", "C"))
            or (pair == ("X", "B") and c["group"] in sources)
            or (pair in (("T0", "T"), ("X", "B+S")) and c["group"] == "pooled")
        ):
            out.append(_m21_row(c))
    if seen["entrants"]:
        out += [
            "",
            "The same instances beside the entries that forecast them (Brier, entry's own "
            "forecasts that are not imputed):",
            "",
            "| Entry | Group | n | Entry | X | T | B |",
            "|---|---|---|---|---|---|---|",
        ]
        for e in seen["entrants"]:
            b = e["brier"]
            out.append(
                f"| {_m21_name(e['entrant'])} | {e['group']} | {e['n']} | "
                + _m21_cells(b, [e["entrant"], "X", "T", "B"])
                + " |"
            )
        out += ["", *_DIFF_HEAD]
        out += [_m21_row(c) for c in seen["comparisons"] if c["second"] in entrants]
    return out


def render_fbcomposite(root: Path) -> str:
    path = root / fbtemplate_eval.SNAPSHOT
    if not path.exists():
        return "M21's rows have not been run (`augur fbcompare`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    man, rd = snap["manifest"], snap["reading"]
    out = [
        f"**Label: {snap['label']}.** No model call, $0. Every difference is first − second "
        "(negative: the first is better), with 95% bootstrap intervals over series and the "
        "question-level interval beside it.",
        "",
        *_m21_seen(
            snap["corpus"],
            f"The corpus: {snap['corpus']['label']}.",
            fbtemplate_eval.CORPUS_ENTRANTS,
        ),
        "",
        *_m21_seen(
            snap["holdout"],
            "M18's hold-out (the 2026-10-11 and 2026-10-25 sets), seen data, no verdict.",
            ("Naive", "Imputed"),
        ),
        "",
        f"**The pin.** `{fbtemplate.MANIFEST}`, SHA-256 `{man['sha256']}`, every forecast "
        "recomputed from the committed inputs by `augur composite-pin` and by this render's "
        f"`augur fbcompare`; registration `{man['registration_commit']}`. {man['instances']} "
        f"instances, {man['gate']} of them P65's. X's rule: {_m21_rules(man['x_rule'])}; T's "
        f"rule: {_m21_rules(man['t_rule'])}. The {man['first_set_wikipedia']} Wikipedia "
        "instances of the 2026-01-04 set have no earlier set: every arm is 0.5 there.",
        "",
        "| Group | Instances |",
        "|---|---|",
    ]
    for g, v in man["groups"].items():
        out.append(f"| ({g}) {v['label']} | {v['n']} |")
    out += [
        "",
        "| Template | n | By group | T's rule | X's rule | Mean X | Mean B | Median known "
        "outcomes |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in man["by_template"]:
        out.append(
            f"| `{r['template']}` | {r['n']} | {_m21_rules(r['groups'])} | "
            f"{_m21_rules(r['t_rule'])} | {_m21_rules(r['x_rule'])} | {r['mean_x']:.3f} | "
            f"{r['mean_b']:.3f} | {r['median_template_n']} |"
        )
    seen = (
        f"the later re-cuts fetched {rd['outcomes_as_of']}"
        if rd["outcomes_as_of"]
        else "none yet (no later re-cut is committed)"
    )
    out += [
        "",
        f"**The pinned instances: a {rd['kind']}.** Read once on {rd['reading_day']}. "
        f"Outcomes read: {seen}; {rd['resolved']} of {rd['planned']} resolved "
        f"({rd['fraction']:.1%}). {rd['caution']}.",
        "",
        "| Group | Planned | Resolved | Fraction |",
        "|---|---|---|---|",
    ]
    for p in rd["progress"]:
        out.append(f"| ({p['group']}) | {p['planned']} | {p['resolved']} | {p['fraction']:.1%} |")
    if rd["table"]:
        out += [
            "",
            "| Group | n | Series | Yes share | A: 50% | B | C | T | T0 | X |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for g in rd["table"]:
            out.append(
                f"| {g['group']} | {g['n']} | {g['series']} | {g['yes_share']:.3f} | "
                + _m21_cells(g["brier"], fbtemplate_eval.ARMS)
                + " |"
            )
        out += ["", *_DIFF_HEAD, *(_m21_row(c) for c in rd["comparisons"])]
    if rd["entrants"]:
        out += ["", "| Entry | n | By group | Entry | X | T | B |", "|---|---|---|---|---|---|---|"]
        for e in rd["entrants"]:
            out.append(
                f"| {_m21_name(e['entrant'])} | {e['n']} | {_m21_rules(e['groups'])} | "
                + _m21_cells(e["brier"], [e["entrant"], "X", "T", "B"])
                + " |"
            )
    m18 = root / fbseason_eval.SNAPSHOT
    m18_h: list[dict[str, Any]] = []
    if m18.exists():
        conf = json.loads(m18.read_text(encoding="utf-8"))
        m18_h = [h for h in conf["confirmatory"]["hypotheses"] if h["id"] == "P65"]
        m18_h.append({"id": "P66", **conf["holdout"]["p66"]})
    out += [
        "",
        f'The gate (X − "stat-v1", P76) has {rd["gate"]["n"]} scored instances so far; its '
        f"floor is P65's {rd['gate']['floor']}. It decides only whether a blend of Augur with "
        "X may be registered; P65, printed as M18 registered it, still decides M15's "
        "follow-up.",
        "",
        "| Prediction | Verdict | Reading |",
        "|---|---|---|",
    ]
    for h in rd["hypotheses"]:
        out.append(f"| {h['id']} | {h['verdict']} | {h['reading']} |")
    for h in m18_h:
        out.append(f"| {h['id']} (M18, as registered) | {h['verdict']} | {h['reading']} |")
    return "\n".join(out) + "\n"


# -- M19: what reading early costs ------------------------------------------------------

M19_REGISTRATION = re.compile(
    r"<!-- m19-registration:begin -->\n(?P<body>.*?)<!-- m19-registration:end -->", re.S
)


def render_m19_registration(root: Path) -> str:
    """M19's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M19_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m19-registration block")
    return m.group("body")


def _share(x: float) -> str:
    return f"{100 * x:.1f}%"


def _er_line(label: str, at: str, day: str, r: dict[str, Any]) -> str:
    """One row of the early-read table; a final row (no ``gap``) leaves the last cells empty."""
    ci = f"{r['diff']:+.4f} [{r['low']:+.4f}, {r['high']:+.4f}]"
    head = (
        f"| {label} | {at} | {day} | {r['n']} | {r['yes_share']:.3f} | "
        f"{r['augur_brier']:.4f} | {ci} |"
    )
    if "gap" not in r:
        return head + " | | |"
    covers = "yes" if r["covers"] else "**no**"
    control = _share(r["control"]["coverage"]) if "control" in r else ""
    return f"{head} {r['gap']['diff']:+.4f} | {covers} | {control} |"


def _er_sentence(p: dict[str, Any]) -> str:
    m = p["milestone"]
    if m == "M14" and p["exists"] and not p.get("of"):
        return (
            f"- **M14** (pooled Q1, read {p['date']}): a pooled snapshot exists, but no question "
            "was forecast by both Augur and the template, so no fraction resolved can be read."
        )
    if m == "M14" and not p["exists"]:
        return (
            "- **M14** (pooled Q1, registered for 2027-01-11): no reading exists; no pooled "
            f"snapshot is committed (`{earlyread.M14_SNAPSHOT}`, written by `augur floor "
            "--pooled ... --json`), and no shadow forecast had resolved when M19 was built."
        )
    if m == "M18" and not p["exists"]:
        return (
            f"- **M18** (confirmatory set, registered for 2027-01-11): no reading exists; "
            f"{p['resolved']} of its {p['of']} instances had a published outcome as of "
            f"{p['as_of']}."
        )
    if not p["exists"]:
        return f"- **{m}** ({p['set']} set): no reading exists; none of its questions has resolved."
    when = (
        "earlier than any measured fraction, so the 10% row is the closest"
        if p["earlier_than_measured"]
        else f"matched to the {p['matched_percent']}% row"
    )
    own = f" Its own yes share was {p['yes_share']:.2f}." if p.get("yes_share") is not None else ""
    return (
        f"- **{m}** ({p['set']} set, read {p.get('date', p.get('as_of'))}): read at "
        f"{p['resolved']} of {p['of']} questions resolved ({_share(p['fraction'])}), {when}: on C4 "
        f"a reading there misses the set's final paired difference by a median "
        f"{p['median_abs_gap']:.3f} Brier over the seven sets (pooled gap "
        f"{p['pooled_gap']:+.4f}), and the early pooled yes share is {p['pooled_yes_share']:.3f} "
        f"against {p['c4_final_yes_share']:.3f} on the whole corpus.{own}"
    )


def render_earlyread(root: Path) -> str:
    path = root / earlyread.SNAPSHOT
    if not path.exists():
        return "The early-read replay has not been run (`augur earlyread`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    corpus, t = snap["corpus"], snap["table"]
    out = [
        f"C4's walk-forward set W, {corpus['w_instances']} instances in {corpus['sets']} sets, "
        f"Augur's raw forecasts on `{corpus['model']}` (one draw, no retrieval, committed in "
        f"M8); {corpus['dated']} dated, {corpus['undated']} undated and left out. Each set re-read "
        "on the first day by which the given share of its outcomes was public; *Augur − base "
        "rate* is the paired Brier difference against the walk-forward base rate with its 90% "
        "bootstrap interval (markets resampled, 10,000 resamples, seed 20261119); *gap* is that "
        "early value minus the set's final value; *covers* says whether the early interval holds "
        f"the final value; *control* is the coverage of {earlyread.CONTROL_ORDERS} random orders "
        "cut at the same count (normal interval). No model call; $0.",
        "",
        "| Set | At (reached) | Day | n | Yes share | Augur Brier | Augur − base rate [90%] "
        "| Gap | Covers | Control |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    groups = [(qs, s) for qs, s in t["sets"].items()] + [("pooled", t["pooled"])]
    for qs, s in groups:
        for r in s["early"]:
            out.append(
                _er_line(qs, f"{r['percent']}% ({_share(r['reached'])})", r.get("day", "—"), r)
            )
        f = s["final"]
        last = s.get("last_day", "—")
        out.append(_er_line(f"**{qs}**", "100%", last, f))
    out += [
        "",
        "Coverage by fraction resolved, over the seven sets (nominal 90%):",
        "",
        "| At | Bootstrap covers | Normal covers | Control coverage | Median abs gap "
        "| Control median abs gap | Pooled gap | Pooled yes share / final |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in snap["coverage"]:
        out.append(
            f"| {c['percent']}% | {c['covered']} of {c['sets']} | {c['normal_covered']} of "
            f"{c['sets']} | {_share(c['control_coverage'])} | {c['median_abs_gap']:.4f} | "
            f"{c['control_median_abs_gap']:.4f} | {c['pooled_gap']:+.4f} | "
            f"{c['pooled_yes_ratio']:.3f} |"
        )
    out += [
        "",
        "Predictions registered before the first run (PLAN.md, m19-registration):",
        "",
        "| Prediction | Statistic | Reading | Rule | Verdict |",
        "|---|---|---|---|---|",
    ]
    for h in snap["hypotheses"]:
        out.append(
            f"| {h['id']} | {h['statistic']} | {h['reading']} | {h['rule']} | {h['verdict']} |"
        )
    out += ["", "Each progress reading, at the fraction it was read at:", ""]
    out += [_er_sentence(p) for p in snap["progress_readings"]]
    return "\n".join(out) + "\n"


# -- M20: the shadow round read from outside ---------------------------------------------

M20_REGISTRATION = re.compile(
    r"<!-- m20-registration:begin -->\n(?P<body>.*?)<!-- m20-registration:end -->", re.S
)


def render_m20_registration(root: Path) -> str:
    """M20's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M20_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m20-registration block")
    return m.group("body")


def _min(value: Any) -> str:
    return "none" if value is None else f"{value:.1f} min"


def _shadowread_one(slug: str, snap: dict[str, Any]) -> list[str]:
    st, tk, sp = snap["standings"], snap["ticks"], snap["spacing"]
    after = sp["after_forecast"]
    out = [
        f"**{slug}**, read as of {snap['as_of'][:16]}Z (`augur shadowread --round {slug}`, "
        f"inputs committed in `data/shadow/{slug}/`). Standings snapshot: "
        + (
            f"`{st['file']}`, fetched {st['fetched_at'][:16]}Z, {st['questions']} questions, "
            f"first opened {st['first_opens_at']}, "
            + ("every question closed." if st["complete"] else "not every question closed yet.")
            if st["file"]
            else "none of this round on the branch yet "
            + (
                "(the round has not opened)."
                if roundcov.is_minibench(slug)
                else "(the Standings job reads this project only under `AUGUR_SCHEDULE=all`)."
            )
        ),
        "",
        f"- Shadow exports on the branch: {tk['exports']}, of which {tk['forecasting']} forecast "
        "a question.",
    ]
    for label, ticks in (
        ("first two ticks", tk["first_two"]),
        ("first two that forecast", tk["first_two_forecasting"]),
    ):
        if ticks:
            names = "; ".join(f"`{t['name']}` ({len(t['forecast'])} forecast)" for t in ticks)
            out.append(f"- The {label}: {names}.")
    if tk["second_repeats_first"] is not None:
        out.append(
            f"- The second tick forecast {len(tk['second_repeats_first'])} of the "
            "first's questions."
        )
    out.append(
        f"- The chain since M17's merge ({sp['since'][:16]}Z): {sp['runs']} runs, "
        f"{sp['gaps']} gaps, "
        f"median {_min(sp['median'])}, largest {_min(sp['largest'])}, smallest "
        f"{_min(sp['smallest'])}; {sp['within_10_of_30']} of {sp['gaps']} within 10 minutes of 30. "
        f"After a tick that forecast: {after['gaps']} gaps, median {_min(after['median'])}."
    )
    nd = snap["not_dry_run"]
    out.append(
        f"- Rebuilt shadow ledger: {snap['leakage_violations']} leakage violations; "
        f"{nd['runs']} runs and {nd['submissions']} submissions that are not dry runs."
    )
    failed = snap["failed_runs"]
    out.append(
        f"- Runs since the merge that failed or were cut off after starting: {len(failed)}"
        + (
            ": "
            + "; ".join(
                f"{f['run_id']} {f['conclusion']} at {f['started'][:16]}Z ("
                + (
                    ", ".join(
                        f"{j['job']}: {', '.join(j['steps']) or 'no step named'}"
                        for j in f["failed"]
                    )
                    if f["failed"] is not None
                    else "jobs not fetched"
                )
                + ")"
                for f in failed
            )
            if failed
            else "."
        )
    )
    sw = snap["switch"]
    if sw is not None:
        keys = ", ".join(f"`{k}`" for k in sw["keys"])
        out.append(
            f"- The switch (the first export holding a run of {keys}): "
            + (
                f"`{sw['tick']}` at {sw['at'][:16]}Z. Questions that opened before it are "
                "the table's first line, never misses."
                if sw["tick"]
                else "none yet: the schedule has not sent a tick to this project, so every "
                "question of the round counts as opened before the switch."
            )
        )
    ft = snap["free_template"]
    if ft is not None:
        avg = "none" if ft["average"] is None else f"{ft['average']:.2f}"
        out.append(
            f"- The round's public score of `{ft['name']}` (the template on Augur's free "
            f"model), from the snapshot: {ft['score']:.1f} on {ft['coverage']:g} questions, "
            f"{avg} a question, rank {ft['rank']}."
        )
    if snap["by_day"]:
        out += [
            "",
            "| Opened (UTC day) | Questions | Augur | Template | `stat` | `blend` | All four "
            "| Ticks |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for d in snap["by_day"]:
            day = "before the switch" if d["day"] == "before switch" else d["day"]
            out.append(
                f"| {day} | {d['opened']} | {d['augur']} | {d['template']} | {d['stat']} | "
                f"{d['blend']} | {d['all_four']} | {d['ticks']} |"
            )
    if snap["without_all_four"]:
        causes: dict[str, int] = {}
        for w in snap["without_all_four"]:
            causes[w["cause"]] = causes.get(w["cause"], 0) + 1
        out += ["", "Questions without all four rows, by cause:", ""]
        out += [f"- {cause}: {n}" for cause, n in sorted(causes.items())]
    if snap["calls_by_day"]:
        out += [
            "",
            "The day's calls by project (model calls from the exports, template forecasts "
            "counted at 15 calls each, an estimate):",
            "",
            "| UTC day | Project | Model calls | Template forecasts | About |",
            "|---|---|---|---|---|",
        ]
        for c in snap["calls_by_day"]:
            out.append(
                f"| {c['day']} | `{c['project']}` | {c['augur_calls']} | {c['templates']} | "
                f"{c['calls']} |"
            )
    if not snap["predictions"]:
        return [*out, "", "No prediction is registered for this round."]
    out += ["", "| Prediction | Rule | Reading | Verdict |", "|---|---|---|---|"]
    for pr in snap["predictions"]:
        out.append(f"| {pr['id']} | {pr['rule']} | {pr['reading']} | {pr['verdict']} |")
    return out


def _render_rounds(root: Path, minibench: bool) -> str:
    paths = [
        p
        for p in sorted((root / shadowread.SNAPSHOT_DIR).glob("*.json"), reverse=True)
        if roundcov.is_minibench(p.stem) == minibench
    ]
    if not paths:
        return "No shadow round has been read yet (`make shadow-read ROUND=SLUG`).\n"
    out: list[str] = []
    for path in paths:
        if out:
            out.append("")
        out += _shadowread_one(path.stem, json.loads(path.read_text(encoding="utf-8")))
    return "\n".join(out) + "\n"


def render_shadowread(root: Path) -> str:
    """Every committed MiniBench ``data/shadow/SLUG.json`` (M20), newest round first."""
    return _render_rounds(root, minibench=True)


def render_shadowread_other(root: Path) -> str:
    """Every committed reading of a round that is not MiniBench (M22: Fall FutureEval)."""
    return _render_rounds(root, minibench=False)


# -- M22: Fall FutureEval in the shadow ---------------------------------------------------

M22_REGISTRATION = re.compile(
    r"<!-- m22-registration:begin -->\n(?P<body>.*?)<!-- m22-registration:end -->", re.S
)


def render_m22_registration(root: Path) -> str:
    """M22's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M22_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m22-registration block")
    return m.group("body")


# -- M23: a market price two weeks on as the endpoint -------------------------------------

M23_REGISTRATION = re.compile(
    r"<!-- m23-registration:begin -->\n(?P<body>.*?)<!-- m23-registration:end -->", re.S
)


def render_m23_registration(root: Path) -> str:
    """M23's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M23_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m23-registration block")
    return m.group("body")


def _sg_iv(e: dict[str, Any]) -> str:
    return f"{e['mean']:+.4f} [{e['low']:+.4f}, {e['high']:+.4f}]"


def _sg_line(label: str, t: dict[str, Any]) -> str:
    if "gap" not in t:
        return f"| {label} | {t['n']} | — | — | — | — | — | — |"
    r, n, days = t["sd_ratio"], t["n_needed"], t["days_saved"]
    return (
        f"| {label} | {t['n']} ({t['markets']}) | {_sg_iv(t['outcome'])} "
        f"| {_sg_iv(t['surrogate'])} | {_sg_iv(t['gap'])} "
        f"| {r['point']:.3f} [{r['low']:.3f}, {r['high']:.3f}] "
        f"| {n['outcome']:,} / {n['surrogate']:,} "
        f"| {days['median']:g} ({days['min']} to {days['max']}); {days['last']} |"
    )


def render_surrogate(root: Path) -> str:
    path = root / surrogate.SNAPSHOT
    if not path.exists():
        return "The surrogate reading has not been run (`augur surrogate`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    recorded = sum(snap["prices_recorded"].values())
    pairs: list[tuple[str, dict[str, Any]]] = [
        ("(a) C4: Augur raw − walk-forward base rate", snap["primary"])
    ]
    for name, t in snap["c2"].items():
        pairs.append((f"(b) C2 {name}: {t['a']} − {t['b']}", t))
    pairs.append(("(c) control: price as only source − no retrieval", snap["control"]))
    out = [
        f"Each pair's forecasts were fixed at the freeze and read no price (the control's arm "
        f"(d) read the freeze price). *Outcome* is the mean of d = (A − y)² − (B − y)², "
        f"*surrogate* the mean of s = (A − q)² − (B − q)² with q the market's own price "
        f"{snap['at_days']} days after the freeze ({recorded} Polymarket and Manifold prices "
        f"recorded in `{surrogate.PRICES_LEDGER}` by `augur backtest prices --at-days "
        f"{snap['at_days']}`), *gap* the mean of s − d; negative favours A. Eligible: the "
        f"market resolved after freeze + {snap['at_days']} days by its own resolution time. "
        f"Intervals 90%, {snap['resamples']:,} bootstrap resamples of markets, seed "
        f"{snap['seed']}. *n for 0.01* is the n at which each endpoint's detectable effect "
        "(5% two-sided, 80% power, from the clustered standard error) is 0.01 Brier. *Days "
        "saved*: the median of the days from freeze + 14 to the market's resolution (range), "
        "then the days from the pair's last freeze + 14 to its last resolution. No model call; "
        "$0.",
        "",
        "| Pair | n (markets) | Outcome [90%] | Surrogate [90%] | Gap s − d [90%] "
        "| SD(s) / SD(d) [90%] | n for 0.01: outcome / surrogate | Days saved |",
        "|---|---|---|---|---|---|---|---|",
    ]
    out += [_sg_line(label, t) for label, t in pairs]
    reasons = [*surrogate.REASONS, surrogate.READ_MARKET]
    out += [
        "",
        "Instances left out, by the first reason that applies (registration item 2):",
        "",
        "| Pair | " + " | ".join(r[0].upper() + r[1:] for r in reasons) + " |",
        "|---|" + "---|" * len(reasons),
    ]
    for label, t in pairs:
        left = t.get("left_out", {})
        out.append(f"| {label} | " + " | ".join(str(left.get(r, 0)) for r in reasons) + " |")
    out += [
        "",
        "Predictions registered before any later price was read (PLAN.md, m23-registration):",
        "",
        "| Prediction | Reading | Verdict |",
        "|---|---|---|",
    ]
    for name, h in snap["hypotheses"].items():
        out.append(f"| {name} | {h['why']} | {h['verdict']} |")
    return "\n".join(out) + "\n"


# -- M24: a numeric anchor from the series a question resolves on -----------------------

M24_REGISTRATION = re.compile(
    r"<!-- m24-registration:begin -->\n(?P<body>.*?)<!-- m24-registration:end -->", re.S
)


def render_m24_registration(root: Path) -> str:
    """M24's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M24_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m24-registration block")
    return m.group("body")


M26_REGISTRATION = re.compile(
    r"<!-- m26-registration:begin -->\n(?P<body>.*?)<!-- m26-registration:end -->", re.S
)


def render_m26_registration(root: Path) -> str:
    """M26's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M26_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m26-registration block")
    return m.group("body")


M26_DIR = Path("data/forecastbench/m26")


def _m26_interval(d: dict[str, Any]) -> str:
    if d.get("low") is None:
        return f"{d['mean']:+.4f}"
    return f"{d['mean']:+.4f} [{d['low']:+.4f}, {d['high']:+.4f}]"


def _m26_arm1_file(root: Path) -> list[str]:
    files = sorted((root / M26_DIR / "arm1").glob("*.1.json"))
    if not files:
        return ["Arm 1's file has not been written (`augur fbsubmit --arm 1`).", ""]
    path = files[0]
    doc = json.loads(path.read_text(encoding="utf-8"))
    groups: dict[tuple[str, str], list[float]] = {}
    for r in doc["forecasts"]:
        rule = str(r["reasoning"]).split(":", 1)[0]
        if r["resolution_date"] is None:
            rule = "freeze value" if rule.startswith("freeze value") else rule
        groups.setdefault((str(r["source"]), rule), []).append(float(r["forecast"]))
    out = [
        f"`{path.relative_to(root)}` ({len(doc['forecasts'])} forecasts for "
        f"`{doc['question_set']}`), by source and the rule that gave each forecast:",
        "",
        "| Source | Rule | Forecasts | Distinct values | Mean |",
        "|---|---|---:|---:|---:|",
    ]
    for (source, rule), ps in sorted(groups.items()):
        out.append(
            f"| {source} | {rule} | {len(ps)} | {len(set(ps))} | {statistics.fmean(ps):.3f} |"
        )
    return [*out, ""]


def render_fbsubmit(root: Path) -> str:
    """M26: arm 1's file, arm 1 on the resolved corpus sets, the dry run, P93 to P99."""
    out = _m26_arm1_file(root)
    seen_path = root / "data" / "forecastbench" / "m26-arm1-seen.json"
    if not seen_path.exists():
        return "\n".join(
            [*out, "The seen-data table has not been run (`augur fbsubmit --seen`).\n"]
        )
    seen = json.loads(seen_path.read_text(encoding="utf-8"))
    mk, ds = seen["market"], seen["dataset"]
    out += [
        f"Arm 1 on the resolved corpus sets: {seen['label']}. Differences are Brier(arm 1) − "
        "Brier(entry), paired on the instances both forecast, with a 95% bootstrap interval "
        "(10,000 resamples, seed 20261119) clustered by market on the market half and by series "
        "on the dataset half; positive means the entry did better.",
        "",
        f"Market half: C4's {mk['instances']} market instances ({mk['markets']} markets, "
        f"{', '.join(mk['sets'][:1])} to {mk['sets'][-1]}), arm 1 (the freeze value) Brier "
        f"{_m26_interval(mk['arm1_brier'])}; {mk['fallbacks']} fallbacks to 0.5; "
        f"{mk['left_out_not_market']} INFER instances left out (not a market source in item 1).",
        "",
        "| Entry | Sets | n | Arm 1 | Entry | Arm 1 − entry |",
        "|---|---|---:|---:|---:|---|",
    ]
    for e in mk["entrants"]:
        if not e.get("n"):
            out.append(f"| {e['entrant']} | | 0 | | | {e.get('note', '')} |")
            continue
        sets = e["sets"][0] if len(e["sets"]) == 1 else f"{len(e['sets'])} sets"
        out.append(
            f"| {e['entrant']} | {sets} | {e['n']} | {e['arm1_brier']:.4f} | "
            f"{e['entrant_brier']:.4f} | {_m26_interval(e['diff'])} |"
        )
    out += [
        "",
        f"Dataset half: M21's corpus ({ds['instances']} instances, {ds['series']} series, "
        f"{ds['sets'][0]} to {ds['sets'][-1]}). Arm 1 as registered takes B on the "
        f"{ds['meteo_france']} Meteo-France instances; M21's X (S there) is beside it. Brier: "
        f"arm 1 {ds['brier']['arm 1']:.4f}, X {ds['brier']['X']:.4f}.",
        "",
        "| Entry | n | Arm 1 | X | Entry | Arm 1 − entry | X − entry |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for e in ds["entrants"]:
        if not e.get("n"):
            out.append(f"| {e['entrant']} | 0 | | | | {e.get('note', '')} | |")
            continue
        b = e["brier"]
        out.append(
            f"| {e['entrant']} | {e['n']} | {b['arm 1']:.4f} | {b['X']:.4f} | "
            f"{b[e['entrant']]:.4f} | {_m26_interval(e['diff']['arm 1'])} | "
            f"{_m26_interval(e['diff']['X'])} |"
        )
    rows = [
        (h["id"], h["statement"], h["value"], h["verdict"], h.get("x_with_s_on_meteo"))
        for h in seen["hypotheses"]
    ]
    dry = root / M26_DIR / "dry-run" / "dry-run-arm3.json"
    out += ["", "| Prediction | Reading | Status |", "|---|---|---|"]
    for pid, statement, value, verdict, x in rows:
        x_value = "no data" if x is None or x["value"] is None else f"{x['value']:+.4f}"
        beside = f"; M21's X: {x_value}, {x['verdict']}" if x else ""
        sign = "" if pid == "P95" else "+"
        shown = "no data" if value is None else f"{value:{sign}.4f}"
        out.append(
            f"| {pid}: {statement} (seen data) | {shown}{beside} | **{verdict.capitalize()}** |"
        )
    for pid, statement in (
        ("P96", "arm 2 − arm 1 on the resolved market questions in [0.00, +0.03]"),
        ("P97", "arm 3 − arm 2 on the resolved market questions at most 0"),
        ("P98", "arm 1's overall Brier Index between the Naive Forecaster's and stat-v1's"),
    ):
        out.append(f"| {pid}: {statement} | no upload yet | **Not yet readable** |")
    if dry.exists():
        r = json.loads(dry.read_text(encoding="utf-8"))
        out.append(
            f"| P99: at least 90% of the dry run's draws return inside the cutoff | "
            f"{r['draws_returned_in_time']} of {r['draws_planned']} "
            f"({r['share_returned_in_time']:.1%}) | **{r['p99']['verdict'].capitalize()}** |"
        )
        out += [
            "",
            f"The dry run (`make fbsubmit-dry-run`, `{dry.relative_to(root)}`): {r['sample']} "
            f"market questions of `{r['question_set']}`, both routes side by side, each one "
            f"question at a time; {r['calls']} calls, {r['wall_minutes']} minutes wall time, "
            f"projected {r['projected_minutes_whole_set']} minutes for all "
            f"{r['market_questions']} market questions.",
            "",
            "| Route | Questions | Returned in time | Calls | Call errors | Median latency (s) "
            "| Max latency (s) |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for route, v in r["routes"].items():
            out.append(
                f"| `{route}` | {v['questions']} | {v['returned_in_time']} | {v['calls']} | "
                f"{v['call_errors']} | {v['latency_s']['median']} | {v['latency_s']['max']} |"
            )
    else:
        out.append(
            "| P99: at least 90% of the dry run's draws return inside the cutoff | "
            "not run (`make fbsubmit-dry-run`) | **Not yet readable** |"
        )
    return "\n".join(out) + "\n"


_AN_CLASS = {
    "quoted": "Quoted price or index",
    "us-macro": "US statistical release",
    "non-us-macro": "Non-US statistical release",
    "keyless-api": "Other keyless data API",
    "counter-page": "Count published on a web page",
    "one-off": "One-off (no series)",
}


def render_anchor(root: Path) -> str:
    path = root / "data" / "anchor" / "m24-anchor.json"
    if not path.exists():
        return "The anchor reading has not been run (`augur anchor`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    out = [
        f"`augur anchor`, {snap['label']}; registry SHA-256 `{snap['registry_sha256'][:12]}`. "
        f"{snap['questions']} numeric and discrete questions of the 2026-10-19, 11-02 and 11-16 "
        f"rounds: {snap['reached']} reached, {snap['forecast']} forecast, {snap['scored']} scored.",
        "",
        "| Class (labelled from the title) | Questions | Reached | Forecast |",
        "|---|---|---|---|",
    ]
    for c in snap["by_class"]:
        out.append(
            f"| {_AN_CLASS.get(c['class'], c['class'])} | {c['questions']} | {c['reached']} "
            f"| {c['forecast']} |"
        )
    out += ["", "| Rule | Reached | Forecast | Scored |", "|---|---|---|---|"]
    for r in snap["by_rule"]:
        out.append(f"| {r['rule']} | {r['reached']} | {r['forecast']} | {r['scored']} |")
    out += [
        "",
        "Each reached question (baseline score: Metaculus's, against the uniform CDF; "
        "band: the anchor's 10% to 90% quantiles):",
        "",
        "| Post | Rule | Series | Last value (day) | Band | Outcome | Baseline | In band |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in snap["rows"]:
        if "rule" not in r:
            continue
        if r["outcome"] != "forecast":
            why = r["outcome"].replace("|", "/")
            out.append(f"| {r['post_id']} | {r['rule']} | {r['series']} | {why} | | | | |")
            continue
        band = f"{r['band'][0]:.4g} to {r['band'][1]:.4g}"
        last = f"{r['last']:.6g} ({r['last_day']})"
        if "baseline" in r:
            out.append(
                f"| {r['post_id']} | {r['rule']} | {r['series']} | {last} | {band} "
                f"| {r['resolved']:.6g} | {r['baseline']:+.1f} "
                f"| {'yes' if r['in_band'] else 'no'} |"
            )
        else:
            out.append(
                f"| {r['post_id']} | {r['rule']} | {r['series']} | {last} | {band} "
                "| not published by the source | | |"
            )
    mean = snap["mean_baseline"]
    share = snap["band_share"]
    out += [
        "",
        f"Scored: {snap['scored']}; mean baseline score "
        f"{'none' if mean is None else f'{mean:+.2f}'}; inside the 10% to 90% band "
        f"{'none' if share is None else f'{share:.0%}'}.",
        "",
        "| Prediction | Rule | Reading | Verdict |",
        "|---|---|---|---|",
    ]
    for p in snap["predictions"]:
        out.append(f"| {p['id']} | {p['rule']} | {p['reading']} | {p['verdict']} |")
    return "\n".join(out) + "\n"


M27_REGISTRATION = re.compile(
    r"<!-- m27-registration:begin -->\n(?P<body>.*?)<!-- m27-registration:end -->", re.S
)


def render_m27_registration(root: Path) -> str:
    """M27's registration exactly as PLAN.md committed it (so a drift fails ``make eval``)."""
    plan = (root / "PLAN.md").read_text(encoding="utf-8")
    m = M27_REGISTRATION.search(plan)
    if m is None:
        raise ReportError("PLAN.md has no m27-registration block")
    return m.group("body")


def _m27_share(c: dict[str, Any]) -> str:
    if not c["n"]:
        return "none"
    text = f"{c['alike']:,}/{c['n']:,} = {c['share']:.3f}"
    if c.get("low") is not None:
        text += f" [{c['low']:.3f}, {c['high']:.3f}]"
    return text


def _m27_rho(r: dict[str, Any]) -> str:
    return f"{r['point']:.3f} [{r['low']:.3f}, {r['high']:.3f}]"


def _m27_count(c: dict[str, Any]) -> str:
    return f"{c['alike']}/{c['n']}" if c["n"] else "–"


def render_entrants(root: Path) -> str:
    path = root / entrants.SNAPSHOT
    if not path.exists():
        return "M27's reading has not been run (`augur surrogate --entrants`).\n"
    snap = json.loads(path.read_text(encoding="utf-8"))
    sets = snap["sets"]
    readable = [s for s in sets if s["readable"]["ranks"]]
    out = [
        f"Every ForecastBench entrant of C4's sets (M10's extract of the published forecast "
        f"sets, imputed forecasts dropped in every group) on M23's eligible instances: "
        f"Polymarket and Manifold questions still unresolved {snap['at_days']} days after the "
        f"freeze, with the market's own price then. An entrant is ranked, and two compared, on "
        f"at least {snap['min_shared']} shared instances; a pair *orders alike* when the mean "
        f"Brier difference against the price has the sign of the one against the outcome "
        f"(a zero is not alike). "
        f"*Large*: an outcome difference of at least {snap['band']} Brier. Intervals: "
        f"{int(100 * snap['level'])}% percentile, {snap['resamples']:,} resamples of the set's "
        f"markets (seed {snap['seed']}), the pairs and their bands held. ρ: Spearman between "
        f"the entrants' mean scores under the outcome and under the price (or the day-0 "
        f"stand-in, the median of the other entrants' forecasts). Augur's row: {snap['augur']}. "
        "`augur surrogate --entrants`, no model call, $0.",
        "",
        "| Set | Eligible | Ranked (shown / not / external / baseline) "
        "| Large pairs alike [90%] | Small pairs alike [90%] | ρ price [90%] "
        "| ρ day-0 [90%] | Augur's rank: outcome → price (of N) [rise 90%] |",
        "|---|---:|---|---|---|---|---|---|",
    ]
    for s in sets:
        if not s["readable"]["ranks"]:
            out.append(
                f"| {s['set']} | {s['eligible']} | {s['ranked']} | not readable (fewer than "
                f"{entrants.MIN_RANKED} entrants with {snap['min_shared']} eligible instances) "
                "| | | | |"
            )
            continue
        c = s["ranked_by_class"]
        a = s["augur"]
        out.append(
            f"| {s['set']} | {s['eligible']} | {s['ranked']} ({c['shown']} / {c['not shown']} "
            f"/ {c['external']} / {c['baseline']}) | {_m27_share(s['pairs']['large'])} "
            f"| {_m27_share(s['pairs']['small'])} | {_m27_rho(s['rho_price'])} "
            f"| {_m27_rho(s['rho_day0'])} | {a['rank_outcome']} → {a['rank_price']} "
            f"(of {a['of']}) [{a['low']:+g}, {a['high']:+g}] |"
        )
    out += [
        "",
        "By pair group (pairs alike / pairs; large, then small). *Neither shown*: two of "
        "ForecastBench's zero-shot runs without the freeze value; *both shown*: two with it; "
        "*one shown*: one of each; *other*: an external entry or a baseline in the pair.",
        "",
        "| Set | Neither shown | Both shown | One shown | Other |",
        "|---|---|---|---|---|",
    ]
    for s in readable:
        g = s["by_group"]
        cells = " | ".join(
            f"{_m27_count(g[k]['large'])}; {_m27_count(g[k]['small'])}"
            for k in entrants.PAIR_GROUPS
        )
        out.append(f"| {s['set']} | {cells} |")
    out += [
        "",
        "Rank rise under the price (outcome rank − price rank, places), median by class, and "
        "(post hoc, not registered) the day-0 stand-in's agreement with the outcome on the "
        "same pairs, beside the price's:",
        "",
        "| Set | Shown | Not shown | External | Baseline "
        "| Large alike: price / day-0 | Small alike: price / day-0 |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for s in readable:
        m = s["median_rise"]
        cells = " | ".join("–" if m[k] is None else f"{m[k]:+g}" for k in entrants.CLASSES)
        ph = s["post_hoc_day0_pairs"]
        out.append(
            f"| {s['set']} | {cells} "
            f"| {_m27_count(s['pairs']['large'])} / {_m27_count(ph['large'])} "
            f"| {_m27_count(s['pairs']['small'])} / {_m27_count(ph['small'])} |"
        )
    out += [
        "",
        "Predictions registered before any entrant was scored (PLAN.md, m27-registration):",
        "",
        "| | Verdict | Reading |",
        "|---|---|---|",
    ]
    for pid, v in snap["hypotheses"].items():
        out.append(f"| {pid} | {v['verdict']} | {v['why']} |")
    out += ["", f"**The decision for ports.** {snap['decision']['sentence']}"]
    return "\n".join(out) + "\n"


BLOCKS: dict[str, Block] = {
    b.name: b
    for b in (
        Block("forecastbench", render_forecastbench),
        Block("live-scores", render_live),
        Block("ledgers", render_ledgers),
        Block("standings", render_standings),
        Block("agent-pairs", render_agent_pairs),
        Block("templates", render_templates),
        Block("season", render_season),
        Block("replay", render_replay),
        Block("leakage", render_leakage),
        Block("fleet", render_fleet),
        Block("power", render_power),
        Block("calibration", render_calibration),
        Block("q6", render_q6),
        Block("q6-preregistration", render_q6_preregistration),
        Block("fbcompare", render_fbcompare),
        Block("floor-rule", render_floor_rule),
        Block("m12-registration", render_m12_registration),
        Block("m13-registration", render_m13_registration),
        Block("news", render_news),
        Block("statarm", render_statarm),
        Block("statarm-coverage", render_statarm_coverage),
        Block("m14-registration", render_m14_registration),
        Block("m14-sample-size", render_m14_sample_size),
        Block("m14-rereads", render_m14_rereads),
        Block("m15-registration", render_m15_registration),
        Block("fbdataset", render_fbdataset),
        Block("m16-registration", render_m16_registration),
        Block("readers", render_readers),
        Block("m18-registration", render_m18_registration),
        Block("fbseason", render_fbseason),
        Block("m21-registration", render_m21_registration),
        Block("fbcomposite", render_fbcomposite),
        Block("m19-registration", render_m19_registration),
        Block("earlyread", render_earlyread),
        Block("m20-registration", render_m20_registration),
        Block("shadowread", render_shadowread),
        Block("m22-registration", render_m22_registration),
        Block("shadowread-other", render_shadowread_other),
        Block("m23-registration", render_m23_registration),
        Block("surrogate", render_surrogate),
        Block("m24-registration", render_m24_registration),
        Block("anchor", render_anchor),
        Block("m26-registration", render_m26_registration),
        Block("fbsubmit", render_fbsubmit),
        Block("m27-registration", render_m27_registration),
        Block("entrants", render_entrants),
    )
}


# -- the file -------------------------------------------------------------------


def render(text: str, root: Path = REPO, only: Sequence[str] | None = None) -> str:
    """``text`` with every known block re-rendered; an unknown block name is an error."""

    def replace(match: re.Match[str]) -> str:
        name = match.group("name")
        block = BLOCKS.get(name)
        if block is None:
            raise ReportError(f"RESULTS.md has a block {name!r} that augur report cannot render")
        if only is not None and name not in only:
            return match.group(0)
        return match.group(1) + block.render(root) + match.group(4)

    return _BLOCK.sub(replace, text)


def check(path: Path, root: Path = REPO, required: Sequence[str] | None = None) -> list[str]:
    """The names of the blocks in ``path`` that differ from a fresh render.

    A block named in ``required`` but absent, or present more than once, is
    reported too, so deleting a block cannot make the check pass.

    Refuses while a committed ledger has unsaved write-ahead-log content: a
    reader sees it, git does not, so the check would pass here and fail on a
    clean checkout.
    """
    pending = [p.name for p in sorted((root / LEDGERS).glob("*.sqlite-wal")) if p.stat().st_size]
    if pending:
        raise ReportError(
            f"{', '.join(pending)} hold rows not yet in the committed files; finish or close "
            "the writer (sqlite3 FILE 'PRAGMA wal_checkpoint(TRUNCATE)') and run again"
        )
    text = path.read_text(encoding="utf-8")
    names = [m.group("name") for m in _BLOCK.finditer(text)]
    problems = {f"{n} (missing)" for n in required or () if n not in names}
    problems |= {f"{n} (twice)" for n in names if names.count(n) > 1}
    fresh = render(text, root)
    if fresh != text:
        olds = [(m.group("name"), m.group("body")) for m in _BLOCK.finditer(text)]
        news = [m.group("body") for m in _BLOCK.finditer(fresh)]
        problems |= {n for (n, body), now in zip(olds, news, strict=True) if body != now}
    return sorted(problems)

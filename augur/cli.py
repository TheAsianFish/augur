"""The ``augur`` command line."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import httpx

from augur import (
    anchorcmd,
    baseline,
    diagram,
    earlyread,
    entrants,
    fbcompare,
    fbdataset,
    fbdataset_eval,
    fbseason,
    fbseason_eval,
    fbsubmitcmd,
    fbtemplate,
    fbtemplate_eval,
    floor,
    livecal,
    q4,
    q6,
    reader,
    readercmp,
    report,
    rereads,
    scorecard,
    shadow,
    shadowread,
    standings,
    stateval,
    surrogate,
)
from augur.backtest import (
    PLAN_SUFFIX,
    PinnedClock,
    Retrieval,
    plan_queries,
    read_queries,
    run_forecastbench,
    sample,
    seeded_sample,
    write_queries,
)
from augur.clock import Clock, SystemClock, parse_iso
from augur.config import Settings
from augur.errors import AugurError, ConfigError, MissingCredentialsError
from augur.export import export_jsonl
from augur.forecastbench import FBMarketQuestion, load_open_set, load_set
from augur.importer import import_exports
from augur.judge import judge_arm
from augur.leakage import scan_ledger
from augur.ledger import Ledger
from augur.llm.catalog import (
    SNAPSHOT_PATH,
    fetch_catalog,
    load_snapshot,
    price_for,
    release_bound,
    snapshot_text,
)
from augur.llm.endpoints import Role, Route, endpoints_from_env, parse_route
from augur.llm.factory import build_providers, build_router, default_http_client
from augur.llm.openai_compat import OpenAICompatProvider
from augur.llm.probe import (
    PROBE_TIMEOUT_S,
    measure_limit,
    new_session_id,
    openrouter_key_status,
    probe_routes,
    record_limit,
    record_probes,
)
from augur.llm.registry import FRONTIER_TIER_NAME, in_frontier_tier
from augur.log import configure_logging, get_logger
from augur.metaculus import MetaculusClient
from augur.ratelimit import RateLimiter
from augur.redraw import recorded_research, research_from
from augur.replay import (
    LIVE_BLEND,
    LIVE_MARKETS,
    WITH_PRICES_SUFFIX,
    price_research,
    record_prices,
    recorded_prices,
)
from augur.research.asknews import AskNewsSearcher
from augur.research.dbnomics import DBnomicsFetcher
from augur.research.gdelt import GdeltSearcher, ResponseCache, gdelt_query
from augur.research.gkg import GkgIndex, build_index
from augur.research.markets import MarketsSearcher
from augur.research.series import SeriesFetcher
from augur.research.source import Searcher, Source
from augur.research.wayback import WaybackSearcher
from augur.research.wikipedia import WikipediaSearcher
from augur.resolve import (
    resolve_forecastbench,
    resolve_manual,
    resolve_manual_file,
    resolve_metaculus,
)
from augur.runner import TOURNAMENTS, ForecastRun, code_version, format_probe
from augur.statarm import load_base_rates
from augur.statlive import LiveStatArm

log = get_logger("augur.cli")
GDELT_CACHE = Path("data/backtest/gdelt-cache")
GKG_INDEX = Path("data/backtest/gdelt-gkg-index.tsv.gz")
GKG_MANIFEST = Path("data/backtest/gdelt-gkg-manifest.json")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="augur", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    fc = sub.add_parser(
        "forecast",
        help="forecast open questions (a dry run unless --submit)",
        description=(
            "Forecast a tournament's open binary, multiple-choice, numeric and discrete "
            "questions, soonest-closing first. Without METACULUS_TOKEN it runs "
            "on the committed sample questions; with it, on the live listing. Nothing is "
            "posted unless --submit is given."
        ),
    )
    fc.add_argument(
        "--tournament",
        default="minibench",
        help=f"slug or id; aliases: {', '.join(TOURNAMENTS)} (default minibench)",
    )
    posting = fc.add_mutually_exclusive_group()
    posting.add_argument(
        "--submit", action="store_true", help="post forecasts and private comments"
    )
    posting.add_argument(
        "--shadow-ledger",
        type=Path,
        metavar="PATH",
        help="a shadow tick (M11): skip every question this ledger already holds an Augur "
        "forecast for, before any model call; never submits (excludes --submit)",
    )
    fc.add_argument("--samples", type=Path, help="forecast sample posts from this directory")
    fc.add_argument("--max-questions", type=int, help="override AUGUR_MAX_QUESTIONS_PER_RUN")
    fc.add_argument("--ledger", type=Path, help="override AUGUR_LEDGER")
    fc.add_argument("--no-asknews", action="store_true", help="skip AskNews even with keys")
    fc.add_argument(
        "--markets",
        action=argparse.BooleanOptionalAction,
        default=LIVE_MARKETS,
        help="the markets searcher: the question's own community prediction where the token "
        "sees it and similar Manifold, Polymarket and Kalshi markets, priced as of the cutoff "
        "(on by default since M5's replay evaluation; RESULTS.md)",
    )
    fc.add_argument(
        "--blend",
        action=argparse.BooleanOptionalAction,
        default=LIVE_BLEND,
        help="blend a binary forecast with the question's own community prediction, when the "
        "markets searcher finds it, one third to two thirds in log-odds (on by default since M5)",
    )
    fc.add_argument(
        "--calibrate",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="apply the live calibrator (augur/live_calibrator.json) to binary forecasts from "
        "the model it was fitted on; other models' forecasts stay raw (M8), and so do "
        "questions from sources it is withheld from (Metaculus, so every live question)",
    )
    fc.add_argument(
        "--stat-arm",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="write M12's statistical arm and its registered blend as the stat and blend "
        "reference rows of each question, before it closes (on by default in a shadow tick, "
        "off otherwise; nothing it writes is posted)",
    )
    fc.add_argument(
        "--no-probe", action="store_true", help="skip the opening model probe (AUGUR_PROBE=0)"
    )
    fc.add_argument(
        "--coverage",
        type=Path,
        help="write the run's coverage report (forecast, missed, skipped, failed) as JSON",
    )
    fc.add_argument(
        "--reforecast",
        action="store_true",
        help="forecast again questions this account already forecast (bot-testing-area only)",
    )

    models = sub.add_parser("models", help="the model chains: list, probe, measure limits")
    models_sub = models.add_subparsers(dest="models_command", required=True)
    models_sub.add_parser(
        "list", help="each route with its listed price, listing date and tier (no model calls)"
    )
    probe = models_sub.add_parser(
        "probe",
        help="call each listed model once and record which answer; --burst measures limits",
    )
    probe.add_argument(
        "--route",
        action="append",
        default=[],
        metavar="ENDPOINT:MODEL",
        help="probe these routes instead of the configured chains (repeatable)",
    )
    probe.add_argument(
        "--burst",
        type=int,
        default=0,
        metavar="N",
        help="then send up to N requests back to back to each free route that answered, "
        "stopping at the first refusal, to measure its real rate limit (at most 60)",
    )
    probe.add_argument("--ledger", type=Path, help="override AUGUR_LEDGER")
    snap = models_sub.add_parser(
        "snapshot", help="refresh the committed copy of OpenRouter's model list"
    )
    snap.add_argument("--out", type=Path, default=SNAPSHOT_PATH)

    bt = sub.add_parser("backtest", help="forecast resolved questions with the clock pinned")
    bt_sub = bt.add_subparsers(dest="backtest_command", required=True)
    fb = bt_sub.add_parser(
        "forecastbench",
        help="ForecastBench market questions, no retrieval, as of each freeze date",
        description=(
            "Forecast the eligible questions of one ForecastBench question set with the "
            "configured forecast model and no retrieval. Resumable: questions that already "
            "have an aggregate in the ledger are not forecast again."
        ),
    )
    fb.add_argument("--questions", type=Path, required=True, help="question set JSON")
    fb.add_argument(
        "--resolutions",
        type=Path,
        help="resolution set JSON; without it the set is forecast before its outcomes are "
        "published (M16's prospective backtest: no retrieval only), and scored later with "
        "`augur resolve --forecastbench`",
    )
    fb.add_argument("--limit", type=int, help="forecast only the first N eligible questions")
    fb.add_argument("--ledger", type=Path, help="override AUGUR_LEDGER")
    fb.add_argument(
        "--retrieval",
        choices=("none", "open", "now"),
        default="none",
        help="none (the default); open: research each question as of its open instant "
        "(a backtest); now: research as of this moment, Q2's leaky arm (an unrestricted run, "
        "never scored as a backtest)",
    )
    fb.add_argument(
        "--searchers",
        default="wikipedia,wayback",
        help="comma-separated searchers for --retrieval (wikipedia, wayback, gdelt)",
    )
    fb.add_argument(
        "--add-to",
        type=Path,
        metavar="LEDGER",
        help="with --retrieval open: start from the sources arm O recorded in this ledger and "
        "add what --searchers find (M13's arm G); a question gaining nothing keeps O's forecast",
    )
    fb.add_argument(
        "--gdelt-cache",
        type=Path,
        default=GDELT_CACHE,
        help=f"where GDELT's answers are cached, one file per request (default {GDELT_CACHE})",
    )
    fb.add_argument(
        "--queries",
        type=Path,
        help="planned queries per question (JSON from --plan-out), shared by every arm",
    )
    fb.add_argument(
        "--plan-out",
        type=Path,
        help="only plan each question's queries as of its open instant and write them here",
    )
    fb.add_argument(
        "--loop",
        type=int,
        default=0,
        metavar="STEPS",
        help="with --retrieval: the bounded research loop with this many searches",
    )
    fb.add_argument(
        "--sample",
        type=int,
        help="only the first N eligible questions in question-id order (a fixed sample)",
    )
    fb.add_argument(
        "--prices",
        type=Path,
        help="arm (d): show each question's price recorded by `augur backtest prices` in this "
        "ledger as the brief's only source, and skip questions without one",
    )
    fb.add_argument(
        "--passes",
        type=int,
        choices=(1, 2),
        default=1,
        help="with --retrieval: 2 adds a second research pass on sub-questions",
    )
    fb.add_argument(
        "--research-from",
        type=Path,
        metavar="LEDGER",
        help="forecast from the briefs an arm recorded in this ledger (head count, model mix)",
    )
    fb.add_argument(
        "--research-arm",
        default="onepass-asof-open",
        help="with --research-from: the arm's label (default onepass-asof-open)",
    )
    fb.add_argument(
        "--first-member",
        type=int,
        default=0,
        help="number the draws from here (seed = member), to add to a recorded ensemble",
    )
    fb.add_argument(
        "--label",
        default="",
        help="with --research-from: a suffix naming this run's arm in the ledger",
    )
    fb.add_argument(
        "--seeded-sample",
        type=int,
        metavar="N",
        help="M27's registered sample: the Polymarket and Manifold questions sorted by "
        "(source, id), then random.Random(20261119).sample of N (all if fewer), run in the "
        "sampled order; not with --sample",
    )
    fb.add_argument(
        "--briefs",
        type=int,
        default=1,
        metavar="K",
        help="with --retrieval open: K research passes a question (M27's arm B), pass k "
        "planned and written at temperature 0.7 with seed k, member k drawing once on brief k; "
        "AUGUR_FORECASTERS must equal K (refused otherwise). 1 (the default) is one brief "
        "shared by every draw",
    )
    gk = bt_sub.add_parser(
        "gkg-index",
        help="build M13's local GDELT index from the 15-minute GKG files (no model call)",
        description=(
            "Download every GDELT GKG 2.1 file with a batch stamp after --start and at or "
            "before --end, check each against the MD5 in GDELT's master list, and write one "
            "line per article (batch stamp, URL, page title) to --out as gzipped TSV, with a "
            "manifest. The gdelt searcher reads it when GDELT's DOC API refuses."
        ),
    )
    gk.add_argument("--start", required=True, help="exclusive, ISO 8601 UTC")
    gk.add_argument("--end", required=True, help="inclusive, ISO 8601 UTC (the cutoff)")
    gk.add_argument("--out", type=Path, default=GKG_INDEX, help=f"default {GKG_INDEX}")
    gk.add_argument("--manifest", type=Path, default=GKG_MANIFEST, help=f"default {GKG_MANIFEST}")
    dc = bt_sub.add_parser(
        "dataset-closes",
        help="record each M15 yfinance question's daily closes as of its freeze instant",
        description=(
            "For every yfinance question of M15's corpus sets (data/forecastbench/dataset), "
            "fetch the ticker's daily closes from Yahoo Finance's keyless chart endpoint for "
            f"the {fbdataset.FETCH_DAYS} days before its freeze instant, keep only closes "
            "dated at or before it (day D's close is dated 00:00 UTC of D + 1), and write them "
            "to the ledger as one dated source, admitted through the leakage gate. No model "
            "is called. Resumable: questions the ledger holds are skipped. Free."
        ),
    )
    dc.add_argument(
        "--ledger", type=Path, default=fbdataset.LEDGER, help=f"default {fbdataset.LEDGER}"
    )
    ds = bt_sub.add_parser(
        "dbnomics-series",
        help="record each M18 Meteo-France question's earlier-year observations from DBnomics",
        description=(
            "For every Meteo-France question M18's arms read (M15's corpus sets and the "
            "confirmatory manifest, data/forecastbench/m18/confirmatory.json), fetch the "
            "station's daily series once from DBnomics' keyless v22 API, keep only the "
            "observations dated at or before the question's freeze instant (day D's is dated "
            "00:00 UTC of D + 1) on the earlier-year days arms S, S' and K read, and write "
            "them to the ledger as one dated source, admitted through the leakage gate. No "
            "model is called. Resumable: questions the ledger holds are skipped. Free."
        ),
    )
    ds.add_argument(
        "--ledger", type=Path, default=fbseason.LEDGER, help=f"default {fbseason.LEDGER}"
    )
    bp = bt_sub.add_parser(
        "prices",
        help="record each ForecastBench market question's exact price as of its freeze date",
        description=(
            "Fetch each eligible question's price from its market's public API as of the "
            "freeze instant (Manifold's last bet, Polymarket's last price-history point, "
            "the Metaculus aggregate where the token sees it) and record it as a dated "
            "market source. No model is called. Free."
        ),
    )
    bp.add_argument("--questions", type=Path, required=True, help="question set JSON")
    bp.add_argument("--resolutions", type=Path, required=True, help="resolution set JSON")
    bp.add_argument("--ledger", type=Path, required=True, help="the ledger to write")
    bp.add_argument(
        "--at-days",
        type=int,
        default=0,
        help="read each price as of the freeze plus this many days (M23: 14), Polymarket and "
        "Manifold only, against a question whose cutoff is that instant; resumable",
    )

    jd = sub.add_parser(
        "judge",
        help="rate each source a backtest arm showed its forecasters for leakage (0 to 4)",
        description=(
            "Rate every source the forecasters of one arm were shown, with El Lahib et al.'s "
            "0 to 4 leakage rubric, using the first research model. The judge sees the "
            "resolution. Resumable: questions already judged are skipped."
        ),
    )
    jd.add_argument("--ledger", type=Path, required=True, help="the arm's ledger")
    jd.add_argument("--tournament", required=True, help="the arm's tournament label")
    jd.add_argument("--questions", type=Path, required=True, help="question set JSON")
    jd.add_argument("--resolutions", type=Path, required=True, help="resolution set JSON")
    res = sub.add_parser(
        "resolve",
        help="append resolutions (and references Metaculus exposes) to a ledger",
        description=(
            "Read each live or dry-run question in the ledger from Metaculus and append its "
            "resolution, the community aggregate and Metaculus's own scores where the API "
            "shows them; or resolve a backtest from a ForecastBench resolution set; or "
            "record one resolution read by hand; or a round's resolutions from a CSV file, "
            "all of the round's forecast questions or none."
        ),
    )
    res.add_argument("--ledger", type=Path, help="override AUGUR_LEDGER")
    how = res.add_mutually_exclusive_group()
    how.add_argument("--forecastbench", type=Path, help="a ForecastBench resolution set JSON")
    how.add_argument(
        "--manual", nargs=2, metavar=("POST_ID", "VALUE"), help="record one resolution by hand"
    )
    how.add_argument(
        "--manual-file",
        type=Path,
        metavar="F",
        help="a CSV with the header post_id,value,evidence (an evidence URL on every line); "
        "written only if no question of the --standings round that the ledger forecast is "
        "left without a resolution",
    )
    how.add_argument(
        "--skeleton",
        action="store_true",
        help="M25: write the round's resolution file to --out, one line per post of "
        "--standings with what the ledger recorded; value and evidence filled only where "
        "M24's registry reads the outcome from the source the question names",
    )
    res.add_argument("--evidence", default="", help="where a --manual resolution was read")
    res.add_argument(
        "--standings",
        type=Path,
        metavar="S",
        help="the round's standings snapshot (augur standings --out); needed by --manual-file "
        "and --skeleton",
    )
    res.add_argument(
        "--round",
        dest="round_slug",
        metavar="SLUG",
        help="refuse --standings unless it is this round's snapshot (its slug, or while the "
        "slug is still minibench, minibench-START)",
    )
    res.add_argument("--out", type=Path, metavar="F", help="--skeleton: the file to write")
    res.add_argument(
        "--offline",
        action="store_true",
        help="--skeleton: read no outcome (every line left open)",
    )

    sc = sub.add_parser(
        "score",
        help="score resolved forecasts in one or more ledgers, with paired intervals",
    )
    sc.add_argument("ledgers", type=Path, nargs="+")
    sc.add_argument(
        "--cluster",
        choices=("question", "week", "source"),
        default="question",
        help="what the bootstrap resamples: questions, opening weeks or sources",
    )
    sc.add_argument(
        "--mode",
        action="append",
        choices=("live", "dry_run", "backtest", "unrestricted"),
        help="runs to score (repeatable); by default every mode but unrestricted",
    )
    sc.add_argument("--resamples", type=int, default=10_000)

    rep = sub.add_parser(
        "report", help="re-render RESULTS.md's generated blocks from the committed ledgers"
    )
    rep.add_argument("--path", type=Path, default=Path("RESULTS.md"))
    rep.add_argument(
        "--check", action="store_true", help="exit 1 if the file differs from a fresh render"
    )

    pw = sub.add_parser(
        "power",
        help="the M7 power simulation: questions needed to detect a planted improvement",
    )
    pw.add_argument("--out", type=Path, default=report.POWER_PATH)
    pw.add_argument(
        "--check", action="store_true", help="exit 1 if the committed file differs from a re-run"
    )

    rr = sub.add_parser(
        "rereads",
        help="M14, synthetic: how often re-reading the one-round floor rule admits a "
        "candidate with no lead",
    )
    rr.add_argument("--out", type=Path, default=report.REREADS_PATH)
    rr.add_argument(
        "--check", action="store_true", help="exit 1 if the committed file differs from a re-run"
    )

    er = sub.add_parser(
        "earlyread",
        help="M19: on C4, each set re-read at 10%%, 25%%, 50%% and 75%% resolved, against the "
        "whole set (no model call)",
    )
    er.add_argument("--out", type=Path, default=earlyread.SNAPSHOT)
    er.add_argument(
        "--check", action="store_true", help="exit 1 if the committed file differs from a re-run"
    )

    anchorcmd.add_parser(sub)
    fbsubmitcmd.add_parser(sub)

    sg = sub.add_parser(
        "surrogate",
        help="M23: each price-blind pair scored against the market's price 14 days after the "
        "freeze and against the outcome (no model call)",
        description=(
            "Score each registered pair (Augur's raw forecast against the walk-forward base rate "
            "on C4; M7's research and head-count arms on C2; M5's price-as-source arm as a "
            "control) on the instances still unresolved 14 days after the freeze, under both "
            "endpoints, and write the snapshot. With --ledger, score two arms of that ledger "
            "instead (printed, not written); before 2027-01-11 a ledger a registered comparison "
            "reads (M14, M16, M18, M21) is refused with exit 2 before any forecast is read."
        ),
    )
    sg.add_argument(
        "--out",
        type=Path,
        help=f"default {surrogate.SNAPSHOT}, or {entrants.SNAPSHOT} with --entrants",
    )
    sg.add_argument(
        "--entrants",
        action="store_true",
        help="M27: every ForecastBench entrant of C4's sets under the outcome, the 14-day "
        "price and a day-0 stand-in: pairs ordered alike, ranks, P100 to P105",
    )
    sg.add_argument(
        "--check", action="store_true", help="exit 1 if the committed file differs from a re-run"
    )
    sg.add_argument(
        "--ledger",
        type=Path,
        action="append",
        default=[],
        help="score two arms instead: one ledger holding both, or given twice, A's then B's",
    )
    sg.add_argument(
        "--arm",
        action="append",
        default=[],
        help="a tournament of --ledger (twice: A, then B; the difference is A - B)",
    )
    sg.add_argument(
        "--prices",
        type=Path,
        default=surrogate.PRICES_LEDGER,
        help=f"the later prices (default {surrogate.PRICES_LEDGER})",
    )
    sg.add_argument(
        "--outcome",
        action="store_true",
        help="with --ledger: every resolved question both arms forecast, on the outcome only "
        "(M27's port reading, P106)",
    )
    sg.add_argument(
        "--questions",
        type=Path,
        help="with --outcome: an open set's question file (<date>-llm.open.json)",
    )
    sg.add_argument(
        "--resolutions",
        type=Path,
        help="with --outcome: its resolution file (<date>_resolution_set.open.json)",
    )

    sr = sub.add_parser(
        "shadowread",
        help="M20: a shadow round read from outside (the ledger branch and the public runs "
        "list): ticks, chain spacing, coverage by day, causes, P70 to P72",
    )
    sr.add_argument("--round", required=True, dest="round_slug", help="e.g. minibench-2026-11-30")
    sr.add_argument(
        "--branch", type=Path, help="a copy of the ledger branch (default data/shadow/SLUG/branch)"
    )
    sr.add_argument(
        "--runs",
        type=Path,
        help="scripts/fetch_runs.py output (default data/shadow/SLUG/runs.json)",
    )
    sr.add_argument("--json", type=Path, dest="out", help="default data/shadow/SLUG.json")
    sr.add_argument(
        "--keep",
        type=Path,
        help="copy the inputs read to this directory first and read them from there "
        "(make shadow-read keeps them in data/shadow/SLUG)",
    )
    sr.add_argument(
        "--check",
        action="store_true",
        help="exit 1 if the committed snapshot differs from a re-read",
    )

    cal = sub.add_parser(
        "calibrate",
        help="Q4: raw against fixed extremizing, Platt and isotonic, fitted only on history "
        "that resolved before each question opened",
        description=(
            "Score M8's calibrators on corpus C4 (walk-forward and learning curve) and write "
            "the snapshot RESULTS.md renders from, with the reliability diagram beside it. "
            "Offline, free, deterministic."
        ),
    )
    cal.add_argument("--out", type=Path, default=q4.SNAPSHOT)
    cal.add_argument(
        "--check", action="store_true", help="exit 1 if the committed files differ from a re-run"
    )

    sa = sub.add_parser(
        "statarm",
        help="M12: the statistical arm and its blends on C4, with no model call",
        description=(
            "Score the model-free arm (price where readable, else the source's base rate) "
            "and the registered blends against Augur's raw forecast in M8's walk-forward "
            "harness on corpus C4, by source, and write the snapshot RESULTS.md renders "
            "from and the base rates the live arm uses. Offline, free, deterministic."
        ),
    )
    sa.add_argument("--out", type=Path, default=stateval.SNAPSHOT)
    sa.add_argument(
        "--coverage",
        choices=sorted(stateval.COVERAGE),
        metavar="ROUND",
        help="instead, run the series rule on a round's question list (posts read from the "
        "API with METACULUS_TOKEN, closes from the series source as of each question's "
        f"open) and write its coverage file; one of {', '.join(sorted(stateval.COVERAGE))}",
    )
    sa.add_argument(
        "--check", action="store_true", help="exit 1 if the committed files differ from a re-run"
    )

    dis = sub.add_parser(
        "q6",
        help="Q6: does disagreement among the fleet's forecasts predict its errors?",
        description=(
            "M9: AUROC of each disagreement measure for large errors, and shrink and skip "
            "policies against constant shrinkage and the source-aware calibrator, on draws "
            "already in the ledgers; then the pre-registered live half's counts. Offline, "
            "free, deterministic."
        ),
    )
    dis.add_argument("--out", type=Path, default=q6.SNAPSHOT)
    dis.add_argument(
        "--check",
        action="store_true",
        help="exit 1 if the committed snapshot differs from a re-run",
    )

    fbc = sub.add_parser(
        "fbcompare",
        help="M10, M15 and M18: Augur's arms beside ForecastBench's entrants on the same instances",
        description=(
            "M10: pair each ForecastBench entrant's published forecasts (the committed extract "
            "in data/forecastbench/forecast-sets) with Augur's arms C1, C2, O and C4 on the "
            "instances Augur scored, and read P30 to P33. M15: score the no-model arms on the "
            "dataset questions (data/forecastbench/dataset, the closes ledger) beside the "
            "baselines and named entries (data/forecastbench/forecast-sets-dataset), and read "
            "P52 to P57. M18: the day-of-year arms S, S' and K on the Meteo-France instances "
            "(the observations ledger), the 2026-10-11 and 2026-10-25 sets, and the "
            "confirmatory set as its outcomes appear in data/forecastbench/m18/later; P62 to "
            "P66. M21: arm T and the composite X on the corpus (seen), and the 1,349 pinned "
            "instances as their outcomes appear in data/forecastbench/m21/later (P73 to P76); "
            "refuses a manifest the pin does not reproduce. No model call; offline, free, "
            "deterministic."
        ),
    )
    fbc.add_argument("--out", type=Path, default=fbcompare.SNAPSHOT)
    fbc.add_argument(
        "--dataset-out",
        type=Path,
        default=fbdataset_eval.SNAPSHOT,
        help=f"M15's dataset row (default {fbdataset_eval.SNAPSHOT})",
    )
    fbc.add_argument(
        "--seasonal-out",
        type=Path,
        default=fbseason_eval.SNAPSHOT,
        help=f"M18's day-of-year rows (default {fbseason_eval.SNAPSHOT})",
    )
    fbc.add_argument(
        "--composite-out",
        type=Path,
        default=fbtemplate_eval.SNAPSHOT,
        help=f"M21's template rows (default {fbtemplate_eval.SNAPSHOT})",
    )
    fbc.add_argument(
        "--check",
        action="store_true",
        help="exit 1 if the committed snapshot differs from a re-run",
    )

    pin = sub.add_parser(
        "composite-pin",
        help="M21: check the pinned manifest of arm T and the composite X (or write it once)",
        description=(
            "Recompute M21's pinned forecasts (arm T, T0 and the composite X on the 1,349 "
            f"prospective instances) from the files committed before 2026-11-29 and check "
            f"{fbtemplate.MANIFEST}: its SHA-256 must be the one recorded in augur/fbtemplate.py "
            "and its forecasts must be what the pin computes; exit 2 if either is not. "
            "--write writes the manifest when none exists and never replaces one. No model call."
        ),
    )
    pin.add_argument("--write", action="store_true", help="write the manifest if none exists")

    standings.add_parser(sub)
    baseline.add_parser(sub)
    reader.add_parser(sub)
    readercmp.add_parser(sub)
    floor.add_parser(sub)

    led = sub.add_parser("ledger", help="inspect a ledger")
    led_sub = led.add_subparsers(dest="ledger_command", required=True)
    check = led_sub.add_parser("check", help="scan a ledger for leakage; exit 1 on a violation")
    check.add_argument("paths", type=Path, nargs="+")
    export = led_sub.add_parser(
        "export", help="write a ledger as JSONL, one row per line, byte-stable"
    )
    export.add_argument("db", type=Path)
    export.add_argument("out", type=Path)
    imp = led_sub.add_parser(
        "import",
        help="rebuild a ledger from JSONL exports (files or directories, e.g. the ledger branch)",
    )
    imp.add_argument("paths", type=Path, nargs="+")
    imp.add_argument("--out", type=Path, required=True, help="the SQLite ledger to write")
    return parser


def _shadow_held(shadow_ledger: Path | None, ledger_path: Path) -> frozenset[int] | None:
    """A shadow tick's held question ids, or ``None`` for an ordinary run."""
    if shadow_ledger is None:
        return None
    if shadow_ledger.resolve() == ledger_path.resolve():
        raise AugurError(
            "--shadow-ledger must not be the run's own ledger; write the run to a fresh "
            "file and pass the ledger rebuilt from the shadow exports"
        )
    held = shadow.held_questions(shadow_ledger)
    print(f"shadow tick: {len(held)} question(s) already held in {shadow_ledger}")
    return held


async def _forecast(args: argparse.Namespace, settings: Settings) -> int:
    clock = SystemClock()
    ledger_path: Path = args.ledger or settings.ledger_path
    max_questions = (
        args.max_questions if args.max_questions is not None else settings.max_questions_per_run
    )
    if args.submit and not settings.has_metaculus_token:
        raise MissingCredentialsError("--submit", ("METACULUS_TOKEN",))
    held = _shadow_held(args.shadow_ledger, ledger_path)
    stat_on = args.stat_arm if args.stat_arm is not None else held is not None
    if stat_on and args.submit:
        raise AugurError(
            "--stat-arm runs only on unposted runs (shadow ticks and dry runs): nothing it "
            "writes may delay a submission; drop --stat-arm or --submit"
        )
    async with default_http_client() as http:
        # A replay must not depend on the network, prices included.
        catalog = load_snapshot() if settings.is_replay else await fetch_catalog(http, clock.now())
        router = build_router(settings, http, catalog, clock)
        probe_providers = None
        if settings.probe and not args.no_probe and not settings.is_replay:
            probe_providers = build_providers(
                settings, http, max_retries=0, record=False, timeout=PROBE_TIMEOUT_S
            )
        searchers: list[Searcher] = [WikipediaSearcher(http, clock)]
        if settings.has_asknews and not args.no_asknews:
            searchers.append(AskNewsSearcher.from_settings(settings, http, clock))
        else:
            log.info("asknews skipped", reason="no ASKNEWS_CLIENT_ID/ASKNEWS_CLIENT_SECRET")
        client = (
            MetaculusClient.from_settings(settings, http) if settings.has_metaculus_token else None
        )
        if args.markets and not settings.is_replay:
            searchers.append(MarketsSearcher(http, clock, metaculus=client))
        if client is None:
            print("METACULUS_TOKEN is not set: dry run on the committed sample questions.")
        stat_arm = (
            LiveStatArm(
                rates=load_base_rates(),
                fetcher=None if settings.is_replay else SeriesFetcher(http, clock),
            )
            if stat_on
            else None
        )
        with Ledger.open(ledger_path, clock) as ledger:
            run = ForecastRun(
                settings=settings,
                clock=clock,
                ledger=ledger,
                router=router,
                searchers=searchers,
                client=client,
                out=sys.stdout,
                probe_providers=probe_providers,
                blend_exact_price=bool(args.markets and args.blend),
                calibrator=livecal.load_live() if args.calibrate else None,
                stat_arm=stat_arm,
            )
            try:
                report = await run.run(
                    args.tournament,
                    submit=args.submit,
                    samples=args.samples,
                    max_questions=max_questions,
                    reforecast=args.reforecast,
                    shadow=held,
                )
            finally:
                await router.aclose()
        print(f"ledger: {ledger_path} (run {report.run_id})")
        if args.coverage is not None:
            args.coverage.parent.mkdir(parents=True, exist_ok=True)
            args.coverage.write_text(
                json.dumps(report.coverage(), indent=1, sort_keys=True) + "\n", encoding="utf-8"
            )
        return 1 if report.count("failed") else 0


def _routes(
    args: argparse.Namespace, settings: Settings
) -> tuple[list[Route], dict[Route, list[str]]]:
    routes: list[Route] = []
    roles: dict[Route, list[str]] = {}
    if getattr(args, "route", None):
        endpoints = settings.endpoints or endpoints_from_env({})
        for text in args.route:
            route = parse_route(text, endpoints)
            routes.append(route)
            roles[route] = ["probe"]
        return routes, roles
    chains = settings.chains()
    order: tuple[Role, ...] = ("forecast", "research")
    for role in order:
        for route in chains[role]:
            if route not in routes:
                routes.append(route)
            roles.setdefault(route, []).append(role)
    return routes, roles


async def _models(args: argparse.Namespace, settings: Settings) -> int:
    clock = SystemClock()
    if settings.is_replay:
        raise ConfigError("AUGUR_PROVIDER=replay has no live models to list or probe")
    async with default_http_client() as http:
        catalog = await fetch_catalog(http, clock.now())
        if args.models_command == "snapshot":
            if catalog.origin != "live":
                raise AugurError("OpenRouter's model list could not be fetched; nothing written")
            args.out.write_text(snapshot_text(catalog), encoding="utf-8")
            print(f"wrote {len(catalog.entries)} models to {args.out}")
            return 0
        routes, roles = _routes(args, settings)
        print(
            f"model list: {catalog.origin}, {len(catalog.entries)} models, "
            f"fetched {catalog.fetched_at:%Y-%m-%d %H:%M} UTC; floor tier {FRONTIER_TIER_NAME}"
        )
        if args.models_command == "list":
            for route in routes:
                price = price_for(route, catalog)
                listed, basis = release_bound(route, catalog)
                print(
                    f"  {route.key:<48} "
                    + f"effort {route.reasoning_effort or '-':<7} "
                    + (
                        f"${price.usd_per_million_input:g}/${price.usd_per_million_output:g} per M"
                        if price
                        else "unpriced (not called)"
                    )
                    + f"  listed {listed or '?'} ({basis})"
                    + f"  {'frontier' if in_frontier_tier(route) else 'below tier'}"
                    + f"  [{'+'.join(roles[route])}]"
                )
            return 0
        providers = build_providers(
            settings.model_copy(
                update={
                    "forecast_models": ",".join(r.key for r in routes),
                    "research_models": None,
                }
            ),
            http,
            max_retries=0,
            record=False,
            timeout=PROBE_TIMEOUT_S,
        )
        for endpoint in {r.endpoint.name: r.endpoint for r in routes}.values():
            key = settings.keys.get(endpoint.key_env) if endpoint.key_env else None
            status = await openrouter_key_status(http, endpoint, key)
            if status is not None:
                print(f"{endpoint.name} key: {json.dumps(status, sort_keys=True)}")
        results = await probe_routes(routes, roles, providers, catalog)
        ledger_path: Path = args.ledger or settings.ledger_path
        session = new_session_id()
        with Ledger.open(ledger_path, clock) as ledger:
            record_probes(ledger, results, session, None)
            print(format_probe(results))
            cap = min(max(args.burst, 0), 60)
            for r in results:
                if not cap or not r.answers or r.route.endpoint.is_local:
                    continue
                if (
                    r.price is None
                    or r.price.usd_per_million_input
                    or r.price.usd_per_million_output
                ):
                    print(f"  burst skipped for {r.route.key}: not free")
                    continue
                key = (
                    settings.keys.get(r.route.endpoint.key_env)
                    if r.route.endpoint.key_env
                    else None
                )
                unthrottled = OpenAICompatProvider(
                    http,
                    r.route.endpoint,
                    key,
                    limiter=RateLimiter(1000, burst=1000, max_concurrent=1),
                    max_retries=0,
                )
                started = clock.now()
                limit = await measure_limit(r.route, unthrottled, catalog, cap)
                record_limit(ledger, limit, session, started)
                rpm = limit.requests_per_minute
                refusal = (
                    f"refused at request {limit.first_refusal_at} "
                    f"(HTTP {limit.refusal_status}, {limit.refusal_kind}, "
                    f"retry after {limit.refusal_retry_after}s)"
                    if limit.first_refusal_at
                    else f"no refusal in {limit.sent}"
                )
                print(
                    f"  burst {r.route.key}: {limit.ok}/{limit.sent} accepted in "
                    f"{limit.seconds:.1f} s ({rpm:.0f}/min); {refusal}"
                    if rpm is not None
                    else f"  burst {r.route.key}: {refusal}"
                )
                if limit.limit_headers:
                    print(f"    headers: {limit.limit_headers}")
        print(f"ledger: {ledger_path} (session {session})")
        answering = [r for r in results if r.answers and "forecast" in r.roles]
        return 0 if answering or args.route else 1


async def _backtest_prices(args: argparse.Namespace, settings: Settings) -> int:
    report = load_set(args.questions, args.resolutions, released=date.min)
    print("\n".join(report.lines()))
    clock = SystemClock()
    async with default_http_client() as http:
        metaculus = MetaculusClient.from_settings(settings, http)
        searcher = MarketsSearcher(http, clock, metaculus=metaculus)
        with Ledger.open(args.ledger, clock) as ledger:
            result = await record_prices(
                questions=report.kept,
                tournament=f"forecastbench:{report.question_set}",
                searcher=searcher,
                ledger=ledger,
                code_version=code_version(),
                at_days=args.at_days,
            )
    print(f"ledger: {args.ledger} {result.line()}")
    return 0


async def _backtest_dataset_closes(args: argparse.Namespace) -> int:
    loaded = fbdataset.load(Path.cwd())
    held = fbdataset.recorded_ids(args.ledger)
    todo = [q for q in fbdataset.yfinance_questions(loaded) if q.question_id not in held]
    print(f"{len(todo)} yfinance questions to fetch ({len(held)} already in {args.ledger})")
    clock = SystemClock()
    async with default_http_client() as http:
        fetcher = SeriesFetcher(http, clock)
        with Ledger.open(args.ledger, clock) as ledger:
            report = await fbdataset.record_closes(
                questions=todo, fetcher=fetcher, ledger=ledger, code_version=code_version()
            )
    print(f"ledger: {args.ledger} {report.line()}")
    return 0


async def _backtest_dbnomics_series(args: argparse.Namespace) -> int:
    root = Path.cwd()
    loaded = fbdataset.load(root)
    manifest = fbseason.load_manifest(root)
    held = fbseason.recorded_ids(args.ledger)
    every = fbseason.wanted(loaded.questions, manifest, fbdataset.CORPUS_SETS)
    todo = [(q, d) for q, d in every if q.question_id not in held]
    print(
        f"{len(todo)} Meteo-France questions to record ({len(every) - len(todo)} already in "
        f"{args.ledger})"
    )
    if not todo:
        return 0
    clock = SystemClock()
    async with default_http_client() as http:
        fetcher = DBnomicsFetcher(http, clock)
        with Ledger.open(args.ledger, clock) as ledger:
            report = await fbseason.record_observations(
                todo=todo, fetcher=fetcher, ledger=ledger, code_version=code_version()
            )
    print(f"ledger: {args.ledger} {report.line()}")
    return 0


async def _backtest(args: argparse.Namespace, settings: Settings) -> int:
    if args.backtest_command == "dataset-closes":
        return await _backtest_dataset_closes(args)
    if args.backtest_command == "dbnomics-series":
        return await _backtest_dbnomics_series(args)
    if args.backtest_command == "prices":
        return await _backtest_prices(args, settings)
    if args.backtest_command == "gkg-index":
        start, end = parse_iso(args.start), parse_iso(args.end)
        async with default_http_client() as http:
            built = await build_index(http, start, end, args.out)
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        args.manifest.write_text(
            json.dumps(built.manifest(start, end), indent=1, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(
            f"{built.files} GKG files, {len(built.missing)} missing from the master list, "
            f"{built.articles} articles with a title; wrote {args.out} and {args.manifest}"
        )
        return 0
    researching = args.plan_out is not None or args.retrieval != "none"
    if researching and (args.research_from is not None or args.first_member):
        raise ConfigError(
            "--research-from and --first-member reuse recorded research; "
            "do not combine them with --retrieval or --plan-out"
        )
    if args.passes != 1 and args.retrieval == "none":
        raise ConfigError(
            "--passes 2 needs --retrieval open or now: there is no research to deepen"
        )
    if args.sample is not None and args.seeded_sample is not None:
        raise ConfigError("--sample and --seeded-sample are two samples; pass one")
    if args.briefs != 1 and args.retrieval != "open":
        raise ConfigError("--briefs K needs --retrieval open: each brief is a research pass")
    if args.briefs > 1 and settings.forecasters != args.briefs:
        raise ConfigError(
            f"--briefs {args.briefs} draws one member on each brief, so AUGUR_FORECASTERS "
            f"must be {args.briefs} (it is {settings.forecasters})"
        )
    if settings.is_replay:
        raise ConfigError("a backtest needs a live model; set AUGUR_PROVIDER or the chains")
    answering = settings.chains()["forecast"][0]
    released, _ = release_bound(answering, load_snapshot())
    if released is None:
        raise ConfigError(
            f"{answering.key} has no known release date, so a backtest cannot rule out that "
            "it remembers the outcomes; use a model with one (augur models list)"
        )
    ledger_path: Path = args.ledger or settings.ledger_path
    if args.resolutions is None:
        return await _backtest_open(args, settings, released, ledger_path)
    report = load_set(args.questions, args.resolutions, released=released, limit=args.limit)
    print("\n".join(report.lines()))
    questions = _sampled(args, report.kept)
    clock = PinnedClock(SystemClock().now())
    tournament = f"forecastbench:{report.question_set}"
    research = None
    extra: dict[str, object] = {}
    if args.plan_out is not None or args.retrieval != "none":
        if args.prices is not None:
            raise ConfigError("--prices is its own arm; do not combine it with --retrieval")
        return await _backtest_research(args, settings, questions, tournament, ledger_path)
    if args.research_from is not None:
        if args.prices is not None:
            raise ConfigError("--research-from and --prices are separate arms")
        arm = f"{tournament}+{args.research_arm}"
        recorded = recorded_research(args.research_from, arm)
        print(f"{len(recorded)} recorded brief(s) of {arm} in {args.research_from}")
        research = research_from(recorded)
        extra = {"retrieval": f"recorded: {arm}", "research_ledger": str(args.research_from)}
        tournament = arm + (f"+{args.label}" if args.label else "+redraw")
    elif args.prices is not None:
        prices = recorded_prices(args.prices, tournament)
        print(f"{len(prices)} recorded prices in {args.prices}")
        research = price_research(prices)
        extra = {"retrieval": "recorded market price", "prices_ledger": str(args.prices)}
        tournament += WITH_PRICES_SUFFIX
    async with default_http_client() as http:
        # Rate-limit cool-downs run on the wall clock: a pinned clock never
        # reaches the end of a cool-down, so one 429 would fail every later question.
        router = build_router(settings, http, load_snapshot(), SystemClock())
        with Ledger.open(ledger_path, clock) as ledger:
            try:
                result = await run_forecastbench(
                    questions=questions,
                    tournament=tournament,
                    settings=settings,
                    router=router,
                    ledger=ledger,
                    clock=clock,
                    code_version=code_version(),
                    research_for=research,
                    extra_settings=extra,
                    first_member=args.first_member,
                )
            finally:
                await router.aclose()
    print(
        f"ledger: {ledger_path} (run {result.run_id}): {result.forecast} forecast, "
        f"{result.resumed} done earlier, {result.skipped} skipped, {result.failed} failed"
    )
    return 1 if result.failed else 0


def _sampled[Q: FBMarketQuestion](args: argparse.Namespace, kept: list[Q]) -> list[Q]:
    """``--seeded-sample`` (M27's registered sample) or ``--sample`` (the first N by id)."""
    if args.seeded_sample is not None:
        questions = seeded_sample(kept, args.seeded_sample)
        print(
            f"  sample  {len(questions):>4} (seeded: {args.seeded_sample} of the Polymarket "
            "and Manifold questions, random.Random(20261119))"
        )
        return questions
    questions = sample(kept, args.sample)
    if args.sample is not None:
        print(f"  sample  {len(questions):>4} (first {args.sample} by question id)")
    return questions


async def _backtest_open(
    args: argparse.Namespace, settings: Settings, released: date, ledger_path: Path
) -> int:
    """M16: forecast a set whose resolutions are not published yet.

    With no retrieval (M16), or M27's ports: ``--retrieval open`` (one brief, or
    ``--briefs K``), every source as of the question's freeze instant through the
    leakage gate, in a backtest run. Nothing that needs a recorded or leaky arm runs here.
    """
    if (
        args.retrieval == "now"
        or args.plan_out is not None
        or args.research_from is not None
        or args.prices is not None
        or args.add_to is not None
        or args.loop
        or args.passes != 1
    ):
        raise ConfigError(
            "without --resolutions only the no-retrieval arm and --retrieval open (one pass, "
            "or --briefs K) run on an open set; drop --retrieval now, --plan-out, "
            "--research-from, --prices, --add-to, --loop and --passes 2, or pass the "
            "resolution set"
        )
    report = load_open_set(args.questions, released=released)
    print("\n".join(report.lines()))
    questions = _sampled(args, report.kept)
    if args.limit is not None:
        questions = questions[: args.limit]
    tournament = f"forecastbench:{report.question_set}"
    if args.retrieval == "open":
        return await _backtest_research(
            args,
            settings,
            questions,
            tournament,
            ledger_path,
            extra={"resolutions": "not published when forecast"},
        )
    clock = PinnedClock(SystemClock().now())
    async with default_http_client() as http:
        router = build_router(settings, http, load_snapshot(), SystemClock())
        with Ledger.open(ledger_path, clock) as ledger:
            try:
                result = await run_forecastbench(
                    questions=questions,
                    tournament=tournament,
                    settings=settings,
                    router=router,
                    ledger=ledger,
                    clock=clock,
                    code_version=code_version(),
                    extra_settings={"resolutions": "not published when forecast"},
                    first_member=args.first_member,
                )
            finally:
                await router.aclose()
    print(
        f"ledger: {ledger_path} (run {result.run_id}): {result.forecast} forecast, "
        f"{result.resumed} done earlier, {result.skipped} skipped, {result.failed} failed"
    )
    return 1 if result.failed else 0


def _gkg_index(path: Path, queries: dict[int, list[str]] | None) -> GkgIndex | None:
    """The local GKG index, if built, holding only words the planned queries can ask for."""
    if not path.exists() or not queries:
        return None
    vocabulary = {
        w.lower()
        for qs in queries.values()
        for q in qs
        for w in (gdelt_query(q) or "").split()
        if ":" not in w
    }
    index = GkgIndex.load(path, vocabulary)
    print(f"GKG index {path}: loaded for {len(vocabulary)} query words")
    return index


def _backtest_searchers(
    names: str,
    http: httpx.AsyncClient,
    gdelt_cache: Path = GDELT_CACHE,
    gkg: GkgIndex | None = None,
) -> list[Searcher]:
    # Searchers stamp ``retrieved_at`` with the real time; ``as_of`` is the cutoff.
    clock = SystemClock()
    found: list[Searcher] = []
    for name in (n.strip() for n in names.split(",") if n.strip()):
        if name == "wikipedia":
            found.append(WikipediaSearcher(http, clock))
        elif name == "wayback":
            found.append(WaybackSearcher(http, clock))
        elif name == "gdelt":
            found.append(
                GdeltSearcher(
                    http,
                    clock,
                    WaybackSearcher(http, clock),
                    cache=ResponseCache(gdelt_cache),
                    index=gkg,
                )
            )
        else:
            raise ConfigError(
                f"unknown backtest searcher {name!r}; use wikipedia, wayback and/or gdelt "
                "(AskNews and markets cannot prove dates for a backtest here)"
            )
    return found


async def _backtest_research(
    args: argparse.Namespace,
    settings: Settings,
    questions: Sequence[FBMarketQuestion],
    tournament: str,
    ledger_path: Path,
    extra: dict[str, object] | None = None,
) -> int:
    """Q2's arms and the research loop: plan, or research as of open or now, then forecast."""
    queries: dict[int, list[str]] | None = None
    if args.queries is not None:
        queries = read_queries(args.queries)
        missing = [q for q in questions if q.question_id not in queries]
        print(f"{len(queries)} planned question(s) in {args.queries}; {len(missing)} unplanned")
    base: dict[int, list[Source]] | None = None
    if args.add_to is not None:
        if args.retrieval != "open" or args.loop or args.passes != 1 or queries is None:
            raise ConfigError(
                "--add-to is M13's arm G: one pass as of open with --queries, nothing else"
            )
        arm = f"{tournament}+onepass-asof-open"
        recorded = recorded_research(args.add_to, arm)
        base = {qid: list(r.research.sources) for qid, r in recorded.items()}
        missing_base = [q.question_id for q in questions if q.question_id not in base]
        if missing_base:
            raise ConfigError(
                f"{len(missing_base)} question(s) have no recorded research of {arm} in "
                f"{args.add_to}; arm G adds to O's evidence and cannot start without it"
            )
        print(f"{len(base)} recorded research(es) of {arm} in {args.add_to}")
    clock = PinnedClock(SystemClock().now())
    async with default_http_client() as http:
        router = build_router(settings, http, load_snapshot(), SystemClock())
        try:
            with Ledger.open(ledger_path, clock) as ledger:
                if args.plan_out is not None:
                    planned = await plan_queries(
                        questions=questions,
                        tournament=tournament + PLAN_SUFFIX,
                        settings=settings,
                        router=router,
                        ledger=ledger,
                        clock=clock,
                        code_version=code_version(),
                    )
                    write_queries(args.plan_out, planned)
                    print(f"planned {len(planned)} question(s); wrote {args.plan_out}")
                    return 0
                retrieval = Retrieval(
                    searchers=_backtest_searchers(
                        args.searchers,
                        http,
                        args.gdelt_cache,
                        _gkg_index(GKG_INDEX, queries) if "gdelt" in args.searchers else None,
                    ),
                    as_of="now" if args.retrieval == "now" else "open",
                    queries=queries,
                    loop_steps=args.loop,
                    passes=args.passes,
                    base=base,
                    per_query=1 if base is not None else 2,
                    briefs=args.briefs,
                )
                result = await run_forecastbench(
                    questions=questions,
                    tournament=tournament + "+" + retrieval.label(),
                    settings=settings,
                    router=router,
                    ledger=ledger,
                    clock=clock,
                    code_version=code_version(),
                    retrieval=retrieval,
                    wall_clock=SystemClock(),
                    extra_settings={"queries_file": str(args.queries) if args.queries else None}
                    | (extra or {}),
                )
        finally:
            await router.aclose()
    print(
        f"ledger: {ledger_path} (run {result.run_id}): {result.forecast} forecast, "
        f"{result.resumed} done earlier, {result.skipped} skipped, {result.failed} failed"
    )
    return 1 if result.failed else 0


async def _judge(args: argparse.Namespace, settings: Settings) -> int:
    report = load_set(args.questions, args.resolutions, released=date.min)
    clock = SystemClock()
    async with default_http_client() as http:
        router = build_router(settings, http, load_snapshot(), clock)
        try:
            with Ledger.open(args.ledger, clock) as ledger:
                result = await judge_arm(
                    ledger=ledger,
                    tournament=args.tournament,
                    questions=report.kept,
                    settings=settings,
                    router=router,
                    clock=clock,
                    code_version=code_version(),
                )
        finally:
            await router.aclose()
    print(
        f"judge run {result.run_id}: {result.judged} judged, {result.resumed} done earlier, "
        f"{len(result.failed)} failed of {result.questions}"
    )
    for line in result.failed:
        print(f"  failed: {line}")
    return 1 if result.failed else 0


async def _resolve(args: argparse.Namespace, settings: Settings) -> int:
    clock = SystemClock()
    ledger_path: Path = args.ledger or settings.ledger_path
    if args.skeleton:
        return await _skeleton(args, ledger_path, clock)
    if not ledger_path.exists():  # noqa: ASYNC240 - one stat before any I/O starts
        raise AugurError(f"no ledger at {ledger_path}")
    with Ledger.open(ledger_path, clock) as ledger:
        if args.manual:
            post, value = args.manual
            status, recorded = resolve_manual(
                ledger, post_id=int(post), value=value, evidence=args.evidence
            )
            print(f"post {post}: {status} {recorded or ''}".rstrip())
            return 0
        if args.manual_file is not None:
            snapshot = standings.load_snapshot(args.standings)
            if args.round_slug:
                standings.check_round(snapshot, args.round_slug, args.standings)
            filed = resolve_manual_file(
                ledger, args.manual_file, [q.post_id for q in snapshot.questions]
            )
            for m in filed.written:
                print(f"post {m.post_id}: {m.status} {m.value or ''}".rstrip())
            print(filed.line(args.manual_file))
            return 0
        if args.forecastbench is not None:
            report = resolve_forecastbench(ledger, args.forecastbench)
            print(report.line())
            return 0
        if not settings.has_metaculus_token:
            raise MissingCredentialsError("augur resolve", ("METACULUS_TOKEN",))
        async with default_http_client() as http:
            client = MetaculusClient.from_settings(settings, http)
            report = await resolve_metaculus(ledger, client)
        print(report.line())
        return 1 if report.failed else 0


def _score(args: argparse.Namespace) -> int:
    for path in args.ledgers:
        if not path.exists():
            raise AugurError(f"no ledger at {path}")
    loaded = scorecard.load(args.ledgers, modes=args.mode)
    for problem in loaded.unscorable:
        print(f"not scored: {problem}")
    if not loaded.scored:
        print(
            f"nothing to score: {loaded.unresolved} forecast questions have no resolution and "
            f"{loaded.annulled} were annulled (run augur resolve first)"
        )
        return 1
    summary = scorecard.summarise(loaded.scored, cluster=args.cluster, resamples=args.resamples)
    print(scorecard.format_summary(summary, loaded))
    return 0


def _shadowread(args: argparse.Namespace) -> int:
    slug: str = args.round_slug
    home = shadowread.SNAPSHOT_DIR / slug
    branch: Path = args.branch or home / "branch"
    runs: Path = args.runs or home / "runs.json"
    out: Path = args.out or shadowread.SNAPSHOT_DIR / f"{slug}.json"
    body, standings_path = shadowread.read(slug, branch, runs)
    if args.keep is not None and not args.check:
        branch, runs = shadowread.keep_inputs(branch, runs, standings_path, args.keep)
        body, _ = shadowread.read(slug, branch, runs)
    text = shadowread.dumps(body)
    if args.check:
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            print(f"{out} differs from a re-read of {branch} and {runs}; run augur shadowread")
            return 1
        print(f"{out} matches a re-read of its committed inputs")
        return 0
    print("\n".join(shadowread.lines(body)))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


def _surrogate(args: argparse.Namespace) -> int:
    today = SystemClock().now().date()
    if args.entrants:
        if args.ledger or args.arm:
            raise ConfigError("--entrants reads C4's sets and M10's extract; drop --ledger, --arm")
        surrogate.guard([args.prices, Path(fbcompare.SETS_DIR)], today)
        if Path(args.prices) != Path(surrogate.PRICES_LEDGER):
            raise ConfigError(
                f"--entrants reads M23's prices ({surrogate.PRICES_LEDGER}) only; drop --prices"
            )
        snap = entrants.snapshot(Path.cwd())
        print(entrants.summary(snap))
        return _write_or_check(entrants.dumps(snap), args.out or entrants.SNAPSHOT, args.check)
    if args.ledger:
        if len(args.arm) != 2:
            raise ConfigError("--ledger needs two --arm tournaments: A, then B")
        if args.outcome:
            print(
                surrogate.dumps(
                    surrogate.outcome_pair(
                        Path.cwd(),
                        args.ledger,
                        args.arm[0],
                        args.arm[1],
                        today=today,
                        sets=_open_set_files(args),
                    )
                ),
                end="",
            )
            return 0
        result = surrogate.ledger_pair(
            Path.cwd(), args.ledger, args.arm[0], args.arm[1], prices_path=args.prices, today=today
        )
        print(surrogate.dumps(result), end="")
        return 0
    if args.arm:
        raise ConfigError("--arm needs --ledger")
    surrogate.guard([args.prices], today)
    text = surrogate.dumps(surrogate.snapshot(Path.cwd()))
    return _write_or_check(text, args.out or surrogate.SNAPSHOT, args.check)


def _open_set_files(args: argparse.Namespace) -> tuple[Path, Path] | None:
    if (args.questions is None) != (args.resolutions is None):
        raise ConfigError("--questions and --resolutions go together")
    if args.questions is None:
        return None
    return (args.questions, args.resolutions)


def _write_or_check(text: str, out: Path, check: bool) -> int:
    if check:
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            print(f"{out} differs from a fresh run; run augur surrogate")
            return 1
        print(f"{out} matches a fresh run")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


def _earlyread(args: argparse.Namespace) -> int:
    text = earlyread.dumps(earlyread.snapshot(Path.cwd()))
    out: Path = args.out
    if args.check:
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            print(f"{out} differs from a fresh run; run augur earlyread")
            return 1
        print(f"{out} matches a fresh run")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


def _rereads(args: argparse.Namespace) -> int:
    text = rereads.snapshot_text(rereads.snapshot())
    out: Path = args.out
    if args.check:
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            print(f"{out} differs from a fresh simulation; run augur rereads")
            return 1
        print(f"{out} matches a fresh simulation")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


def _power(args: argparse.Namespace) -> int:
    snap = report.power_snapshot(Path.cwd())
    if snap is None:
        raise AugurError("the M7 arms' ledgers are not all in data/ledgers; run them first")
    text = json.dumps(snap, indent=1) + "\n"
    out: Path = args.out
    if args.check:
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            print(f"{out} differs from a fresh simulation; run augur power")
            return 1
        print(f"{out} matches a fresh simulation")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


def _q6(args: argparse.Namespace) -> int:
    snap = q6.snapshot(Path.cwd(), SystemClock().now().date())
    text = json.dumps(snap, indent=1, sort_keys=True) + "\n"
    out: Path = args.out
    if args.check:
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            print(f"{out} differs from a fresh run; run augur q6")
            return 1
        print(f"{out} matches a fresh run")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


def _fbcompare(args: argparse.Namespace) -> int:
    root = Path.cwd()
    files: dict[Path, str] = {
        args.out: fbcompare.dumps(fbcompare.snapshot(root)),
        args.dataset_out: fbdataset_eval.dumps(fbdataset_eval.snapshot(root)),
        args.seasonal_out: fbseason_eval.dumps(fbseason_eval.snapshot(root)),
        args.composite_out: fbtemplate_eval.dumps(fbtemplate_eval.snapshot(root)),
    }
    if args.check:
        stale = [p for p, t in files.items() if not p.exists() or p.read_text("utf-8") != t]
        for p in stale:
            print(f"{p} differs from a fresh run; run augur fbcompare")
        for p in files:
            if p not in stale:
                print(f"{p} matches a fresh run")
        return 1 if stale else 0
    for p, text in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"wrote {p}")
    return 0


def _composite_pin(args: argparse.Namespace) -> int:
    root = Path.cwd()
    if args.write:
        digest = fbtemplate.write(root)
        print(f"wrote {fbtemplate.MANIFEST} (SHA-256 {digest}); record it as MANIFEST_SHA256")
        return 0
    doc = fbtemplate.verify(root)
    print(
        f"{fbtemplate.MANIFEST}: SHA-256 {fbtemplate.MANIFEST_SHA256} as pinned; "
        f"{len(doc['instances'])} forecasts recomputed from the committed inputs, all equal"
    )
    return 0


async def _statarm_coverage(label: str, settings: Settings) -> int:
    if not settings.has_metaculus_token:
        raise MissingCredentialsError("augur statarm --coverage", ("METACULUS_TOKEN",))
    snap_path, out = stateval.COVERAGE[label]
    snap = standings.load_snapshot(snap_path)
    async with default_http_client() as http:
        client = MetaculusClient.from_settings(settings, http)
        data = await stateval.round_coverage(snap, client, SeriesFetcher(http, SystemClock()))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(stateval.dumps(data), encoding="utf-8")
    print(
        f"{label}: {data['questions']} questions, {data['numeric_or_discrete']} numeric or "
        f"discrete, the series rule reaches {data['reached']} and forecasts {data['forecast']}"
    )
    for row in data["rows"]:
        if "query" in row:
            print(f"  {row['post_id']} {row['query']}: {row['outcome']}")
    print(f"wrote {out}")
    return 0


def _statarm(args: argparse.Namespace, settings: Settings) -> int:
    if args.coverage:
        return asyncio.run(_statarm_coverage(args.coverage, settings))
    written = stateval.files(Path.cwd(), args.out)
    if args.check:
        stale = [p for p, text in written.items() if not p.exists() or p.read_text("utf-8") != text]
        for p in stale:
            print(f"{p} differs from a fresh run; run augur statarm")
        for snap_path, cov in stateval.COVERAGE.values():
            if cov.exists():
                problems = stateval.check_coverage(cov, standings.load_snapshot(snap_path))
                stale += [cov] if problems else []
                for line in problems:
                    print(line)
        if not stale:
            print(f"{args.out} and the live base rates match a fresh run")
        return 1 if stale else 0
    for p, text in written.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"wrote {p}")
    return 0


def _calibrate(args: argparse.Namespace) -> int:
    out: Path = args.out
    snap = q4.snapshot(Path.cwd())
    files = {
        out: json.dumps(snap, indent=1, sort_keys=True) + "\n",
        out.with_suffix(".svg"): diagram.reliability_svg(snap),
        livecal.LIVE_PATH: json.dumps(
            q4.live_calibrator(Path.cwd(), snap), indent=1, sort_keys=True
        )
        + "\n",
    }
    if args.check:
        stale = [p for p, text in files.items() if not p.exists() or p.read_text("utf-8") != text]
        for p in stale:
            print(f"{p} differs from a fresh run; run augur calibrate")
        if not stale:
            print(f"{out}, its diagram and the live calibrator match a fresh run")
        return 1 if stale else 0
    out.parent.mkdir(parents=True, exist_ok=True)
    for p, text in files.items():
        p.write_text(text, encoding="utf-8")
        print(f"wrote {p}")
    return 0


def _report(args: argparse.Namespace) -> int:
    path: Path = args.path
    if not path.exists():
        raise AugurError(f"no {path}; run from the repository root or pass --path")
    root = path.resolve().parent
    if args.check:
        stale = report.check(path, root)
        if stale:
            print(f"{path} is stale in: {', '.join(stale)}; run augur report")
            return 1
        print(f"{path} matches a fresh render")
        return 0
    text = path.read_text(encoding="utf-8")
    fresh = report.render(text, root)
    if fresh != text:
        path.write_text(fresh, encoding="utf-8")
    print(f"{path}: {'re-rendered' if fresh != text else 'already current'}")
    return 0


def _ledger_check(paths: Sequence[Path]) -> int:
    bad = 0
    for path in paths:
        if not path.exists():
            raise AugurError(f"no ledger at {path}")
        violations = scan_ledger(path)
        print(f"{path}: {len(violations)} violation(s)")
        for v in violations:
            print(f"  {v.kind} run={v.run_id} question={v.question_id}: {v.detail}")
        bad += len(violations)
    return 1 if bad else 0


async def _skeleton(args: argparse.Namespace, ledger_path: Path, clock: Clock) -> int:
    from augur import skeleton
    from augur.anchor import load_registry
    from augur.anchorfetch import AnchorFetcher

    snapshot = standings.load_snapshot(args.standings)
    if args.round_slug:
        standings.check_round(snapshot, args.round_slug, args.standings)
    out: Path = args.out
    kept: dict[int, skeleton.Line] = {}
    if out.exists():  # noqa: ASYNC240 - one stat before any I/O starts
        kept = {line.post_id: line for line in skeleton.read_skeleton(out)}
    registry = load_registry()
    print(f"skeleton of {skeleton.round_label(snapshot)} from {ledger_path}")
    if args.offline:
        lines, forecast = await skeleton.build(
            snapshot, [ledger_path], registry, None, kept=kept, progress=print
        )
    else:
        async with default_http_client() as http:
            reader = AnchorFetcher(http, clock)
            lines, forecast = await skeleton.build(
                snapshot, [ledger_path], registry, reader, kept=kept, progress=print
            )
    skeleton.write_skeleton(out, lines)
    print(f"{out}: {skeleton.count(lines, forecast).line()}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "resolve":
        needs_round = args.manual_file is not None or args.skeleton
        if needs_round != (args.standings is not None):
            parser.error("augur resolve: --standings goes with --manual-file or --skeleton")
        if args.skeleton != (args.out is not None):
            parser.error("augur resolve: --skeleton and --out go together")
        if args.round_slug and not needs_round:
            parser.error("augur resolve: --round checks the --standings snapshot")
        if args.offline and not args.skeleton:
            parser.error("augur resolve: --offline applies to --skeleton")
    try:
        settings = Settings.from_env(os.environ)
        configure_logging(settings.log_level)
        if args.command == "forecast":
            return asyncio.run(_forecast(args, settings))
        if args.command == "standings":
            return asyncio.run(standings.main(args, settings))
        if args.command == "models":
            return asyncio.run(_models(args, settings))
        if args.command == "backtest":
            return asyncio.run(_backtest(args, settings))
        if args.command == "judge":
            return asyncio.run(_judge(args, settings))
        if args.command == "baseline":
            return asyncio.run(baseline.main(args, settings))
        if args.command == "readers":
            return readercmp.main(args)
        if args.command == "reader":
            return asyncio.run(reader.main(args, settings))
        if args.command == "floor":
            return floor.main(args)
        if args.command == "resolve":
            return asyncio.run(_resolve(args, settings))
        if args.command == "score":
            return _score(args)
        if args.command == "report":
            return _report(args)
        if args.command == "power":
            return _power(args)
        if args.command == "rereads":
            return _rereads(args)
        if args.command == "earlyread":
            return _earlyread(args)
        if args.command == "surrogate":
            return _surrogate(args)
        if args.command == "anchor":
            return asyncio.run(anchorcmd.main(args, settings))
        if args.command == "shadowread":
            return _shadowread(args)
        if args.command == "calibrate":
            return _calibrate(args)
        if args.command == "statarm":
            return _statarm(args, settings)
        if args.command == "q6":
            return _q6(args)
        if args.command == "fbcompare":
            return _fbcompare(args)
        if args.command == "fbsubmit":
            return asyncio.run(fbsubmitcmd.main(args, settings))
        if args.command == "composite-pin":
            return _composite_pin(args)
        if args.ledger_command == "import":
            result = import_exports(args.paths, args.out, SystemClock())
            dupes = sum(result.duplicates.values())
            print(
                f"{args.out}: {result.total} rows from {result.files} exports "
                f"({dupes} already present)"
            )
            return 0
        if args.ledger_command == "export":
            if not args.db.exists():
                raise AugurError(f"no ledger at {args.db}")
            counts = export_jsonl(args.db, args.out)
            print(f"{args.out}: {sum(counts.values())} rows from {len(counts)} tables")
            return 0
        return _ledger_check(args.paths)
    except AugurError as exc:
        print(f"augur: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())

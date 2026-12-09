"""M26's arm 1 on seen data: the freeze value and M21's composite beside four entries.

Arm 1 calls no model (PLAN.md, ``m26-registration``, item 2): on a market
question the question set's ``freeze_datetime_value``, unchanged (a value
that does not parse as a number in [0, 1] becomes 0.5 and is counted); on a
dataset question M21's composite X. This module scores it on the corpus sets
that have already resolved, which were looked at before the registration, so
every number here is labelled seen data:

* **Market half**: C4's market instances (:func:`augur.q4.load_corpus`),
  matched to ForecastBench's published forecasts exactly as M10 matches them
  (:func:`augur.fbcompare.match`: the outcome is C4's; an external entry's
  imputed forecasts are left out, the baselines' kept).
* **Dataset half**: M21's corpus instances
  (:func:`augur.fbtemplate_eval.corpus_items`, M15's seven sets). X is M21's
  composite as M21 scores it there (M18's S on Meteo-France temperatures);
  the row ``arm 1`` is the registration's own dataset forecast, which takes B
  on a Meteo-France question because S needs observations no committed ledger
  holds for a new set.

Every difference is Brier(arm 1) − Brier(entrant), paired on the instances
both forecast, with a 95% interval from 10,000 bootstrap resamples (seed
20261119): clustered by market on the market half (as M10), by series on the
dataset half (as M21), the question-level interval beside it. Raw Brier on
matched instances, never a Brier Index. Offline, no model call, no network;
:func:`main` writes :data:`SNAPSHOT` or, with ``check``, compares it byte for
byte.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable, Hashable, Mapping, Sequence
from pathlib import Path
from typing import Any

from augur import fbcompare, fbdataset, fbdataset_eval, fbseason, fbtemplate, fbtemplate_eval, q4
from augur.errors import AugurError
from augur.fbcompare import Corpus, ForecastSet, Series
from augur.fbtemplate_eval import Item, Want
from augur.score import (
    DEFAULT_RESAMPLES,
    DEFAULT_SEED,
    Estimate,
    brier,
    clustered_bootstrap,
    paired_many,
)

SNAPSHOT = Path("data/forecastbench/m26-arm1-seen.json")
LABEL = (
    "seen data: the resolved corpus sets were looked at before M26's registration; raw Brier "
    "on matched instances, never a Brier Index"
)
MARKET_SOURCES = frozenset({"kalshi", "manifold", "metaculus", "polymarket"})
FALLBACK = 0.5
ARM1 = "arm 1"
X = "X"

MARKET_ENTRANTS: tuple[tuple[str, str, str], ...] = (
    ("stat-v1", "Anonymous 39", "stat-v1 (calibrated market anchor + dataset base rates)"),
    ("statistical-v1", "Anonymous 20", "statistical-v1"),
    ("Imputed", "ForecastBench", "Imputed Forecaster"),
    ("Naive", "ForecastBench", "Naive Forecaster"),
)
"""Short name, organization and model as the forecast set extract publishes them."""
DATASET_ENTRANTS: tuple[str, ...] = ("stat-v1", "statistical-v1", "Imputed", "Naive")
"""Short names as :func:`augur.fbdataset_eval.build_rows` keys them."""

P93 = (0.0, 0.03)
P94 = (-0.012, 0.012)
P95 = 0.11


class SeenError(AugurError):
    """The committed extracts do not support the comparison as registered."""


def _r(x: float, digits: int = 4) -> float:
    return round(x, digits)


def _interval(e: Estimate) -> dict[str, Any]:
    """Mean and interval; one cluster gives no interval (null ``low`` and ``high``)."""
    ok = e.clusters >= 2
    return {
        "mean": _r(e.mean),
        "low": _r(e.low) if ok else None,
        "high": _r(e.high) if ok else None,
        "n": e.n,
        "clusters": e.clusters,
    }


# -- the market half ---------------------------------------------------------------------------


def market_value(price: float | None) -> tuple[float, bool]:
    """Arm 1 on a market question: the freeze value, else 0.5 (``True``: the fallback)."""
    if price is None or not 0.0 <= price <= 1.0:
        return FALLBACK, True
    return price, False


def _series(m: Sequence[Series], organization: str, model: str) -> Series | None:
    found = [s for s in m if s.organization == organization and s.model == model]
    if len(found) > 1:
        raise SeenError(f"{organization} / {model} is entered twice in one set; name the file")
    return found[0] if found else None


def market_half(instances: Sequence[q4.Instance], sets: dict[str, ForecastSet]) -> dict[str, Any]:
    """Arm 1 on C4's market instances, and Brier(arm 1) − Brier(entrant) for each entry."""
    kept = [i for i in instances if i.source in MARKET_SOURCES]
    if not kept:
        raise SeenError("no market instance in C4")
    arm: list[float] = []
    fallbacks = 0
    for i in kept:
        p, fell = market_value(i.price)
        arm.append(p)
        fallbacks += fell
    corpus = Corpus(
        "C4",
        "C4's market instances, arm 1",
        "none",
        False,
        [
            fbcompare.Item(
                i.question_set,
                i.source,
                i.market.split(":", 1)[1],
                i.outcome,
                i.resolved,
                p,
                i.price,
            )
            for i, p in zip(kept, arm, strict=True)
        ],
    )
    matched = fbcompare.match(corpus, sets)
    ys = [i.outcome for i in kept]
    markets: list[Hashable] = [i.market for i in kept]
    scores = [brier(p, y) for p, y in zip(arm, ys, strict=True)]
    pairs: list[tuple[Sequence[float], Sequence[float], Sequence[Hashable] | None]] = []
    wanted: list[tuple[str, Series]] = []
    rows: dict[str, dict[str, Any]] = {}
    for short, organization, model in MARKET_ENTRANTS:
        s = _series(matched.series, organization, model)
        if s is None or not s.forecasts:
            rows[short] = _empty(
                short,
                organization,
                model,
                f"no forecast by this entry on C4's market instances in {fbcompare.SETS_DIR}",
                s,
            )
            continue
        idx = sorted(s.forecasts)
        pairs.append(
            (
                [scores[k] for k in idx],
                [brier(s.forecasts[k], ys[k]) for k in idx],
                [markets[k] for k in idx],
            )
        )
        pairs.append((pairs[-1][0], pairs[-1][1], None))
        wanted.append((short, s))
    ests = paired_many(pairs)
    for n, (short, s) in enumerate(wanted):
        a, b, _ = pairs[2 * n]
        e, q = ests[2 * n], ests[2 * n + 1]
        rows[short] = {
            "entrant": short,
            "organization": s.organization,
            "model": s.model,
            "sets": sorted(s.sets),
            "n": len(b),
            "markets": e.clusters,
            "imputed_excluded": s.imputed,
            "missing": s.missing,
            "arm1_brier": _r(statistics.fmean(a)),
            "entrant_brier": _r(statistics.fmean(b)),
            "diff": _interval(e),
            "question_level": {"low": _r(q.low), "high": _r(q.high)},
        }
    total = clustered_bootstrap(scores, markets)
    return {
        "instances": len(kept),
        "left_out_not_market": len(instances) - len(kept),
        "markets": len(set(markets)),
        "sets": sorted({i.question_set for i in kept}),
        "fallbacks": fallbacks,
        "base_rate": _r(statistics.fmean(ys)),
        "arm1_brier": _interval(total),
        "brier_exact": statistics.fmean(scores),
        "outcome_disagreements": len(matched.outcome_disagreements),
        "entrants": [rows[short] for short, _o, _m in MARKET_ENTRANTS],
    }


def _empty(
    short: str, organization: str, model: str, note: str, s: Series | None = None
) -> dict[str, Any]:
    return {
        "entrant": short,
        "organization": organization,
        "model": model,
        "sets": sorted(s.sets) if s is not None else [],
        "n": 0,
        "note": note,
    }


# -- the dataset half --------------------------------------------------------------------------


def is_meteo(item: Item) -> bool:
    return item.key[1] == "dbnomics" and item.key[2].startswith(fbseason.PREFIX)


def with_arm1(items: Sequence[Item]) -> list[Item]:
    """Each item with ``arm 1``: X, except B on a Meteo-France question (item 2)."""
    return [
        Item(
            i.key,
            i.y,
            {**i.values, ARM1: i.values["B"] if is_meteo(i) else i.values[X]},
            i.series,
            i.template,
            i.group,
            i.t_rule,
        )
        for i in items
    ]


def _diff(c: Mapping[str, Any]) -> dict[str, Any]:
    ok = c["clusters"] >= 2
    return {
        "mean": _r(c["mean"]),
        "low": _r(c["low"]) if ok else None,
        "high": _r(c["high"]) if ok else None,
        "n": c["n"],
        "clusters": c["clusters"],
        "question_level": {
            "low": _r(c["question_level"]["low"]),
            "high": _r(c["question_level"]["high"]),
        },
    }


def dataset_half(items: Sequence[Item]) -> dict[str, Any]:
    """X and arm 1 on M21's corpus instances, and each against the entries that published."""
    if not items:
        raise SeenError("no dataset instance in M21's corpus")
    items = with_arm1(items)
    wants: list[Want] = []
    got: dict[str, list[Item]] = {}
    for e in DATASET_ENTRANTS:
        sub = [i for i in items if e in i.values]
        got[e] = sub
        if sub:
            wants += [("pooled", X, e, sub), ("pooled", ARM1, e, sub)]
    rows = fbtemplate_eval.diffs(wants)
    entrants: list[dict[str, Any]] = []
    for e in DATASET_ENTRANTS:
        sub = got[e]
        if not sub:
            entrants.append(
                {
                    "entrant": e,
                    "n": 0,
                    "note": "no forecast by this entry on M21's corpus instances in "
                    f"{fbdataset_eval.SETS_DIR}",
                }
            )
            continue
        entrants.append(
            {
                "entrant": e,
                "n": len(sub),
                "series": len({i.series for i in sub}),
                "sets": sorted({i.key[0] for i in sub}),
                "brier": {
                    n: _r(statistics.fmean(brier(i.values[n], i.y) for i in sub))
                    for n in (X, ARM1, e)
                },
                "diff": {
                    X: _diff(fbtemplate_eval.find(rows, "pooled", X, e)),
                    ARM1: _diff(fbtemplate_eval.find(rows, "pooled", ARM1, e)),
                },
            }
        )
    meteo = sum(is_meteo(i) for i in items)
    return {
        "instances": len(items),
        "series": len({i.series for i in items}),
        "sets": sorted({i.key[0] for i in items}),
        "meteo_france": meteo,
        "brier": {
            n: _r(statistics.fmean(brier(i.values[n], i.y) for i in items)) for n in (X, ARM1)
        },
        "entrants": entrants,
        "exact": {
            e: {n: fbtemplate_eval.find(rows, "pooled", n, e)["mean"] for n in (X, ARM1)}
            for e in DATASET_ENTRANTS
            if got[e]
        },
    }


# -- the hypotheses ----------------------------------------------------------------------------


def mark(value: float | None, low: float, high: float) -> str:
    """``held`` if ``value`` lies in [low, high], ``failed`` otherwise; no value: ``no data``."""
    if value is None:
        return "no data"
    return "held" if low <= value <= high else "failed"


def hypotheses(market: Mapping[str, Any], dataset: Mapping[str, Any]) -> list[dict[str, Any]]:
    """P93 to P95 on seen data, read on arm 1 as registered (B on Meteo-France, item 2).

    M21's X (S on Meteo-France) is reported beside each, never in place of it.
    """
    exact: Mapping[str, Mapping[str, float]] = dataset["exact"]
    out: list[dict[str, Any]] = []
    for pid, entrant, (low, high) in (("P93", "Imputed", P93), ("P94", "stat-v1", P94)):
        got = exact.get(entrant)
        x = None if got is None else got[X]
        a = None if got is None else got[ARM1]
        out.append(
            {
                "id": pid,
                "statement": f"arm 1 − {entrant} (pooled point, dataset instances {entrant} "
                f"published) in [{low:+.3f}, {high:+.3f}] Brier",
                "value": None if a is None else _r(a),
                "verdict": mark(a, low, high),
                "x_with_s_on_meteo": {
                    "value": None if x is None else _r(x),
                    "verdict": mark(x, low, high),
                },
                "label": "seen data",
            }
        )
    b = float(market["brier_exact"])
    out.append(
        {
            "id": "P95",
            "statement": f"arm 1's market Brier on C4's market instances at most {P95}",
            "value": _r(b),
            "verdict": mark(b, float("-inf"), P95),
            "label": "seen data",
        }
    )
    return out


# -- the snapshot ------------------------------------------------------------------------------


def _check_statistical_v1(root: Path) -> None:
    """``statistical-v1`` is absent from the dataset extract, as the snapshot reports it."""
    for path in sorted((root / fbdataset_eval.SETS_DIR).glob("2026-*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for e in doc["entrants"]:
            if e.get("organization") == "Anonymous 20" or e.get("model") == "statistical-v1":
                raise SeenError(
                    f"{path}: statistical-v1 is in the dataset extract; add it to "
                    "fbdataset_eval.ENTRANTS before reporting it"
                )


def inputs(root: Path) -> list[str]:
    paths = [
        fbcompare.SETS_DIR,
        *(fbcompare.FORECASTBENCH / f"{s}-llm.subset.json" for s in q4.SETS),
        *(fbcompare.FORECASTBENCH / f"{s}_resolution_set.subset.json" for s in q4.SETS),
        q4.LEDGER,
        q4.FIRST_SET_LEDGER,
        q4.RESOLUTION_TIMES,
        fbdataset.DATASET_DIR,
        fbdataset.LEDGER,
        fbdataset_eval.SETS_DIR,
        fbseason.LEDGER,
        fbtemplate.HOLDOUT_DIR,
        fbtemplate.TEMPLATES,
    ]
    for p in paths:
        if not (root / p).exists():
            raise SeenError(f"no {p}; M26's seen rows read the committed corpus files")
    return [str(p) for p in paths]


def snapshot(root: Path) -> dict[str, Any]:
    """Every number M26's seen-data rows report."""
    used = inputs(root)
    _check_statistical_v1(root)
    market = market_half(q4.load_corpus(root), fbcompare.load_sets(root / fbcompare.SETS_DIR))
    obs = fbseason.ledger_observations(root / fbseason.LEDGER)
    dataset = dataset_half(fbtemplate_eval.corpus_items(root, obs))
    verdicts = hypotheses(market, dataset)
    market.pop("brier_exact")
    dataset.pop("exact")
    return {
        "label": LABEL,
        "inputs": used,
        "method": {
            "arm 1": "market: the question set's freeze_datetime_value, unchanged, 0.5 where it "
            "is missing or not in [0, 1] (counted as fallbacks); dataset: M21's composite X",
            "X": "M21's X as M21 scores it on its corpus (M18's S on Meteo-France temperatures)",
            ARM1: "the registration's dataset forecast: X, but B on a Meteo-France question "
            "(item 2: S needs observations no committed ledger holds for a new set)",
            "statistic": "Brier(arm 1) − Brier(entrant), paired on the instances both "
            "forecast; positive: the entrant is better",
            "bootstrap": f"95%, {DEFAULT_RESAMPLES:,} resamples, seed {DEFAULT_SEED}; "
            "clustered by market (market half) or series (dataset half), the question-level "
            "interval beside it",
            "market": "item 1: a question from kalshi, manifold, metaculus or polymarket; "
            "C4's other instances (INFER) are left out of the market half and counted",
            "entrants": "as published, unclipped; an external entry's imputed forecasts left "
            "out, ForecastBench's baselines kept (imputed by construction)",
        },
        "market": market,
        "dataset": dataset,
        "hypotheses": verdicts,
    }


def dumps(snap: Mapping[str, Any]) -> str:
    return json.dumps(snap, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def _fmt(d: Mapping[str, Any] | None) -> str:
    if d is None:
        return "-"
    if d["low"] is None:
        return f"{d['mean']:+.4f} (one cluster)"
    return f"{d['mean']:+.4f} [{d['low']:+.4f}, {d['high']:+.4f}]"


def table(snap: Mapping[str, Any]) -> list[str]:
    """A short human summary of the snapshot."""
    m, d = snap["market"], snap["dataset"]
    lines = [
        f"M26 arm 1, {snap['label']}",
        f"market: C4, n {m['instances']}, {m['markets']} markets, fallbacks to 0.5: "
        f"{m['fallbacks']}, arm 1 Brier {_fmt(m['arm1_brier'])}",
        "  entrant          n    arm 1   entrant  arm 1 − entrant (95%, by market)",
    ]
    for e in m["entrants"]:
        if not e["n"]:
            lines.append(f"  {e['entrant']:<15} 0    {e['note']}")
            continue
        lines.append(
            f"  {e['entrant']:<15} {e['n']:<4} {e['arm1_brier']:.4f}  {e['entrant_brier']:.4f}"
            f"   {_fmt(e['diff'])}"
        )
    lines += [
        f"dataset: M21's corpus, n {d['instances']}, {d['series']} series, Brier X "
        f"{d['brier'][X]:.4f}, arm 1 (B on Meteo-France) {d['brier'][ARM1]:.4f}",
        "  entrant          n    X       arm 1   entrant  X − entrant / arm 1 − entrant "
        "(95%, by series)",
    ]
    for e in d["entrants"]:
        if not e["n"]:
            lines.append(f"  {e['entrant']:<15} 0    {e['note']}")
            continue
        b = e["brier"]
        lines.append(
            f"  {e['entrant']:<15} {e['n']:<4} {b[X]:.4f}  {b[ARM1]:.4f}  {b[e['entrant']]:.4f}"
            f"   {_fmt(e['diff'][X])} / {_fmt(e['diff'][ARM1])}"
        )
    for h in snap["hypotheses"]:
        extra = ""
        if "x_with_s_on_meteo" in h:
            a = h["x_with_s_on_meteo"]
            extra = f" (M21's X, S on Meteo-France: {a['value']}, {a['verdict']})"
        lines.append(f"{h['id']} ({h['label']}): {h['value']}, {h['verdict']}{extra}")
    return lines


def main(root: Path, check: bool, out: Callable[[str], None] = print) -> int:
    """Write :data:`SNAPSHOT`, or with ``check`` compare a fresh run with it (1 if it differs)."""
    snap = snapshot(root)
    text = dumps(snap)
    path = root / SNAPSHOT
    for line in table(snap):
        out(line)
    if check:
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            out(f"{SNAPSHOT} differs from a fresh run; run augur fbsubmit --seen")
            return 1
        out(f"{SNAPSHOT} matches a fresh run")
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    out(f"wrote {SNAPSHOT}")
    return 0

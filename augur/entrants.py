"""M27: does the two-week price order a whole leaderboard?

No model call. The design is PLAN.md's ``m27-registration`` block. M23 found
that a market's price 14 days after the freeze ordered one pair of
forecasters as the outcome did. This scores every ForecastBench entrant of
C4's nine sets (M10's extract of the published forecast sets) on M23's
eligible instances under three endpoints, per forecast f on an instance:

* the outcome, ``(f - y)²``;
* the 14-day price, ``(f - q)²``, with q read only from the run of the
  instance's own set (:func:`augur.surrogate.later_prices`);
* the day-0 stand-in, ``(f - m)²``, with m the median of every other
  entrant's scored forecast there: a reference anyone has on the due date,
  the control a useful surrogate must beat.

Within each set, pairs of entrants with at least 30 shared instances are
checked for whether the price orders them as the outcome does, apart for
outcome differences of at least 0.02 Brier and below it, and entrants are
ranked under each endpoint. Entrants shown the freeze value are reported
apart, since a later price favours them mechanically. An imputed forecast is
never scored, in any group.

``augur surrogate --entrants`` writes the snapshot, ``--check`` re-runs and
compares (``make eval``), ``augur report`` renders RESULTS.md from it.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations
from operator import mul
from pathlib import Path
from typing import Any, Literal

from augur import fbcompare, q4
from augur import surrogate as m23
from augur.errors import AugurError
from augur.replay import clip
from augur.score import DEFAULT_SEED

SNAPSHOT = Path("data/surrogate/m27-entrants.json")
MIN_SHARED = 30
"""An entrant is ranked, and a pair compared, only on at least this many instances (item 2)."""
BAND = 0.02
"""Large pairs: |D| at least this; small: below it (item 5)."""
RESAMPLES = 1_000
LEVEL = 0.90
MIN_PAIRS = 10
MIN_RANKED = 10
LARGE_SHARE = 0.90
SMALL_SHARE = 0.65
RHO_PRICE = 0.85
RISE = 5.0
RHO_DAY0 = 0.60
AUGUR_MOVE = 10

AUGUR = "Augur (C4: nemotron-3-ultra, one draw, no retrieval)"

Class = Literal["shown", "not shown", "external", "baseline", "augur"]
CLASSES: tuple[Class, ...] = ("shown", "not shown", "external", "baseline")
_CLASS_OF: dict[str, Class] = {
    "zero-shot-freeze": "shown",
    "zero-shot": "not shown",
    "external": "external",
    "baseline": "baseline",
}
PairGroup = Literal["neither shown", "both shown", "one shown", "other"]
PAIR_GROUPS: tuple[PairGroup, ...] = ("neither shown", "both shown", "one shown", "other")
BANDS = ("large", "small")


class EntrantsError(AugurError):
    """The extract does not cover an eligible instance, or the inputs are missing."""


# -- the inputs ---------------------------------------------------------------------


@dataclass(frozen=True)
class Inst:
    """One eligible instance of one set: the market, the outcome, the 14-day price."""

    market: str
    outcome: int
    q: float


@dataclass
class Entrant:
    name: str
    cls: Class
    forecasts: dict[int, float] = field(default_factory=dict)
    """By index into the set's instances; published and not imputed only."""
    imputed: int = 0
    missing: int = 0


def pair_group(a: Class, b: Class) -> PairGroup:
    """Item 3: the pair's group from its two entrants' classes."""
    if "external" in (a, b) or "baseline" in (a, b) or "augur" in (a, b):
        return "other"
    if a == b == "not shown":
        return "neither shown"
    if a == b == "shown":
        return "both shown"
    return "one shown"


@dataclass(frozen=True)
class SetInput:
    question_set: str
    instances: list[Inst]
    entrants: list[Entrant]
    augur: list[float]
    """Augur's clipped forecast on each instance, in order."""
    left_out: dict[str, int]


def set_inputs(root: Path) -> list[SetInput]:
    """Each of C4's sets: its eligible instances (item 1) and every entrant on them (item 2)."""
    known = m23.known_times(root)
    if not (root / m23.PRICES_LEDGER).exists():
        raise EntrantsError(f"no {m23.PRICES_LEDGER}; M27 reads M23's later prices")
    sets = fbcompare.load_sets(root / fbcompare.SETS_DIR)
    corpus = q4.load_corpus(root)
    out: list[SetInput] = []
    for qs in q4.SETS:
        questions = m23._set_questions(root, qs, date.min)
        by_market = {f"{q.source}:{q.fb_id}": q for q in questions}
        freezes = {q.question_id: q.freeze_datetime for q in questions}
        # The set's own price run only (item 1): never a price joined by market id across sets.
        prices = {qs: m23.later_prices(root / m23.PRICES_LEDGER, qs, freezes)}
        left: Counter[str] = Counter()
        kept: list[tuple[q4.Instance, float]] = []
        for inst in corpus:
            if inst.question_set != qs:
                continue
            fq = by_market[inst.market]
            cand = m23.Candidate(
                inst.key, inst.market, inst.source, fq.question_id, qs, fq.freeze_datetime,
                inst.outcome, inst.p, inst.p,
            )  # fmt: skip
            rows = m23.eligible([cand], known, prices, left)
            if rows:
                kept.append((inst, rows[0].q))
        fs = sets.get(qs)
        if fs is None:
            raise EntrantsError(f"no forecast set extract for {qs} in {fbcompare.SETS_DIR}")
        instances = [Inst(i.market, i.outcome, q) for i, q in kept]
        entrants = match(fs, [(qs, i.market) for i, _ in kept])
        augur = [clip(i.p) for i, _ in kept]
        out.append(SetInput(qs, instances, entrants, augur, dict(left)))
    return out


def match(fs: fbcompare.ForecastSet, keys: Sequence[tuple[str, str]]) -> list[Entrant]:
    """Every entrant's scored forecasts on ``keys`` (set, ``source:id``) of this set only.

    A row of another set is never read: the lookup is by this set's own
    questions. An imputed forecast is dropped in every group, the
    baselines' included (item 2).
    """
    rows = {(fs.question_set, f"{q.source}:{q.id}"): q for q in fs.questions}
    names = fbcompare.entrant_names(fs)
    entrants = [Entrant(n, _CLASS_OF[e.group]) for n, e in zip(names, fs.entrants, strict=True)]
    for k, key in enumerate(keys):
        row = rows.get(key)
        if row is None:
            raise EntrantsError(f"{key[0]} {key[1]} is not in the extract of {fs.question_set}")
        imputed = set(row.imputed)
        for j, e in enumerate(entrants):
            p = row.forecasts[j]
            if p is None:
                e.missing += 1
            elif j in imputed:
                e.imputed += 1
            else:
                e.forecasts[k] = float(p)
    return entrants


# -- the scores ---------------------------------------------------------------------


@dataclass(frozen=True)
class Scored:
    """One entrant's per-instance scores under the three endpoints, on its own instances."""

    name: str
    cls: Class
    idx: tuple[int, ...]
    outcome: tuple[float, ...]
    price: tuple[float, ...]
    day0: tuple[float, ...]


def _loo_median(values: list[float], drop: float | None) -> float | None:
    if drop is None:
        rest = values
    else:
        rest = list(values)
        rest.remove(drop)
    return statistics.median(rest) if rest else None


def scored(inp: SetInput) -> list[Scored]:
    """Item 4, for every entrant with a scored forecast, and Augur last."""
    per: list[list[float]] = [[] for _ in inp.instances]
    for e in inp.entrants:
        for k, p in e.forecasts.items():
            per[k].append(p)
    out: list[Scored] = []

    def one(name: str, cls: Class, fc: dict[int, float], own: bool) -> None:
        idx: list[int] = []
        o: list[float] = []
        pr: list[float] = []
        d0: list[float] = []
        for k in sorted(fc):
            f = fc[k]
            m = _loo_median(per[k], f if own else None)
            if m is None:
                continue
            inst = inp.instances[k]
            idx.append(k)
            o.append((f - inst.outcome) ** 2)
            pr.append((f - inst.q) ** 2)
            d0.append((f - m) ** 2)
        out.append(Scored(name, cls, tuple(idx), tuple(o), tuple(pr), tuple(d0)))

    for e in inp.entrants:
        if e.forecasts:
            one(e.name, e.cls, e.forecasts, True)
    one(AUGUR, "augur", dict(enumerate(inp.augur)), False)
    return out


@dataclass(frozen=True)
class Pair:
    a: int
    b: int
    """Indexes into the ranked list."""
    group: PairGroup
    shared: tuple[int, ...]
    d_o: tuple[float, ...]
    d_p: tuple[float, ...]
    D: float
    S: float
    Z: float
    """The same difference under the day-0 stand-in (post hoc, not registered)."""

    @property
    def band(self) -> str:
        return "large" if abs(self.D) >= BAND else "small"

    @property
    def alike(self) -> bool:
        return self.D * self.S > 0


def pairs(ranked: Sequence[Scored]) -> list[Pair]:
    """Item 5: every two entrants (Augur aside) with at least 30 shared instances."""
    out: list[Pair] = []
    maps = [
        {k: (o, p, z) for k, o, p, z in zip(s.idx, s.outcome, s.price, s.day0, strict=True)}
        for s in ranked
    ]
    for i, j in combinations(range(len(ranked)), 2):
        a, b = ranked[i], ranked[j]
        if a.cls == "augur" or b.cls == "augur":
            continue
        shared = tuple(sorted(maps[i].keys() & maps[j].keys()))
        if len(shared) < MIN_SHARED:
            continue
        d_o = tuple(maps[i][k][0] - maps[j][k][0] for k in shared)
        d_p = tuple(maps[i][k][1] - maps[j][k][1] for k in shared)
        out.append(
            Pair(
                i,
                j,
                pair_group(a.cls, b.cls),
                shared,
                d_o,
                d_p,
                statistics.fmean(d_o),
                statistics.fmean(d_p),
                statistics.fmean(maps[i][k][2] - maps[j][k][2] for k in shared),
            )
        )
    return out


@dataclass(frozen=True)
class _Group:
    """Pairs sharing one instance set, with each involved entrant's scores on it."""

    shared: tuple[int, ...]
    outcome: dict[int, tuple[float, ...]]
    price: dict[int, tuple[float, ...]]
    pairs: list[tuple[int, int, str]]


def _groups(ranked: Sequence[Scored], ps: Sequence[Pair]) -> list[_Group]:
    maps = [{k: (o, p) for k, o, p in zip(s.idx, s.outcome, s.price, strict=True)} for s in ranked]
    by: dict[tuple[int, ...], list[Pair]] = {}
    for p in ps:
        by.setdefault(p.shared, []).append(p)
    out: list[_Group] = []
    for shared, members in by.items():
        involved = sorted({e for p in members for e in (p.a, p.b)})
        out.append(
            _Group(
                shared,
                {e: tuple(maps[e][k][0] for k in shared) for e in involved},
                {e: tuple(maps[e][k][1] for k in shared) for e in involved},
                [(p.a, p.b, p.band) for p in members],
            )
        )
    return out


def competition_ranks(means: Sequence[float]) -> list[int]:
    """1 + the entrants strictly lower (item 6)."""
    ordered = sorted(means)
    out: list[int] = []
    for m in means:
        lo, hi = 0, len(ordered)
        while lo < hi:
            mid = (lo + hi) // 2
            if ordered[mid] < m:
                lo = mid + 1
            else:
                hi = mid
        out.append(lo + 1)
    return out


def average_ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        r = (i + j) / 2.0 + 1.0
        for t in range(i, j + 1):
            ranks[order[t]] = r
        i = j + 1
    return ranks


def spearman(x: Sequence[float], y: Sequence[float]) -> float:
    """Spearman's rank correlation with average ranks for ties (Pearson on the ranks)."""
    if len(x) != len(y) or len(x) < 2:
        raise EntrantsError("a rank correlation needs two equal lists of at least two")
    rx, ry = average_ranks(x), average_ranks(y)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    sxx = sum((a - mx) ** 2 for a in rx)
    syy = sum((b - my) ** 2 for b in ry)
    if sxx == 0 or syy == 0:
        return math.nan
    return sxy / math.sqrt(sxx * syy)


# -- one set ------------------------------------------------------------------------


@dataclass(frozen=True)
class Means:
    outcome: list[float]
    price: list[float]
    day0: list[float]


def _weighted_means(ranked: Sequence[Scored], w: Sequence[int]) -> Means | None:
    o: list[float] = []
    p: list[float] = []
    z: list[float] = []
    for s in ranked:
        ws = [w[k] for k in s.idx]
        total = sum(ws)
        if total == 0:
            return None
        o.append(sum(map(mul, ws, s.outcome)) / total)
        p.append(sum(map(mul, ws, s.price)) / total)
        z.append(sum(map(mul, ws, s.day0)) / total)
    return Means(o, p, z)


def _percentile(values: list[float]) -> tuple[float, float]:
    vs = sorted(v for v in values if not math.isnan(v))
    if not vs:
        return math.nan, math.nan
    m = len(vs)
    alpha = (1.0 - LEVEL) / 2.0
    low = vs[min(m - 1, max(0, math.floor(alpha * m)))]
    high = vs[min(m - 1, max(0, math.ceil((1.0 - alpha) * m) - 1))]
    return low, high


def _r(x: float, digits: int = 4) -> float | None:
    return None if math.isnan(x) else round(x, digits) + 0.0


def analyse(inp: SetInput, resamples: int = RESAMPLES, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Every quantity of one set (items 5 to 8)."""
    all_scored = scored(inp)
    ranked = [s for s in all_scored if len(s.idx) >= MIN_SHARED]
    ps = pairs(ranked)
    by_class: Counter[str] = Counter(s.cls for s in ranked if s.cls != "augur")
    out: dict[str, Any] = {
        "set": inp.question_set,
        "eligible": len(inp.instances),
        "markets": len({i.market for i in inp.instances}),
        "left_out": {k: inp.left_out[k] for k in m23.REASONS if inp.left_out.get(k)},
        "entrants": len(inp.entrants),
        "scored": sum(1 for s in all_scored if s.cls != "augur"),
        "imputed_dropped": sum(e.imputed for e in inp.entrants),
        "ranked": len(ranked),
        "ranked_by_class": {c: by_class[c] for c in CLASSES},
    }
    band_pairs = {b: [p for p in ps if p.band == b] for b in BANDS}
    out["pairs"] = {
        b: {"n": len(band_pairs[b]), "alike": sum(p.alike for p in band_pairs[b])} for b in BANDS
    }
    # Post hoc (not in the registration): the day-0 stand-in's agreement on the same pairs,
    # so the price's agreement can be read against a reference that knows no outcome.
    out["post_hoc_day0_pairs"] = {
        b: {"n": len(band_pairs[b]), "alike": sum(p.D * p.Z > 0 for p in band_pairs[b])}
        for b in BANDS
    }
    out["by_group"] = {
        g: {
            b: {
                "n": sum(1 for p in band_pairs[b] if p.group == g),
                "alike": sum(p.alike for p in band_pairs[b] if p.group == g),
            }
            for b in BANDS
        }
        for g in PAIR_GROUPS
    }
    for g in PAIR_GROUPS:
        for b in BANDS:
            c = out["by_group"][g][b]
            c["share"] = _r(c["alike"] / c["n"]) if c["n"] else None
    if len(ranked) < 2:
        out["readable"] = {"P100": False, "P101": False, "ranks": False}
        return out
    means = _weighted_means(ranked, [1] * len(inp.instances))
    assert means is not None
    rank_o = competition_ranks(means.outcome)
    rank_p = competition_ranks(means.price)
    rank_z = competition_ranks(means.day0)
    rho_p = spearman(means.outcome, means.price)
    rho_z = spearman(means.outcome, means.day0)
    a_at = (
        next(i for i, s in enumerate(ranked) if s.cls == "augur")
        if any(s.cls == "augur" for s in ranked)
        else None
    )

    # Item 7: resample the set's markets; pairs, bands and ranked entrants held fixed.
    markets = sorted({i.market for i in inp.instances})
    of_market: dict[str, list[int]] = {}
    for k, inst in enumerate(inp.instances):
        of_market.setdefault(inst.market, []).append(k)
    groups = _groups(ranked, ps)
    rng = random.Random(seed)
    boot: dict[str, list[float]] = {"large": [], "small": [], "rho_p": [], "rho_z": [], "rise": []}
    for _ in range(resamples):
        w = [0] * len(inp.instances)
        for mk in rng.choices(markets, k=len(markets)):
            for k in of_market[mk]:
                w[k] += 1
        alike = {"large": 0, "small": 0}
        counted = {"large": 0, "small": 0}
        for grp in groups:
            ws = [w[k] for k in grp.shared]
            if sum(ws) == 0:
                continue
            # Same weights for both entrants of a pair: the sign of a difference of sums is
            # the sign of the difference of means on the shared instances.
            so = {e: sum(map(mul, ws, v)) for e, v in grp.outcome.items()}
            sp = {e: sum(map(mul, ws, v)) for e, v in grp.price.items()}
            for ea, eb, band in grp.pairs:
                counted[band] += 1
                if (so[ea] - so[eb]) * (sp[ea] - sp[eb]) > 0:
                    alike[band] += 1
        for b in BANDS:
            if counted[b]:
                boot[b].append(alike[b] / counted[b])
        m = _weighted_means(ranked, w)
        if m is None:
            continue
        boot["rho_p"].append(spearman(m.outcome, m.price))
        boot["rho_z"].append(spearman(m.outcome, m.day0))
        if a_at is not None:
            ro, rp = competition_ranks(m.outcome), competition_ranks(m.price)
            boot["rise"].append(float(ro[a_at] - rp[a_at]))

    for b in BANDS:
        c = out["pairs"][b]
        c["share"] = _r(c["alike"] / c["n"]) if c["n"] else None
        lo, hi = _percentile(boot[b])
        c["low"], c["high"] = _r(lo), _r(hi)
        c["exact"] = c["alike"] / c["n"] if c["n"] else None
    lo, hi = _percentile(boot["rho_p"])
    out["rho_price"] = {"point": _r(rho_p, 3), "low": _r(lo, 3), "high": _r(hi, 3), "exact": rho_p}
    lo, hi = _percentile(boot["rho_z"])
    out["rho_day0"] = {"point": _r(rho_z, 3), "low": _r(lo, 3), "high": _r(hi, 3), "exact": rho_z}
    rises: dict[str, list[int]] = {c: [] for c in CLASSES}
    table: list[dict[str, Any]] = []
    for i, s in enumerate(ranked):
        if s.cls != "augur":
            rises[s.cls].append(rank_o[i] - rank_p[i])
        table.append(
            {
                "name": s.name,
                "class": s.cls,
                "n": len(s.idx),
                "outcome": _r(means.outcome[i]),
                "price": _r(means.price[i]),
                "day0": _r(means.day0[i]),
                "rank_outcome": rank_o[i],
                "rank_price": rank_p[i],
                "rank_day0": rank_z[i],
            }
        )
    table.sort(key=lambda e: (e["rank_outcome"], e["name"]))
    out["table"] = table
    out["rises"] = {c: sorted(rises[c]) for c in CLASSES}
    out["median_rise"] = {c: (statistics.median(rises[c]) if rises[c] else None) for c in CLASSES}
    if a_at is not None:
        lo, hi = _percentile(boot["rise"])
        out["augur"] = {
            "n": len(ranked[a_at].idx),
            "rank_outcome": rank_o[a_at],
            "rank_price": rank_p[a_at],
            "rank_day0": rank_z[a_at],
            "rise": rank_o[a_at] - rank_p[a_at],
            "low": _r(lo, 1),
            "high": _r(hi, 1),
            "of": len(ranked),
        }
    out["readable"] = {
        "P100": out["pairs"]["large"]["n"] >= MIN_PAIRS,
        "P101": out["pairs"]["small"]["n"] >= MIN_PAIRS,
        "ranks": sum(1 for s in ranked if s.cls != "augur") >= MIN_RANKED,
    }
    return out


# -- the hypotheses -----------------------------------------------------------------


def _verdict(ok: bool) -> str:
    return "held" if ok else "failed"


def _over_sets(sets: Sequence[dict[str, Any]], key: str, test: Any, show: Any) -> dict[str, str]:
    readable = [s for s in sets if s["readable"][key]]
    if not readable:
        return {"verdict": "not readable", "why": "no set is readable for it"}
    ok = all(test(s) for s in readable)
    why = "; ".join(f"{s['set']} {show(s)}" for s in readable)
    skipped = [s["set"] for s in sets if not s["readable"][key]]
    if skipped:
        why += f" (not readable: {', '.join(skipped)})"
    return {"verdict": _verdict(ok), "why": why}


def _share(s: dict[str, Any], band: str) -> str:
    c = s["pairs"][band]
    return f"{c['alike']}/{c['n']} = {c['share']:.3f}"


def hypotheses(sets: Sequence[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """P100 to P105 as the registration words them."""
    out: dict[str, dict[str, str]] = {}
    out["P100"] = _over_sets(
        sets,
        "P100",
        lambda s: s["pairs"]["large"]["exact"] >= LARGE_SHARE,
        lambda s: _share(s, "large"),
    )
    out["P101"] = _over_sets(
        sets,
        "P101",
        lambda s: s["pairs"]["small"]["exact"] >= SMALL_SHARE,
        lambda s: _share(s, "small"),
    )
    out["P102"] = _over_sets(
        sets,
        "ranks",
        lambda s: s["rho_price"]["exact"] >= RHO_PRICE,
        lambda s: f"{s['rho_price']['point']:.3f}",
    )
    readable = [s for s in sets if s["readable"]["ranks"]]
    shown = [r for s in readable for r in s["rises"]["shown"]]
    if shown:
        med = statistics.median(shown)
        out["P103"] = {
            "verdict": _verdict(med >= RISE),
            "why": f"median rise {med:+g} places over {len(shown)} (set, shown entrant)s "
            f"in {len(readable)} sets (needed: at least {RISE:g})",
        }
    else:
        out["P103"] = {"verdict": "not readable", "why": "no shown entrant is ranked"}
    out["P104"] = _over_sets(
        sets,
        "ranks",
        lambda s: s["rho_day0"]["exact"] <= RHO_DAY0,
        lambda s: f"{s['rho_day0']['point']:.3f}",
    )
    out["P105"] = _over_sets(
        sets,
        "ranks",
        lambda s: abs(s["augur"]["rise"]) <= AUGUR_MOVE,
        lambda s: f"{s['augur']['rise']:+d}",
    )
    return out


def decision(sets: Sequence[dict[str, Any]], verdicts: dict[str, dict[str, str]]) -> dict[str, Any]:
    """The registration's decision for ports: may a port on an open set be read at 14 days?"""
    checked: list[str] = []
    neither_ok = True
    for s in sets:
        c = s["by_group"]["neither shown"]["large"]
        if c["n"] >= MIN_PAIRS:
            ok = c["alike"] / c["n"] >= LARGE_SHARE
            neither_ok = neither_ok and ok
            checked.append(f"{s['set']} {c['alike']}/{c['n']}")
    p100 = verdicts["P100"]["verdict"] == "held"
    # "In every set with at least 10" is vacuously true when no set has ten (item, as worded).
    may = p100 and neither_ok
    if may:
        sentence = (
            "A port run on an open question set may be read at 14 days: P100 held, and the "
            "price ordered the large pairs that were never shown it alike in at least 90% "
            "in every set with ten of them."
        )
    else:
        reasons = []
        if not p100:
            reasons.append(f"P100 {verdicts['P100']['verdict']}")
        if not neither_ok:
            reasons.append("the large pairs never shown the price fell below 90% in a set")
        sentence = (
            "A port run on an open question set may not be read at 14 days ("
            + "; ".join(reasons)
            + "): its endpoint is the outcome."
        )
    return {
        "may_read_at_14_days": may,
        "endpoint": "the 14-day price" if may else "the outcome",
        "neither_shown_large": checked,
        "sentence": sentence,
    }


# -- the snapshot -------------------------------------------------------------------


def snapshot(root: Path) -> dict[str, Any]:
    """Every quantity the registration names, from the committed files only."""
    sets = [analyse(inp) for inp in set_inputs(root)]
    verdicts = hypotheses(sets)
    decided = decision(sets, verdicts)
    # The verdicts read unrounded values; the snapshot keeps the rounded ones.
    for s in sets:
        for b in BANDS:
            s["pairs"][b].pop("exact", None)
        for key in ("rho_price", "rho_day0"):
            if key in s:
                s[key].pop("exact", None)
    return {
        "registration": "PLAN.md, m27-registration",
        "at_days": m23.AT_DAYS,
        "level": LEVEL,
        "resamples": RESAMPLES,
        "seed": DEFAULT_SEED,
        "min_shared": MIN_SHARED,
        "band": BAND,
        "augur": AUGUR,
        "sets": sets,
        "hypotheses": verdicts,
        "decision": decided,
    }


def dumps(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False, default=_json) + "\n"


def _json(value: object) -> object:
    raise TypeError(f"{type(value).__name__} is not JSON")


def summary(snap: dict[str, Any]) -> str:
    """A few lines for the terminal; RESULTS.md has the tables."""
    lines: list[str] = []
    for s in snap["sets"]:
        if not s["readable"]["ranks"]:
            lines.append(
                f"{s['set']}: {s['eligible']} eligible, {s['ranked']} ranked: not readable"
            )
            continue
        lg, sm, a = s["pairs"]["large"], s["pairs"]["small"], s["augur"]
        lines.append(
            f"{s['set']}: {s['eligible']} eligible, {s['ranked']} ranked; large "
            f"{lg['alike']}/{lg['n']}, small {sm['alike']}/{sm['n']} alike; rho price "
            f"{s['rho_price']['point']:.3f}, day-0 {s['rho_day0']['point']:.3f}; Augur "
            f"{a['rank_outcome']} -> {a['rank_price']} of {a['of']}"
        )
    for p, v in snap["hypotheses"].items():
        lines.append(f"{p} {v['verdict']}: {v['why']}")
    lines.append(snap["decision"]["sentence"])
    return "\n".join(lines)

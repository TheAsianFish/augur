"""M19: what a reading taken from the questions that resolve first costs.

No model call. The design is PLAN.md's ``m19-registration`` block:

* the instances are M8's walk-forward set W, as M12 builds it
  (:func:`augur.stateval.rows`), each ForecastBench set on its own; an
  instance whose outcome has no public date is counted and left out;
* each set's dated instances are ordered by the day their outcome became
  public, and the reading at a fraction ``f`` is taken on the first day by
  which at least ``f`` of them are known, holding every instance known by
  then (a reading is what a reader on that day would see, so instances
  resolving the same day are never split);
* at each cut and on the whole set: the yes share, Augur's Brier and the
  paired difference Brier(Augur) − Brier(walk-forward base rate), with a
  90% bootstrap interval resampling markets; the early interval *covers*
  when the final value lies inside it;
* a control (reported, not judged): random orders of each set cut at the
  same count, with the normal interval, give the coverage a
  selection-free early reading has.

``augur earlyread`` writes the snapshot, ``augur earlyread --check``
re-runs and compares, as ``make eval`` does, and ``augur report`` renders
RESULTS.md from it.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from augur.q4 import MODEL, W_MIN, Instance, check_time_order, history, load_corpus
from augur.replay import clip
from augur.score import DEFAULT_RESAMPLES, DEFAULT_SEED, brier, clustered_bootstrap
from augur.statarm import BaseRates

SNAPSHOT = Path("data/earlyread/m19-c4.json")
M16_SNAPSHOT = Path("data/reader/m16-readers.json")
M18_SNAPSHOT = Path("data/forecastbench/m18-seasonal.json")
M14_SNAPSHOT = Path("data/runs/m14-pooled.json")
"""Where M14's pooled reading would be written; it does not exist before the rounds resolve."""

PERCENTS: tuple[int, ...] = (10, 25, 50, 75)
"""The registered fractions resolved, in percent (integers, so the cut never rounds)."""
LEVEL = 0.90
Z_90 = 1.6448536269514722
"""The two-sided 90% normal quantile, for the control's interval (registration item 5)."""
CONTROL_ORDERS = 500
POOLED = "pooled"


class EarlyReadError(ValueError):
    """The corpus cannot be cut as registered."""


@dataclass(frozen=True)
class Item:
    """One W instance: its dates, its outcome and both forecasts' Brier scores."""

    instance: Instance
    augur: float
    base_rate: float

    @property
    def key(self) -> str:
        return self.instance.key

    @property
    def known(self) -> date | None:
        return self.instance.known

    @property
    def outcome(self) -> int:
        return self.instance.outcome

    @property
    def augur_brier(self) -> float:
        return brier(self.augur, self.outcome)

    @property
    def diff(self) -> float:
        """Brier(Augur) − Brier(base rate): negative when Augur did better."""
        return self.augur_brier - brier(self.base_rate, self.outcome)


def items(instances: Sequence[Instance], *, min_history: int = W_MIN) -> list[Item]:
    """Every W instance with Augur's clipped forecast and its walk-forward base rate.

    The same days and histories as :func:`augur.stateval.rows` (a test pins
    the two to the same instances), so the base rate is the one M12 reports.
    """
    out: list[Item] = []
    for day in sorted({i.opened for i in instances}):
        train = history(instances, day)
        if len(train) < min_history:
            continue
        check_time_order(train, day)
        rates = BaseRates.fit((i.source, i.outcome) for i in train)
        for i in (i for i in instances if i.opened == day):
            rate, _ = rates.rate(i.source)
            out.append(Item(i, clip(i.p), clip(rate)))
    return out


# -- the cut ----------------------------------------------------------------------


@dataclass(frozen=True)
class Cut:
    """A reading on ``day``: every dated instance known on or before it."""

    percent: int
    day: date
    members: list[Item]
    of: int

    @property
    def reached(self) -> float:
        return len(self.members) / self.of


def cut(dated: Sequence[Item], percent: int) -> Cut:
    """The reading on the first day by which at least ``percent``% of ``dated`` are known."""
    if not dated:
        raise EarlyReadError("a set with no dated instance cannot be cut")
    if any(i.known is None for i in dated):
        raise EarlyReadError("cut only dated instances; leave undated ones out first")
    if not 0 < percent <= 100:
        raise EarlyReadError(f"a fraction resolved must be in (0, 100]%, got {percent}")
    n = len(dated)
    days = sorted({i.known for i in dated if i.known is not None})
    for day in days:
        members = [i for i in dated if i.known is not None and i.known <= day]
        if 100 * len(members) >= percent * n:
            return Cut(percent, day, sorted(members, key=lambda i: i.key), n)
    raise AssertionError("internal: the last day holds every dated instance")


# -- the quantities ---------------------------------------------------------------


def _clusters(members: Sequence[Item]) -> list[Hashable]:
    return [i.instance.market for i in members]


@dataclass(frozen=True)
class Reading:
    """Every registered quantity on one group of instances."""

    n: int
    yes_share: float
    augur_brier: float
    diff: float
    low: float
    high: float
    normal_low: float
    normal_high: float
    clusters: int


def reading(members: Sequence[Item]) -> Reading:
    diffs = [i.diff for i in members]
    est = clustered_bootstrap(
        diffs, _clusters(members), resamples=DEFAULT_RESAMPLES, seed=DEFAULT_SEED, level=LEVEL
    )
    lo, hi = normal_interval(diffs)
    return Reading(
        n=len(members),
        yes_share=sum(i.outcome for i in members) / len(members),
        augur_brier=math.fsum(i.augur_brier for i in members) / len(members),
        diff=est.mean,
        low=est.low,
        high=est.high,
        normal_low=lo,
        normal_high=hi,
        clusters=est.clusters,
    )


def normal_interval(values: Sequence[float]) -> tuple[float, float]:
    """mean ± 1.645 SE, the SE from the sample SD (a single value: the value itself)."""
    mean = math.fsum(values) / len(values)
    if len(values) < 2:
        return mean, mean
    half = Z_90 * statistics.stdev(values) / math.sqrt(len(values))
    return mean - half, mean + half


def covers(low: float, high: float, value: float) -> bool:
    """Registration item 4: inside the interval, ends included."""
    return low <= value <= high


# -- the control ------------------------------------------------------------------


def control(dated: Sequence[Item], count: int, final: float, seed: int) -> dict[str, Any]:
    """Coverage of the final value by the normal interval of random subsets of ``count``."""
    rng = random.Random(seed)
    pool = sorted(dated, key=lambda i: i.key)
    hits = 0
    gaps: list[float] = []
    for _ in range(CONTROL_ORDERS):
        sub = rng.sample(pool, count)
        diffs = [i.diff for i in sub]
        lo, hi = normal_interval(diffs)
        hits += covers(lo, hi, final)
        gaps.append(abs(math.fsum(diffs) / count - final))
    return {
        "orders": CONTROL_ORDERS,
        "covered": hits,
        "coverage": round(hits / CONTROL_ORDERS, 4),
        "median_abs_gap": round(statistics.median(gaps), 4),
    }


# -- the snapshot -----------------------------------------------------------------


def _r(x: float) -> float:
    return round(x, 4) + 0.0  # never -0.0 in the snapshot


def _reading_json(r: Reading) -> dict[str, Any]:
    return {
        "n": r.n,
        "clusters": r.clusters,
        "yes_share": _r(r.yes_share),
        "augur_brier": _r(r.augur_brier),
        "diff": _r(r.diff),
        "low": _r(r.low),
        "high": _r(r.high),
        "normal": [_r(r.normal_low), _r(r.normal_high)],
    }


def _early_json(c: Cut, r: Reading, final: Reading) -> dict[str, Any]:
    return {
        "percent": c.percent,
        "day": c.day.isoformat(),
        "reached": _r(c.reached),
        **_reading_json(r),
        "gap": {
            "yes_share": _r(r.yes_share - final.yes_share),
            "augur_brier": _r(r.augur_brier - final.augur_brier),
            "diff": _r(r.diff - final.diff),
        },
        "yes_ratio": _r(r.yes_share / final.yes_share) if final.yes_share else None,
        "covers": covers(r.low, r.high, final.diff),
        "normal_covers": covers(r.normal_low, r.normal_high, final.diff),
    }


def by_set(all_items: Sequence[Item]) -> dict[str, list[Item]]:
    out: dict[str, list[Item]] = {}
    for i in all_items:
        out.setdefault(i.instance.question_set, []).append(i)
    return dict(sorted(out.items()))


def table(all_items: Sequence[Item]) -> dict[str, Any]:
    """Each set and the pool: the final reading, and each fraction's cut against it."""
    sets: dict[str, Any] = {}
    cuts: dict[int, list[Item]] = {p: [] for p in PERCENTS}
    dated_all: list[Item] = []
    for index, (qs, members) in enumerate(by_set(all_items).items()):
        dated = [i for i in members if i.known is not None]
        dated_all.extend(dated)
        final = reading(dated)
        early: list[dict[str, Any]] = []
        for p in PERCENTS:
            c = cut(dated, p)
            cuts[p].extend(c.members)
            row = _early_json(c, reading(c.members), final)
            row["control"] = control(
                dated, len(c.members), final.diff, DEFAULT_SEED + 1000 * index + p
            )
            early.append(row)
        sets[qs] = {
            "instances": len(members),
            "undated": len(members) - len(dated),
            "first_day": min(i.known for i in dated if i.known is not None).isoformat(),
            "last_day": max(i.known for i in dated if i.known is not None).isoformat(),
            "final": _reading_json(final),
            "early": early,
        }
    final = reading(dated_all)
    pooled: list[dict[str, Any]] = []
    for p in PERCENTS:
        members = sorted(cuts[p], key=lambda i: i.key)
        r = reading(members)
        last = max(i.known for i in members if i.known is not None)
        row = _early_json(Cut(p, last, members, len(dated_all)), r, final)
        del row["day"]
        pooled.append(row)
    return {
        "sets": sets,
        POOLED: {
            "instances": len(all_items),
            "undated": len(all_items) - len(dated_all),
            "final": _reading_json(final),
            "early": pooled,
        },
    }


def _early(t: dict[str, Any], group: str, percent: int) -> dict[str, Any]:
    rows = t[POOLED]["early"] if group == POOLED else t["sets"][group]["early"]
    for row in rows:
        if row["percent"] == percent:
            return dict(row)
    raise KeyError(percent)


def coverage(t: dict[str, Any]) -> list[dict[str, Any]]:
    """Per fraction: how many sets' early intervals cover their final value, and the control."""
    out: list[dict[str, Any]] = []
    sets = list(t["sets"])
    for p in PERCENTS:
        rows = [_early(t, s, p) for s in sets]
        out.append(
            {
                "percent": p,
                "sets": len(rows),
                "covered": sum(1 for r in rows if r["covers"]),
                "normal_covered": sum(1 for r in rows if r["normal_covers"]),
                "control_coverage": _r(statistics.fmean(r["control"]["coverage"] for r in rows)),
                "median_abs_gap": _r(statistics.median(abs(r["gap"]["diff"]) for r in rows)),
                "control_median_abs_gap": _r(
                    statistics.median(r["control"]["median_abs_gap"] for r in rows)
                ),
                "pooled_gap": _early(t, POOLED, p)["gap"]["diff"],
                "pooled_yes_share": _early(t, POOLED, p)["yes_share"],
                "pooled_yes_ratio": _early(t, POOLED, p)["yes_ratio"],
            }
        )
    return out


def _held(ok: bool) -> str:
    return "held" if ok else "failed"


def hypotheses(t: dict[str, Any], cov: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """P67 to P69 as registered, each read off the table and marked held or failed."""
    at = {c["percent"]: c for c in cov}
    p25 = _early(t, POOLED, 25)
    final = t[POOLED]["final"]["yes_share"]
    ratio = p25["yes_share"] / final
    miss25 = at[25]["sets"] - at[25]["covered"]
    miss75 = at[75]["sets"] - at[75]["covered"]
    n = at[25]["sets"]
    return [
        {
            "id": "P67",
            "statistic": "pooled yes share at 25% resolved / pooled final yes share",
            "reading": f"{p25['yes_share']:.4f} / {final:.4f} = {ratio:.3f}",
            "rule": "at least 1.5",
            "verdict": _held(ratio >= 1.5),
        },
        {
            "id": "P68",
            "statistic": "sets whose 25% interval misses the final paired difference",
            "reading": f"{miss25} of {n}",
            "rule": f"at least 3 of {n}",
            "verdict": _held(miss25 >= 3),
        },
        {
            "id": "P69",
            "statistic": "sets whose 75% interval misses the final paired difference",
            "reading": f"{miss75} of {at[75]['sets']}",
            "rule": f"at most 1 of {at[75]['sets']}",
            "verdict": _held(miss75 <= 1),
        },
    ]


# -- the progress readings --------------------------------------------------------


def matched_percent(fraction: float) -> int:
    """Registration item 7: the largest registered fraction not above ``fraction``, else 10%."""
    below = [p for p in PERCENTS if 100 * fraction >= p]
    return max(below) if below else PERCENTS[0]


def _gap_at(cov: Sequence[dict[str, Any]], fraction: float) -> dict[str, Any]:
    p = matched_percent(fraction)
    c = next(c for c in cov if c["percent"] == p)
    return {
        "matched_percent": p,
        "earlier_than_measured": 100 * fraction < PERCENTS[0],
        "median_abs_gap": c["median_abs_gap"],
        "pooled_gap": c["pooled_gap"],
        "pooled_yes_share": c["pooled_yes_share"],
    }


def progress_readings(
    root: Path, cov: Sequence[dict[str, Any]], final_yes: float
) -> list[dict[str, Any]]:
    """One entry per progress reading the registration names, read from its own snapshot."""
    out: list[dict[str, Any]] = []
    m16 = json.loads((root / M16_SNAPSHOT).read_text(encoding="utf-8"))
    forecast = m16["usage"]["current"]["forecast"]
    for qs, s in sorted(m16["sets"].items()):
        resolved = int(s["paired"])
        if not resolved:
            out.append({"milestone": "M16", "set": qs, "exists": False, "resolved": 0})
            continue
        of = int(forecast[qs])
        out.append(
            {
                "milestone": "M16",
                "set": qs,
                "exists": True,
                "date": m16["reading"]["date"],
                "resolved": resolved,
                "of": of,
                "fraction": _r(resolved / of),
                "yes_share": s["yes_share"],
                "c4_final_yes_share": _r(final_yes),
                **_gap_at(cov, resolved / of),
            }
        )
    m18 = json.loads((root / M18_SNAPSHOT).read_text(encoding="utf-8"))["confirmatory"]
    whole = next(s for s in m18["strata"] if s["stratum"] == "all")
    published = int(whole["published"])
    entry: dict[str, Any] = {
        "milestone": "M18",
        "set": "confirmatory",
        "exists": published > 0,
        "resolved": published,
        "of": int(m18["planned"]),
        "as_of": m18["outcomes_as_of"],
    }
    if published:
        entry.update(fraction=_r(published / int(m18["planned"])))
        entry.update(_gap_at(cov, published / int(m18["planned"])))
    out.append(entry)
    out.append(_m14_entry(root, cov, final_yes))
    return out


def _m14_entry(root: Path, cov: Sequence[dict[str, Any]], final_yes: float) -> dict[str, Any]:
    """M14's pooled reading, if its snapshot exists: scored of the questions both sides forecast."""
    path = root / M14_SNAPSHOT
    if not path.exists():
        return {"milestone": "M14", "set": "pooled", "exists": False, "resolved": 0}
    m14 = json.loads(path.read_text(encoding="utf-8"))
    resolved = sum(int(r["scored"]) for r in m14["rounds"])
    of = sum(int(r["both"]) for r in m14["rounds"])
    entry: dict[str, Any] = {
        "milestone": "M14",
        "set": "pooled",
        "exists": True,
        "date": str(m14["analysed_at"])[:10],
        "resolved": resolved,
        "of": of,
    }
    if of:
        entry.update(fraction=_r(resolved / of), c4_final_yes_share=_r(final_yes))
        entry.update(_gap_at(cov, resolved / of))
    return entry


def snapshot(root: Path, corpus: Sequence[Instance] | None = None) -> dict[str, Any]:
    corpus = load_corpus(root) if corpus is None else corpus
    its = items(corpus)
    t = table(its)
    cov = coverage(t)
    return {
        "corpus": {
            "model": MODEL,
            "w_instances": len(its),
            "dated": len(its) - t[POOLED]["undated"],
            "undated": t[POOLED]["undated"],
            "sets": len(t["sets"]),
        },
        "method": {
            "order": "each set by the day its outcome became public; a cut holds every "
            "instance known on or before the first day reaching the fraction",
            "difference": "Brier(Augur) - Brier(walk-forward base rate), clipped to [0.01, 0.99]",
            "bootstrap": "90% percentile, resampling markets, 10,000 resamples, seed 20261119",
            "control": f"{CONTROL_ORDERS} seeded random orders per set and fraction, cut at the "
            "same count, normal interval (mean +- 1.645 SE)",
        },
        "table": t,
        "coverage": cov,
        "hypotheses": hypotheses(t, cov),
        "progress_readings": progress_readings(root, cov, t[POOLED]["final"]["yes_share"]),
    }


def dumps(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=1, sort_keys=True) + "\n"

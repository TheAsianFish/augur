"""M23: can a market price two weeks on stand in for the outcome?

No model call. The design is PLAN.md's ``m23-registration`` block. For two
forecasts A and B fixed at a question's freeze instant F, per instance:

* the outcome difference ``d = (A - y)² - (B - y)²``;
* the surrogate difference ``s = (A - q)² - (B - q)²``, with q the market's
  own price at T14 = F + 14 days, recorded by ``augur backtest prices
  --at-days 14``.

``d - s = -2(A - B)(y - q)``: if the later price is calibrated given A and
B, the two agree in expectation, and s is readable as soon as T14 passes
instead of when the market resolves. The pairs are Augur's raw forecast
against the walk-forward base rate on C4's set W (primary), M7's research
and head-count comparisons on C2, and M5's price-as-source arm as a control.

The eligibility rule is the registration's: a Polymarket or Manifold
instance whose market resolved after T14 (by its own resolution time) and
whose later price exists and is dated at or before T14. A price dated after
T14 is never read, whatever the ledger says (:func:`later_prices`).

``augur surrogate`` writes the snapshot, ``--check`` re-runs and compares
(``make eval``), ``augur report`` renders RESULTS.md from it. Given another
ledger it refuses, before reading a forecast, any that a registered
comparison will read on 2027-01-11 (:func:`refusal`).
"""

from __future__ import annotations

import json
import math
import random
import re
import sqlite3
import statistics
from collections import Counter
from collections.abc import Hashable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from augur.clock import parse_iso
from augur.errors import AugurError
from augur.forecastbench import FBQuestion, load_set
from augur.q2 import forecasts
from augur.q3 import combined, members
from augur.q4 import FORECASTBENCH, RELEASED, RESOLUTION_TIMES, SETS, load_corpus
from augur.replay import PRICED_PLATFORMS, WITH_PRICES_SUFFIX, prices_suffix
from augur.score import DEFAULT_RESAMPLES, DEFAULT_SEED, clustered_bootstrap

AT_DAYS = 14
PRICES_LEDGER = Path("data/ledgers/m23-prices-14d.sqlite")
SNAPSHOT = Path("data/surrogate/m23-surrogate.json")
LEVEL = 0.90
TARGET = 0.01
"""The Brier difference the n-needed column is computed for (registration item 5)."""
RATIO_BOUND = 0.70
N_BOUND = 0.5
GAP_BAND = 0.02
MIN_PRIMARY = 100
MIN_C2 = 10
REGISTERED_UNTIL = date(2027, 1, 11)
"""Until this day (UTC) the ledgers of M14, M16, M18 and M21's sets are refused."""

LEDGERS = Path("data/ledgers")
C2_SET = "2026-06-21"
C2_SAMPLE = 40
C2_TOURNAMENT = f"forecastbench:{C2_SET}-llm.json"
C2_ONEPASS = C2_TOURNAMENT + "+onepass-asof-open"
C2_ARMS: dict[str, tuple[Path, str]] = {
    "none": (LEDGERS / "m5-replay-c2.sqlite", C2_TOURNAMENT),
    "onepass": (LEDGERS / "m6-c2-open.sqlite", C2_ONEPASS),
    "draws": (LEDGERS / "m7-c2-draws.sqlite", C2_ONEPASS + "+draws"),
    "twopass": (LEDGERS / "m7-c2-twopass.sqlite", C2_TOURNAMENT + "+twopass-asof-open"),
    "second": (LEDGERS / "m7-c2-nano.sqlite", C2_ONEPASS + "+model-nano"),
}
"""M7's arms, as ``augur.report.Q3_ARMS`` names them (a test keeps the two equal)."""
CONTROL_LEDGER = LEDGERS / "m5-replay-c2-prices.sqlite"

PRIMARY = "a"
C2_PAIRS: tuple[tuple[str, str, str], ...] = (
    ("retrieval", "D1", "D0"),
    ("research", "D2", "D1"),
    ("head count", "9 draws", "5 draws"),
)
CONTROL = "control"

# The reasons an instance is left out, in the registration's order (item 2).
NOT_IN_PAIR = "not in the pair's instances"
UNREADABLE = "a price the bot cannot read (Metaculus, INFER)"
UNDATED = "no public resolution time"
RESOLVED = "resolved at or before T14"
NO_PRICE = "no price at T14"
LATE_PRICE = "a price dated after T14"
READ_MARKET = "an arm read a market source"
REASONS: tuple[str, ...] = (NOT_IN_PAIR, UNREADABLE, UNDATED, RESOLVED, NO_PRICE, LATE_PRICE)


class SurrogateError(AugurError):
    """The inputs cannot be scored as registered."""


class SurrogateRefused(SurrogateError):
    """A ledger a registered comparison reads on 2027-01-11 was given before that day."""


# -- the refusal --------------------------------------------------------------------

_REFUSED_FILES = re.compile(r"^(m16-reader-.*|m18-dbnomics)\.sqlite$")
_REFUSED_DIRS = ("data/forecastbench/m18", "data/forecastbench/m21")


def _refused_tournament(name: str) -> str | None:
    if re.match(r"forecastbench:2026-11-(08|22)-llm", name):
        return "a run on the 2026-11-08 or 2026-11-22 ForecastBench set (M16, M21)"
    if name.startswith("forecastbench-dbnomics"):
        return "M18's DBnomics tournament"
    base = name.split("+", 1)[0]
    if base == "minibench" or base.startswith("minibench-"):
        return "a MiniBench run (M14)"
    if base in ("33121", "fall-futureeval-2026"):
        return "a FutureEval run (M14)"
    return None


def refusal(path: Path, today: date) -> str | None:
    """Why ``path`` may not be read today, or ``None``. Reads the ``runs`` table at most."""
    if today >= REGISTERED_UNTIL:
        return None
    resolved = path.resolve()
    for d in _REFUSED_DIRS:
        parts = tuple(d.split("/"))
        if any(resolved.parts[i : i + 3] == parts for i in range(len(resolved.parts))):
            return f"{path} is under {d}/, read by a registered comparison on 2027-01-11"
    if _REFUSED_FILES.match(path.name):
        return f"{path} is a committed ledger of M16 or M18, read on 2027-01-11"
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)) as conn:
            names = [str(t) for (t,) in conn.execute("SELECT DISTINCT tournament FROM runs")]
    except sqlite3.DatabaseError:
        return None
    for name in names:
        why = _refused_tournament(name)
        if why is not None:
            return f"{path} holds {why}: {name!r}, read on 2027-01-11"
    return None


def guard(paths: Sequence[Path], today: date) -> None:
    """Raise :class:`SurrogateRefused` if any of ``paths`` is refused (registration item 10)."""
    for path in paths:
        why = refusal(path, today)
        if why is not None:
            raise SurrogateRefused(
                f"refused until {REGISTERED_UNTIL}: {why}. The surrogate reads no registered "
                "comparison early; score it on its registered day."
            )


# -- the inputs ---------------------------------------------------------------------


@dataclass(frozen=True)
class LaterPrice:
    probability: float
    price_time: datetime


def known_times(root: Path) -> dict[str, datetime | None]:
    """Each market's own resolution time (``known_at``), or ``None`` without evidence."""
    path = root / RESOLUTION_TIMES
    markets = json.loads(path.read_text(encoding="utf-8"))["markets"]
    return {
        key: None if m["known_at"] is None else datetime.fromisoformat(m["known_at"])
        for key, m in markets.items()
    }


def set_tournament(question_set: str) -> str:
    return f"forecastbench:{question_set}-llm.json"


def later_prices(
    path: Path, question_set: str, freezes: dict[int, datetime], at_days: int = AT_DAYS
) -> dict[int, LaterPrice | str]:
    """Each question's price at freeze + ``at_days``, or the reason it has none.

    The bound is recomputed here from the question's freeze instant, not
    taken from the ledger's cutoff: a row dated after it is the reason
    :data:`LATE_PRICE`, never a price.
    """
    out: dict[int, LaterPrice | str] = {}
    if not path.exists():
        return out
    name = set_tournament(question_set) + prices_suffix(at_days)
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        for qid, status in conn.execute(
            "SELECT o.question_id, o.status FROM question_outcomes o "
            "JOIN runs r ON r.run_id = o.run_id WHERE r.tournament = ? ORDER BY o.rowid",
            (name,),
        ):
            if status != "forecast":
                out[int(qid)] = NO_PRICE
        rows = conn.execute(
            "SELECT su.question_id, m.probability, m.price_time, s.published_at "
            "FROM source_uses su JOIN runs r ON r.run_id = su.run_id "
            "JOIN sources s ON s.source_id = su.source_id "
            "JOIN market_quotes m ON m.source_id = su.source_id "
            "WHERE r.tournament = ? AND su.admitted = 1 ORDER BY su.use_id",
            (name,),
        ).fetchall()
    for qid, p, price_time, published in rows:
        q = int(qid)
        if q not in freezes:
            continue
        bound = freezes[q] + timedelta(days=at_days)
        when = parse_iso(str(price_time))
        dated = parse_iso(str(published)) if published else when
        if when > bound or dated > bound:
            out[q] = LATE_PRICE
            continue
        if isinstance(out.get(q), LaterPrice) or out.get(q) == LATE_PRICE:
            continue
        out[q] = LaterPrice(float(p), when)
    return out


@dataclass(frozen=True)
class Row:
    """One instance of one pair: both forecasts, the outcome, the later price."""

    key: str
    market: str
    t14: datetime
    known_at: datetime
    outcome: int
    a: float
    b: float
    q: float

    @property
    def d(self) -> float:
        return (self.a - self.outcome) ** 2 - (self.b - self.outcome) ** 2

    @property
    def s(self) -> float:
        return (self.a - self.q) ** 2 - (self.b - self.q) ** 2

    @property
    def days_saved(self) -> int:
        return (self.known_at.date() - self.t14.date()).days


@dataclass(frozen=True)
class Candidate:
    """An instance a pair would score, before eligibility."""

    key: str
    market: str
    source: str
    question_id: int
    question_set: str
    freeze: datetime
    outcome: int
    a: float
    b: float


def eligible(
    candidates: Sequence[Candidate],
    known: dict[str, datetime | None],
    prices: dict[str, dict[int, LaterPrice | str]],
    left_out: Counter[str],
) -> list[Row]:
    """Registration item 2, applied in its order; every exclusion is counted."""
    rows: list[Row] = []
    for c in candidates:
        t14 = c.freeze + timedelta(days=AT_DAYS)
        if c.source not in PRICED_PLATFORMS:
            left_out[UNREADABLE] += 1
            continue
        at = known.get(c.market)
        if at is None:
            left_out[UNDATED] += 1
            continue
        if at <= t14:
            left_out[RESOLVED] += 1
            continue
        price = prices.get(c.question_set, {}).get(c.question_id, NO_PRICE)
        if isinstance(price, str):
            left_out[price] += 1
            continue
        rows.append(Row(c.key, c.market, t14, at, c.outcome, c.a, c.b, price.probability))
    return rows


# -- pair (a): C4 ---------------------------------------------------------------------


def _set_questions(root: Path, question_set: str, released: date) -> list[FBQuestion]:
    return load_set(
        root / FORECASTBENCH / f"{question_set}-llm.subset.json",
        root / FORECASTBENCH / f"{question_set}_resolution_set.subset.json",
        released=released,
    ).kept


def c4_candidates(root: Path) -> tuple[list[Candidate], int]:
    """W's instances with Augur's raw forecast and the base rate, and C4's count outside W."""
    from augur.earlyread import items  # the W M12 and M19 build, imported late (no cycle)

    corpus = load_corpus(root)
    w = items(corpus)
    fb: dict[str, FBQuestion] = {}
    for qs in SETS:
        for q in _set_questions(root, qs, RELEASED):
            fb[f"{qs}:{q.source}:{q.fb_id}"] = q
    out: list[Candidate] = []
    for it in w:
        i = it.instance
        q = fb[i.key]
        out.append(
            Candidate(
                key=i.key,
                market=i.market,
                source=i.source,
                question_id=q.question_id,
                question_set=i.question_set,
                freeze=q.freeze_datetime,
                outcome=i.outcome,
                a=it.augur,
                b=it.base_rate,
            )
        )
    return out, len(corpus) - len(w)


# -- pair (b): C2, and the control ------------------------------------------------------


def market_readers(path: Path, tournament: str) -> set[int]:
    """Questions on which an arm's run admitted a ``markets`` source."""
    if not path.exists():
        return set()
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        return {
            int(q)
            for (q,) in conn.execute(
                "SELECT DISTINCT su.question_id FROM source_uses su "
                "JOIN runs r ON r.run_id = su.run_id JOIN sources s ON s.source_id = su.source_id "
                "WHERE r.tournament = ? AND su.admitted = 1 AND s.searcher = 'markets'",
                (tournament,),
            )
        }


@dataclass(frozen=True)
class C2Arms:
    questions: list[FBQuestion]
    """The questions M7's ``score_q3`` scores, in its order."""
    arms: dict[str, dict[int, float]]
    read_market: dict[str, set[int]]


def c2_arms(root: Path) -> C2Arms:
    """M7's arms on C2, combined as ``augur.q3.score_q3`` combines them."""
    path = {k: root / p for k, (p, _) in C2_ARMS.items()}
    name = {k: t for k, (_, t) in C2_ARMS.items()}
    ordered = sorted(_set_questions(root, C2_SET, date.min), key=lambda q: q.question_id)
    ordered = ordered[:C2_SAMPLE]
    n_agg = forecasts(path["none"], name["none"])
    o_agg = forecasts(path["onepass"], name["onepass"])
    d2_agg = forecasts(path["twopass"], name["twopass"])
    first = members(path["onepass"], name["onepass"])
    more = members(path["draws"], name["draws"])
    other = members(path["second"], name["second"])
    nine: dict[int, list[float]] = {}
    for q in ordered:
        ms = {**first.get(q.question_id, {}), **more.get(q.question_id, {})}
        answered = [ms[m] for m in range(9) if m in ms]
        if len(answered) >= 8 and all(m in ms for m in range(3)):
            nine[q.question_id] = answered
    common = [
        q
        for q in ordered
        if q.question_id in n_agg
        and q.question_id in o_agg
        and q.question_id in d2_agg
        and q.question_id in nine
        and len(other.get(q.question_id, {})) >= 3
    ]
    ids = [q.question_id for q in common]
    arms = {
        "D0": {i: n_agg[i] for i in ids},
        "D1": {i: o_agg[i] for i in ids},
        "D2": {i: d2_agg[i] for i in ids},
        "5 draws": {i: combined(nine[i][:5]) for i in ids},
        "9 draws": {i: combined(nine[i][:9]) for i in ids},
    }
    onepass = market_readers(path["onepass"], name["onepass"])
    draws = market_readers(path["draws"], name["draws"])
    read = {
        "D0": market_readers(path["none"], name["none"]),
        "D1": onepass,
        "D2": market_readers(path["twopass"], name["twopass"]),
        "5 draws": onepass | draws,
        "9 draws": onepass | draws,
    }
    return C2Arms(common, arms, read)


def _candidate(q: FBQuestion, a: float, b: float, question_set: str = C2_SET) -> Candidate:
    return Candidate(
        key=f"{question_set}:{q.source}:{q.fb_id}",
        market=f"{q.source}:{q.fb_id}",
        source=q.source,
        question_id=q.question_id,
        question_set=question_set,
        freeze=q.freeze_datetime,
        outcome=q.outcome,
        a=a,
        b=b,
    )


def control_candidates(root: Path) -> list[Candidate]:
    """M5's arm (d) (the freeze price as the only source) and arm (b), on C2's set."""
    d = forecasts(root / CONTROL_LEDGER, C2_TOURNAMENT + WITH_PRICES_SUFFIX)
    b = forecasts(root / C2_ARMS["none"][0], C2_TOURNAMENT)
    qs = _set_questions(root, C2_SET, date.min)
    return [
        _candidate(q, d[q.question_id], b[q.question_id])
        for q in qs
        if q.question_id in d and q.question_id in b
    ]


# -- the quantities ---------------------------------------------------------------------


def _r(x: float, digits: int = 4) -> float:
    return round(x, digits) + 0.0


def _est(values: Sequence[float], clusters: Sequence[Hashable]) -> dict[str, Any]:
    e = clustered_bootstrap(
        values, clusters, resamples=DEFAULT_RESAMPLES, seed=DEFAULT_SEED, level=LEVEL
    )
    return {
        "mean": _r(e.mean),
        "low": _r(e.low),
        "high": _r(e.high),
        "mde": e.mde,
        "n": e.n,
        "exact": (e.mean, e.low, e.high),
    }


def sd_ratio(rows: Sequence[Row]) -> tuple[float, float, float]:
    """SD(s) / SD(d) and its 90% interval from resampling markets (item 5)."""
    sd_d = statistics.stdev(r.d for r in rows)
    if sd_d == 0:
        raise SurrogateError("every outcome difference is equal: no ratio of spreads exists")
    point = statistics.stdev(r.s for r in rows) / sd_d
    groups: dict[str, list[Row]] = {}
    for r in rows:
        groups.setdefault(r.market, []).append(r)
    keys = list(groups)
    rng = random.Random(DEFAULT_SEED)
    ratios: list[float] = []
    for _ in range(DEFAULT_RESAMPLES):
        pick = [r for k in rng.choices(keys, k=len(keys)) for r in groups[k]]
        spread = statistics.stdev(r.d for r in pick) if len(pick) > 1 else 0.0
        if spread > 0:
            ratios.append(statistics.stdev(r.s for r in pick) / spread)
    ratios.sort()
    m = len(ratios)
    alpha = (1.0 - LEVEL) / 2.0
    low = ratios[min(m - 1, max(0, math.floor(alpha * m)))]
    high = ratios[min(m - 1, max(0, math.ceil((1.0 - alpha) * m) - 1))]
    return point, low, high


def n_needed(n: int, mde: float) -> int:
    """The n at which this design's MDE would be :data:`TARGET` (item 5)."""
    return math.ceil(n * (mde / TARGET) ** 2)


def score(rows: Sequence[Row], left_out: Counter[str], minimum: int) -> dict[str, Any]:
    out: dict[str, Any] = {
        "n": len(rows),
        "markets": len({r.market for r in rows}),
        "left_out": {k: left_out[k] for k in (*REASONS, READ_MARKET) if left_out[k]},
        "readable": len(rows) >= minimum,
    }
    if len(rows) < 2 or len({r.market for r in rows}) < 2:
        return out
    clusters = [r.market for r in rows]
    d = _est([r.d for r in rows], clusters)
    s = _est([r.s for r in rows], clusters)
    gap = _est([r.s - r.d for r in rows], clusters)
    ratio, lo, hi = sd_ratio(rows)
    days = [r.days_saved for r in rows]
    out.update(
        {
            "outcome": {k: d[k] for k in ("mean", "low", "high")},
            "surrogate": {k: s[k] for k in ("mean", "low", "high")},
            "gap": {k: gap[k] for k in ("mean", "low", "high")},
            "sd_outcome": _r(statistics.stdev(r.d for r in rows)),
            "sd_surrogate": _r(statistics.stdev(r.s for r in rows)),
            "sd_ratio": {"point": _r(ratio, 3), "low": _r(lo, 3), "high": _r(hi, 3)},
            "n_needed": {
                "outcome": n_needed(len(rows), d["mde"]),
                "surrogate": n_needed(len(rows), s["mde"]),
            },
            "days_saved": {
                "median": statistics.median(days),
                "min": min(days),
                "max": max(days),
                "last": (
                    max(r.known_at for r in rows).date() - max(r.t14 for r in rows).date()
                ).days,
            },
            "last_t14": max(r.t14 for r in rows).date().isoformat(),
            "last_known": max(r.known_at for r in rows).date().isoformat(),
            # What the verdicts read: unrounded, so a value at a bound is not decided by display.
            "exact": {
                "outcome_mean": d["exact"][0],
                "surrogate_mean": s["exact"][0],
                "gap_low": gap["exact"][1],
                "gap_high": gap["exact"][2],
                "sd_ratio": ratio,
            },
        }
    )
    return out


# -- the hypotheses ---------------------------------------------------------------------


def _verdict(ok: bool) -> str:
    return "held" if ok else "failed"


def hypotheses(primary: dict[str, Any], c2: dict[str, dict[str, Any]]) -> dict[str, dict[str, str]]:
    """P80 to P83 as items 6 to 10 of the registration word them."""
    out: dict[str, dict[str, str]] = {}
    if not primary["readable"] or "gap" not in primary:
        why = f"not readable: {primary['n']} eligible instances, fewer than {MIN_PRIMARY}"
        return {p: {"verdict": "not readable", "why": why} for p in ("P80", "P81", "P82")} | {
            "P83": _p83(c2)
        }
    d, s, gap = primary["outcome"]["mean"], primary["surrogate"]["mean"], primary["gap"]
    x = primary["exact"]
    same = (x["outcome_mean"] > 0 and x["surrogate_mean"] > 0) or (
        x["outcome_mean"] < 0 and x["surrogate_mean"] < 0
    )
    inside = x["gap_low"] <= 0 <= x["gap_high"]
    out["P80"] = {
        "verdict": _verdict(same and inside),
        "why": f"outcome {d:+.4f}, surrogate {s:+.4f} ({'same' if same else 'different'} sign); "
        f"gap {gap['mean']:+.4f} [{gap['low']:+.4f}, {gap['high']:+.4f}] "
        f"({'includes' if inside else 'excludes'} 0)",
    }
    ratio = primary["sd_ratio"]["point"]
    out["P81"] = {
        "verdict": _verdict(x["sd_ratio"] <= RATIO_BOUND),
        "why": f"SD(s) / SD(d) = {ratio:.3f} against at most {RATIO_BOUND:.2f}",
    }
    ns, nd = primary["n_needed"]["surrogate"], primary["n_needed"]["outcome"]
    out["P82"] = {
        "verdict": _verdict(ns <= N_BOUND * nd),
        "why": f"n for 0.01: {ns:,} under s against {nd:,} under d (bound {N_BOUND * nd:,.0f})",
    }
    out["P83"] = _p83(c2)
    return out


def _p83(c2: dict[str, dict[str, Any]]) -> dict[str, str]:
    parts: list[str] = []
    readable = True
    wide = True
    for name, t in c2.items():
        if not t["readable"] or "gap" not in t:
            readable = False
            parts.append(f"{name} not readable (n = {t['n']})")
            continue
        g, x = t["gap"], t["exact"]
        w = not (x["gap_low"] >= -GAP_BAND and x["gap_high"] <= GAP_BAND)
        wide = wide and w
        parts.append(f"{name} [{g['low']:+.4f}, {g['high']:+.4f}]")
    if not readable:
        return {"verdict": "not readable", "why": "; ".join(parts)}
    return {"verdict": _verdict(wide), "why": "; ".join(parts)}


# -- the snapshot -----------------------------------------------------------------------


def snapshot(root: Path) -> dict[str, Any]:
    """Every registered quantity, from the committed ledgers and files only."""
    known = known_times(root)
    if not (root / PRICES_LEDGER).exists():
        raise SurrogateError(
            f"no {PRICES_LEDGER}; run make backtest-surrogate to record the later prices first"
        )
    freezes: dict[str, dict[int, datetime]] = {}
    for qs in SETS:
        freezes[qs] = {q.question_id: q.freeze_datetime for q in _set_questions(root, qs, date.min)}
    prices = {qs: later_prices(root / PRICES_LEDGER, qs, freezes[qs]) for qs in SETS}

    primary_out: Counter[str] = Counter()
    cands, outside = c4_candidates(root)
    primary_out[NOT_IN_PAIR] = outside
    primary_rows = eligible(cands, known, prices, primary_out)
    primary = score(primary_rows, primary_out, MIN_PRIMARY)
    primary["sources"] = dict(Counter(r.market.split(":", 1)[0] for r in primary_rows))

    arms = c2_arms(root)
    c2: dict[str, dict[str, Any]] = {}
    for label, a, b in C2_PAIRS:
        left: Counter[str] = Counter()
        kept: list[Candidate] = []
        for q in arms.questions:
            if q.question_id in arms.read_market[a] | arms.read_market[b]:
                left[READ_MARKET] += 1
                continue
            kept.append(_candidate(q, arms.arms[a][q.question_id], arms.arms[b][q.question_id]))
        rows = eligible(kept, known, prices, left)
        c2[label] = score(rows, left, MIN_C2) | {"a": a, "b": b, "of": len(arms.questions)}

    ctl: Counter[str] = Counter()
    control_rows = eligible(control_candidates(root), known, prices, ctl)
    control = score(control_rows, ctl, MIN_C2)

    priced = {qs: sum(1 for v in prices[qs].values() if isinstance(v, LaterPrice)) for qs in SETS}
    return {
        "registration": "PLAN.md, m23-registration",
        "at_days": AT_DAYS,
        "level": LEVEL,
        "resamples": DEFAULT_RESAMPLES,
        "seed": DEFAULT_SEED,
        "prices_recorded": priced,
        "primary": primary,
        "c2": c2,
        "control": control,
        "hypotheses": hypotheses(primary, c2),
    }


def dumps(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=1, sort_keys=True, default=_json) + "\n"


def _json(value: object) -> object:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    raise TypeError(f"{type(value).__name__} is not JSON")


# -- a pair from another ledger (reported, never written) --------------------------------


def ledger_pair(
    root: Path,
    ledgers: Sequence[Path],
    arm_a: str,
    arm_b: str,
    *,
    prices_path: Path,
    today: date,
) -> dict[str, Any]:
    """Two backtest arms of one ForecastBench set, on both endpoints (reported, not written).

    ``ledgers`` holds both arms (one path) or arm A's then arm B's (two).
    Every path is checked against the refusal (item 10) before any forecast
    is read.
    """
    if len(ledgers) not in (1, 2):
        raise SurrogateError("give one ledger holding both arms, or one ledger per arm")
    guard([*ledgers, prices_path], today)
    matches = [re.match(r"forecastbench:(\d{4}-\d{2}-\d{2})-llm\.json", t) for t in (arm_a, arm_b)]
    found = {m.group(1) for m in matches if m is not None}
    if len(found) != 1 or any(m is None for m in matches):
        raise SurrogateError(
            "both arms must be ForecastBench tournaments of one set, such as "
            "forecastbench:2026-06-21-llm.json and forecastbench:2026-06-21-llm.json+onepass"
        )
    (qs,) = found
    a = forecasts(ledgers[0], arm_a)
    b = forecasts(ledgers[-1], arm_b)
    if not a or not b:
        empty = arm_a if not a else arm_b
        raise SurrogateError(f"no aggregate forecast of {empty!r} in the ledger given for it")
    questions = _set_questions(root, qs, date.min)
    freezes = {q.question_id: q.freeze_datetime for q in questions}
    prices = {qs: later_prices(prices_path, qs, freezes)}
    left: Counter[str] = Counter()
    cands: list[Candidate] = []
    for q in questions:
        if q.question_id not in a or q.question_id not in b:
            left[NOT_IN_PAIR] += 1
            continue
        cands.append(_candidate(q, a[q.question_id], b[q.question_id], qs))
    rows = eligible(cands, known_times(root), prices, left)
    return score(rows, left, MIN_C2) | {"a": arm_a, "b": arm_b}


PORT_MIN = 30
"""M27's item 13: the port's reading is not readable below this many scored instances."""


def outcome_pair(
    root: Path,
    ledgers: Sequence[Path],
    arm_a: str,
    arm_b: str,
    *,
    today: date,
    sets: tuple[Path, Path] | None = None,
) -> dict[str, Any]:
    """Two arms of one ForecastBench set on every resolved question both forecast (M27, P106).

    The outcome endpoint of ``m27-registration`` item 13: the mean of
    Brier(A) − Brier(B) on each question both arms forecast and the set's
    resolution file resolves, with a 90% interval from 10,000 resamples of
    markets (seed 20261119); "passes" only if the interval lies wholly
    below 0. Reported, never written; refused like :func:`ledger_pair`.
    ``sets`` is the question file and resolution file of an open set
    (``<date>-llm.open.json``, ``<date>_resolution_set.open.json``); without
    it the committed ``.subset.json`` pair is read.
    """
    if len(ledgers) not in (1, 2):
        raise SurrogateError("give one ledger holding both arms, or one ledger per arm")
    guard([*ledgers, *(sets or ())], today)
    found = {
        m.group(1)
        for m in (
            re.match(r"forecastbench:(\d{4}-\d{2}-\d{2})-llm\.json", t) for t in (arm_a, arm_b)
        )
        if m is not None
    }
    if len(found) != 1:
        raise SurrogateError("both arms must be ForecastBench tournaments of one set")
    (qs,) = found
    a = forecasts(ledgers[0], arm_a)
    b = forecasts(ledgers[-1], arm_b)
    if not a or not b:
        raise SurrogateError(f"no aggregate forecast of {arm_a if not a else arm_b!r}")
    pool = (
        _set_questions(root, qs, date.min)
        if sets is None
        else load_set(sets[0], sets[1], released=date.min).kept
    )
    questions = [q for q in pool if q.question_id in a and q.question_id in b]
    diffs = [
        (a[q.question_id] - q.outcome) ** 2 - (b[q.question_id] - q.outcome) ** 2 for q in questions
    ]
    out: dict[str, Any] = {
        "a": arm_a,
        "b": arm_b,
        "endpoint": "the outcome",
        "n": len(diffs),
        "readable": len(diffs) >= PORT_MIN,
    }
    if len(diffs) >= 2:
        e = _est(diffs, [f"{q.source}:{q.fb_id}" for q in questions])
        out["difference"] = {k: e[k] for k in ("mean", "low", "high")}
        out["passes"] = out["readable"] and e["exact"][2] < 0
    return out

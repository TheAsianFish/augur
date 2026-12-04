"""M24: a numeric anchor from the series a question resolves on (no model).

PLAN.md registers the arm before it was built (the ``m24-registration``
block); this module is that text in code, the pure part of it: the registry,
which titles it reaches, the CDF the arm builds from dated values, and how a
built CDF is scored. Fetching values and outcomes is :mod:`augur.anchorfetch`;
the live reference row is :mod:`augur.anchorlive`.

The rule, in one line: the last value dated at or before the question opened,
plus the empirical distribution of that series' own changes over the same
horizon, placed on Metaculus's CDF with at least 2% beyond each open bound
and no tail widening. After nostreambot's ``docs/numeric_pipeline.md`` (MIT,
credited in NOTICE).

A title is *reached* by the first rule that matches it, in the registry's
order: *quoted* (M12's ``match_series``, then three futures aliases),
*vintaged* (a US print read from ALFRED) and *counter* (a page read through
Wayback captures). Reach is a property of the title alone, offline and
deterministic; whether the arm then *forecasts* depends on the values it can
date before the open.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from augur.distributions import Scaling, cdf_from_percentiles, quantile, validate_cdf
from augur.errors import ConfigError
from augur.research.series import _dates_in, match_series
from augur.research.source import Source
from augur.score import baseline_score, bucket_index, pmf_from_cdf
from augur.statarm import empirical_quantile, horizon

REPO = Path(__file__).resolve().parents[1]
_IN_REPO = REPO / "data" / "anchor" / "registry.json"
REGISTRY_PATH = (
    _IN_REPO if _IN_REPO.exists() else Path(__file__).resolve().parent / "anchor_registry.json"
)
"""The repository's copy, or the one an installed wheel carries (the same bytes, hash-checked)."""
REGISTRY_SHA256 = "4f4f82fdb4b9a2fec8da828e2b78d5ceba4e475d22c3ccfd70e3479cf759062b"
"""The registered registry (PLAN.md, ``m24-registration`` item 1)."""

ANCHOR = "anchor"
"""The reference forecaster's name in the ledger."""

DAILY_WINDOW_DAYS = 730
"""Daily series (quoted, counters): the changes of the 730 days before the last value."""
PERIODIC_WINDOW_DAYS = 3653
"""Monthly and quarterly series: the changes of the ten years before the last value."""
MIN_CHANGES = 20
"""Fewer past h-step changes than this and the arm abstains."""
LEVELS: tuple[float, ...] = (
    0.01,
    0.025,
    0.05,
    0.1,
    0.2,
    0.3,
    0.4,
    0.5,
    0.6,
    0.7,
    0.8,
    0.9,
    0.95,
    0.975,
    0.99,
)
"""The empirical quantiles passed to ``cdf_from_percentiles``."""
OPEN_BOUND_FLOOR = 0.02
"""The least mass beyond each open bound."""
BAND = (0.1, 0.9)
"""The band whose coverage is reported."""

Rule = Literal["quoted", "vintaged", "counter"]
Change = Literal["log", "diff"]
Frequency = Literal["daily", "calendar", "monthly", "quarterly"]
CLASSES: tuple[str, ...] = (
    "quoted",
    "us-macro",
    "non-us-macro",
    "keyless-api",
    "counter-page",
    "one-off",
)


# -- the registry -----------------------------------------------------------------------


@dataclass(frozen=True)
class Alias:
    name: str
    symbol: str
    requires: tuple[re.Pattern[str], ...]


@dataclass(frozen=True)
class Vintaged:
    name: str
    series: str
    transform: Literal["level", "yoy", "mom", "diff"]
    frequency: Literal["monthly", "quarterly"]
    requires: tuple[re.Pattern[str], ...]
    rejects: tuple[re.Pattern[str], ...]


@dataclass(frozen=True)
class Counter:
    family: str
    name: str
    url: str
    parser: str
    requires: tuple[re.Pattern[str], ...]


@dataclass(frozen=True)
class Registry:
    aliases: tuple[Alias, ...]
    vintaged: tuple[Vintaged, ...]
    counters: tuple[Counter, ...]
    classes: Mapping[int, str]
    snapshots: tuple[str, ...]
    rounds: tuple[str, ...]
    sha256: str


def _patterns(raw: Sequence[str]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p) for p in raw)


def load_registry(
    path: Path = REGISTRY_PATH, *, expected: str | None = REGISTRY_SHA256
) -> Registry:
    """The registry at ``path``, refused unless its SHA-256 is the registered one."""
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected is not None and digest != expected:
        raise ConfigError(
            f"{path} has SHA-256 {digest}, not the registered {expected}: the registry is "
            "frozen by PLAN.md's m24-registration; restore it from git"
        )
    data: dict[str, Any] = json.loads(raw)
    return Registry(
        aliases=tuple(
            Alias(a["name"], a["symbol"], _patterns(a["requires"]))
            for a in data["quoted"]["aliases"]
        ),
        vintaged=tuple(
            Vintaged(
                v["name"],
                v["series"],
                v["transform"],
                v["frequency"],
                _patterns(v["requires"]),
                _patterns(v["rejects"]),
            )
            for v in data["alfred"]
        ),
        counters=tuple(
            Counter(c["family"], c["name"], c["url"], c["parser"], _patterns(c["requires"]))
            for c in data["counters"]
        ),
        classes={int(k): str(v) for k, v in data["classes"]["in_sample"].items()},
        snapshots=tuple(data["in_sample_snapshots"]),
        rounds=tuple(data["in_sample_rounds"]),
        sha256=digest,
    )


# -- matching titles --------------------------------------------------------------------


@dataclass(frozen=True)
class Match:
    """A title the registry reaches: which rule, which series, which target."""

    rule: Rule
    key: str
    """The series: a Yahoo symbol or query, a FRED id, or a counter family."""
    label: str
    target: date
    """The day (quoted, counter) or the first day of the period (vintaged)."""
    change: Change
    frequency: Frequency
    transform: str = "level"
    url: str = ""
    parser: str = ""
    resolve: bool = False
    """A quoted ticker whose Yahoo symbol needs a lookup (M12's ``resolve``)."""

    def describe(self) -> str:
        return f"{self.rule} {self.key} ({self.label}), target {self.target.isoformat()}"


_MONTH_NAMES = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
_QUARTER = re.compile(r"\bQ([1-4])\s*(?:of\s+)?(\d{4})\b", re.IGNORECASE)
_ORDINAL_QUARTER = re.compile(
    r"\b(first|second|third|fourth)\s+quarter\s+(?:of\s+)?(\d{4})\b", re.IGNORECASE
)
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_MONTH_YEAR = re.compile(
    r"\b(" + "|".join(n.capitalize() for n in _MONTH_NAMES) + r")\s+(\d{4})\b", re.IGNORECASE
)
_MONTH_RE = "|".join(n.capitalize() for n in _MONTH_NAMES)
_NIGHT_DM = re.compile(
    rf"\b(\d{{1,2}})\s*[–-]\s*(\d{{1,2}})\s+({_MONTH_RE})\s*,?\s+(\d{{4}})\b", re.IGNORECASE
)
_NIGHT_MD = re.compile(
    rf"\b({_MONTH_RE})\s+(\d{{1,2}})\s*[–-]\s*(\d{{1,2}})\s*,?\s+(\d{{4}})\b", re.IGNORECASE
)


def target_period(title: str, frequency: str) -> date | None:
    """The first day of the quarter or month the title names, or ``None``."""
    if frequency == "quarterly":
        m = _QUARTER.search(title)
        if m:
            return date(int(m.group(2)), 3 * int(m.group(1)) - 2, 1)
        o = _ORDINAL_QUARTER.search(title)
        if o:
            return date(int(o.group(2)), 3 * _ORDINALS[o.group(1).lower()] - 2, 1)
        return None
    found = _MONTH_YEAR.search(title)
    if found is None:
        return None
    return date(int(found.group(2)), _MONTH_NAMES[found.group(1).lower()], 1)


def target_day(title: str) -> date | None:
    """The one day a title names; for a night ("29–30 October") its second day."""
    for pattern, order in ((_NIGHT_DM, "dm"), (_NIGHT_MD, "md")):
        m = pattern.search(title)
        if m:
            if order == "dm":
                day, month, year = int(m.group(2)), m.group(3), int(m.group(4))
            else:
                day, month, year = int(m.group(3)), m.group(1), int(m.group(4))
            try:
                return date(year, _MONTH_NAMES[month.lower()], day)
            except ValueError:
                return None
    days = _dates_in(title)
    return next(iter(days)) if len(days) == 1 else None


def _all(patterns: Sequence[re.Pattern[str]], title: str) -> bool:
    return all(p.search(title) for p in patterns)


def match_title(title: str, registry: Registry) -> Match | None:
    """The registry's rule for ``title`` (numeric and discrete questions), or ``None``."""
    quoted = match_series(title)
    if quoted is not None:
        return Match(
            "quoted",
            quoted.symbol or quoted.query,
            quoted.query,
            quoted.target,
            "log",
            "daily",
            resolve=quoted.symbol is None,
        )
    day = target_day(title)
    for alias in registry.aliases:
        if _all(alias.requires, title) and day is not None:
            return Match("quoted", alias.symbol, alias.name, day, "log", "daily")
    for v in registry.vintaged:
        if _all(v.requires, title) and not any(r.search(title) for r in v.rejects):
            period = target_period(title, v.frequency)
            if period is None:
                return None
            return Match(
                "vintaged", v.series, v.name, period, "diff", v.frequency, transform=v.transform
            )
    for c in registry.counters:
        if _all(c.requires, title):
            if day is None:
                return None
            return Match(
                "counter", c.family, c.name, day, "diff", "calendar", url=c.url, parser=c.parser
            )
    return None


# -- what a fetcher returns -------------------------------------------------------------


@dataclass(frozen=True)
class Fetched:
    """A series' values dated at or before ``as_of`` and the one source that carries them.

    ``values`` are in the title's units, oldest first (a vintaged series is
    already transformed). ``source`` is written to the ledger and admitted
    through the leakage gate before :func:`anchor_cdf` reads ``values``.
    """

    values: tuple[tuple[date, float], ...]
    source: Source


class ValueSource(Protocol):
    """Fetches a matched series as of an instant (:mod:`augur.anchorfetch`)."""

    async def fetch(self, match: Match, as_of: datetime) -> Fetched: ...


# -- the vintaged transforms ------------------------------------------------------------


def _shift(d: date, months: int) -> date:
    total = d.year * 12 + d.month - 1 + months
    return date(total // 12, total % 12 + 1, 1)


def transform_series(
    values: Sequence[tuple[date, float]], transform: str, frequency: str
) -> list[tuple[date, float]]:
    """A vintage's levels as the title's quantity (percentages for ``yoy`` and ``mom``)."""
    if transform == "level":
        return list(values)
    step = 3 if frequency == "quarterly" else 1
    lag = {"yoy": 12, "mom": step, "diff": step}[transform]
    by_day = dict(values)
    out: list[tuple[date, float]] = []
    for d, v in values:
        prior = by_day.get(_shift(d, -lag))
        if prior is None:
            continue
        if transform == "diff":
            out.append((d, v - prior))
        elif prior != 0:
            out.append((d, 100.0 * (v / prior - 1.0)))
    return out


def periods_between(a: date, b: date, frequency: str) -> int:
    months = (b.year - a.year) * 12 + (b.month - a.month)
    return months // 3 if frequency == "quarterly" else months


# -- the CDF ----------------------------------------------------------------------------


@dataclass(frozen=True)
class AnchorForecast:
    cdf: tuple[float, ...]
    last: float
    last_day: date
    h: int
    changes: int
    detail: str
    percentiles: tuple[tuple[float, float], ...] = field(default=())


@dataclass(frozen=True)
class AnchorAbstain:
    reason: str


AnchorArm = AnchorForecast | AnchorAbstain


def _window(values: Sequence[tuple[date, float]], days: int) -> list[tuple[date, float]]:
    last = values[-1][0]
    return [(d, v) for d, v in values if (last - d).days <= days]


def step_changes(
    values: Sequence[tuple[date, float]], match: Match, target: date
) -> tuple[int, list[float]]:
    """``(h, changes)``: the horizon to ``target`` and every h-step change in the window."""
    last_day = values[-1][0]
    if match.frequency == "daily":
        h = horizon(values, target)
        win = [v for _, v in _window(values, DAILY_WINDOW_DAYS)]
        if match.change == "log":
            if any(v <= 0 for v in win):
                return h, []
            return h, [math.log(win[i + h] / win[i]) for i in range(len(win) - h)]
        return h, [win[i + h] - win[i] for i in range(len(win) - h)]
    if match.frequency == "calendar":
        h = (target - last_day).days
        by_cal = dict(_window(values, DAILY_WINDOW_DAYS))
        return h, [
            by_cal[d + timedelta(days=h)] - v
            for d, v in sorted(by_cal.items())
            if d + timedelta(days=h) in by_cal
        ]
    h = periods_between(last_day, target, match.frequency)
    periodic = _window(values, PERIODIC_WINDOW_DAYS)
    by_period = dict(periodic)
    months = 3 * h if match.frequency == "quarterly" else h
    return h, [
        by_period[_shift(d, months)] - v for d, v in periodic if _shift(d, months) in by_period
    ]


def floor_open_bounds(cdf: Sequence[float], scaling: Scaling) -> list[float]:
    """Move the CDF affinely so each open bound holds at least :data:`OPEN_BOUND_FLOOR`."""
    lo, hi = float(cdf[0]), float(cdf[-1])
    new_lo = max(lo, OPEN_BOUND_FLOOR) if scaling.open_lower_bound else lo
    new_hi = min(hi, 1.0 - OPEN_BOUND_FLOOR) if scaling.open_upper_bound else hi
    if (new_lo, new_hi) == (lo, hi) or hi <= lo:
        return [float(v) for v in cdf]
    scale = (new_hi - new_lo) / (hi - lo)
    out = [round(new_lo + (float(v) - lo) * scale, 10) for v in cdf]
    out[0], out[-1] = new_lo, new_hi
    return out


def anchor_cdf(values: Sequence[tuple[date, float]], match: Match, scaling: Scaling) -> AnchorArm:
    """The registered CDF from admitted ``values`` (oldest first), or why the arm abstains."""
    if not values:
        return AnchorAbstain(f"{match.key}: no value dated at or before the open")
    last_day, last = values[-1]
    if match.target <= last_day:
        return AnchorAbstain(
            f"{match.key}: the target {match.target} is not after the last value ({last_day})"
        )
    if not scaling.range_min <= last <= scaling.range_max:
        return AnchorAbstain(
            f"{match.key}: the last value {last:g} is outside the question's range "
            f"[{scaling.range_min:g}, {scaling.range_max:g}]"
        )
    h, changes = step_changes(values, match, match.target)
    if len(changes) < MIN_CHANGES:
        return AnchorAbstain(
            f"{match.key}: {len(changes)} past {h}-step changes, fewer than {MIN_CHANGES}"
        )
    cs = sorted(changes)

    def at(level: float) -> float:
        c = empirical_quantile(cs, level)
        return last * math.exp(c) if match.change == "log" else last + c

    pairs = [(lv, at(lv)) for lv in LEVELS]
    cdf = floor_open_bounds(cdf_from_percentiles(pairs, scaling), scaling)
    errors = validate_cdf(cdf, scaling)
    if errors:
        return AnchorAbstain(f"{match.key}: the CDF is not one Metaculus accepts ({errors[0]})")
    shown = tuple((lv, quantile(cdf, scaling, lv)) for lv in (0.1, 0.5, 0.9))
    unit = "log changes" if match.change == "log" else "changes"
    detail = (
        f"{match.label} ({match.key}): last value {last:g} on {last_day}, {h}-step {unit} "
        f"to {match.target} from {len(cs)} past windows; 10/50/90% "
        f"{shown[0][1]:.4g} / {shown[1][1]:.4g} / {shown[2][1]:.4g}"
    )
    return AnchorForecast(tuple(cdf), last, last_day, h, len(cs), detail, shown)


# -- scoring ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Scored:
    baseline: float
    in_band: bool
    bucket: int


def score_outcome(cdf: Sequence[float], scaling: Scaling, outcome: float, qtype: str) -> Scored:
    """Metaculus's baseline score of ``cdf`` at ``outcome`` and whether it is in the band."""
    bucket = bucket_index(repr(float(outcome)), scaling)
    p = pmf_from_cdf([float(v) for v in cdf])[bucket]
    score = baseline_score(qtype, p, bucket=bucket, scaling=scaling)
    lo = quantile(cdf, scaling, BAND[0])
    hi = quantile(cdf, scaling, BAND[1])
    return Scored(score, lo <= outcome <= hi, bucket)

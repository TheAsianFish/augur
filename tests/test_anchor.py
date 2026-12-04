"""M24's pure part: the registry, which titles it reaches, the CDF and its scoring.

Offline and deterministic: the in-sample titles are read from the committed
standings snapshots the registry names; every series is synthetic.
"""

from __future__ import annotations

import itertools
import json
import math
import random
import statistics
from datetime import date, timedelta
from pathlib import Path

import pytest

from augur.anchor import (
    LEVELS,
    AnchorAbstain,
    AnchorForecast,
    Match,
    Registry,
    anchor_cdf,
    floor_open_bounds,
    load_registry,
    match_title,
    periods_between,
    score_outcome,
    step_changes,
    target_day,
    target_period,
    transform_series,
)
from augur.distributions import Scaling, cdf_from_percentiles, quantile, validate_cdf
from augur.errors import ConfigError

REPO = Path(__file__).resolve().parents[1]
REGISTRY_FILE = REPO / "data" / "anchor" / "registry.json"

QUOTED = {46126, 46127, 46145, 46176, 46178, 46563, 46564, 46567, 46576, 46595, 46602, 46607}
VINTAGED = {46124, 46132, 46378, 46418}
COUNTER = {46148, 46161, 46381, 46386, 46579, 46604}


@pytest.fixture(scope="module")
def registry() -> Registry:
    return load_registry()


def scaling(
    lo: float = 0.0, hi: float = 100.0, *, open_lo: bool = True, open_hi: bool = True
) -> Scaling:
    return Scaling(range_min=lo, range_max=hi, open_lower_bound=open_lo, open_upper_bound=open_hi)


# -- the registry -------------------------------------------------------------------------


def test_the_committed_registry_loads(registry: Registry) -> None:
    assert len(registry.aliases) == 3
    assert len(registry.vintaged) == 13
    assert {c.family for c in registry.counters} == {"hormuz-crossings", "russia-attack-drones"}
    assert len(registry.classes) == 97


def test_a_registry_with_one_byte_changed_is_refused(tmp_path: Path) -> None:
    raw = REGISTRY_FILE.read_bytes()
    assert b"2026-12-04" in raw
    copy = tmp_path / "registry.json"
    copy.write_bytes(raw.replace(b"2026-12-04", b"2026-12-05", 1))
    with pytest.raises(ConfigError, match="registered"):
        load_registry(path=copy)
    # The same bytes load when no hash is demanded: only the pin refuses.
    assert isinstance(load_registry(path=copy, expected=None), Registry)


def test_an_identical_copy_is_accepted(tmp_path: Path) -> None:
    copy = tmp_path / "registry.json"
    copy.write_bytes(REGISTRY_FILE.read_bytes())
    assert load_registry(path=copy).sha256 == load_registry().sha256


# -- which titles are reached -------------------------------------------------------------


def in_sample_titles(registry: Registry) -> dict[int, str]:
    titles: dict[int, str] = {}
    for snapshot in registry.snapshots:
        for q in json.loads((REPO / snapshot).read_text())["questions"]:
            if q["type"] in ("numeric", "discrete"):
                titles[int(q["post_id"])] = str(q["title"])
    return titles


def test_the_in_sample_titles_reach_22_by_the_registered_rules(registry: Registry) -> None:
    titles = in_sample_titles(registry)
    assert len(titles) == 97
    reached = {pid: m for pid, t in titles.items() if (m := match_title(t, registry))}
    assert len(reached) == 22
    by_rule = {
        rule: {pid for pid, m in reached.items() if m.rule == rule}
        for rule in ("quoted", "vintaged", "counter")
    }
    assert by_rule["quoted"] == QUOTED
    assert by_rule["vintaged"] == VINTAGED
    assert by_rule["counter"] == COUNTER


def test_the_registered_targets_and_series(registry: Registry) -> None:
    titles = in_sample_titles(registry)

    night = match_title(titles[46148], registry)
    assert night is not None
    assert (night.rule, night.key, night.target) == (
        "counter",
        "russia-attack-drones",
        date(2026, 10, 30),
    )
    assert (night.change, night.frequency, night.parser) == ("diff", "calendar", "kpszsu-nights")

    night2 = match_title(titles[46381], registry)
    assert night2 is not None
    assert night2.target == date(2026, 11, 13)

    gdp = match_title(titles[46124], registry)
    assert gdp is not None
    assert (gdp.rule, gdp.target, gdp.frequency) == ("vintaged", date(2026, 7, 1), "quarterly")
    assert gdp.change == "diff"

    ppi = match_title(titles[46418], registry)
    assert ppi is not None
    assert (ppi.key, ppi.transform, ppi.target) == ("PPICOR", "mom", date(2026, 10, 1))

    for pid in QUOTED:
        m = match_title(titles[pid], registry)
        assert m is not None
        assert (m.change, m.frequency) == ("log", "daily")


def test_non_us_cpi_titles_are_not_reached(registry: Registry) -> None:
    for title in (
        "What will Serbia's year-on-year consumer price inflation be in October 2026?",
        "What will the UK CPI year-over-year inflation rate be for October 2026?",
    ):
        assert match_title(title, registry) is None


def test_synthetic_us_cpi_titles(registry: Registry) -> None:
    cpi = match_title(
        "What will the US CPI year-over-year inflation rate be for December 2026 (BLS)?", registry
    )
    assert cpi is not None
    assert (cpi.rule, cpi.key, cpi.transform) == ("vintaged", "CPIAUCNS", "yoy")
    assert (cpi.target, cpi.frequency) == (date(2026, 12, 1), "monthly")

    core = match_title(
        "What will the US core CPI month-over-month change be for November 2026?", registry
    )
    assert core is not None
    assert (core.key, core.transform, core.target) == ("CPILFESL", "mom", date(2026, 11, 1))


def test_a_us_print_without_a_period_is_not_reached(registry: Registry) -> None:
    assert match_title("What will US CPI year-over-year inflation be?", registry) is None


def test_the_futures_aliases_need_the_day(registry: Registry) -> None:
    m = match_title(
        "What will the Brent crude oil futures settlement be on December 10, 2026?", registry
    )
    assert m is not None
    assert (m.rule, m.key, m.target) == ("quoted", "BZ=F", date(2026, 12, 10))
    assert match_title("What will Brent futures settle at next month?", registry) is None


# -- targets ------------------------------------------------------------------------------


def test_target_period_quarter_and_month_forms() -> None:
    assert target_period("advance estimate for Q3 2026", "quarterly") == date(2026, 7, 1)
    assert target_period("growth in Q1 of 2027", "quarterly") == date(2027, 1, 1)
    assert target_period("the fourth quarter of 2026", "quarterly") == date(2026, 10, 1)
    assert target_period("the Second quarter 2026", "quarterly") == date(2026, 4, 1)
    assert target_period("for October 2026", "quarterly") is None
    assert target_period("for october 2026", "monthly") == date(2026, 10, 1)
    assert target_period("for Q3 2026", "monthly") is None


def test_target_day_forms() -> None:
    assert target_day("on the night of October 29–30, 2026") == date(2026, 10, 30)
    assert target_day("on the night of 12–13 November 2026") == date(2026, 11, 13)
    assert target_day("close on Friday, November 27, 2026") == date(2026, 11, 27)
    assert target_day("between November 1, 2026 and November 5, 2026") is None
    assert target_day("on the night of 30–31 November 2026") is None
    assert target_day("some day") is None


def test_periods_between() -> None:
    assert periods_between(date(2026, 1, 1), date(2026, 4, 1), "monthly") == 3
    assert periods_between(date(2026, 1, 1), date(2026, 10, 1), "quarterly") == 3
    assert periods_between(date(2025, 12, 1), date(2026, 2, 1), "monthly") == 2


# -- transforms ---------------------------------------------------------------------------


def test_transform_level_is_the_series_itself() -> None:
    values = [(date(2026, 1, 1), 1.0), (date(2026, 2, 1), 2.0)]
    assert transform_series(values, "level", "monthly") == values


def test_transform_yoy_mom_diff_monthly() -> None:
    values = [
        (date(2025, 1, 1), 100.0),
        (date(2025, 12, 1), 104.0),
        (date(2026, 1, 1), 110.0),
        (date(2026, 2, 1), 112.2),
    ]
    yoy = transform_series(values, "yoy", "monthly")
    assert [d for d, _ in yoy] == [date(2026, 1, 1)]
    assert yoy[0][1] == pytest.approx(10.0)

    mom = transform_series(values, "mom", "monthly")
    assert [d for d, _ in mom] == [date(2026, 1, 1), date(2026, 2, 1)]
    assert mom[0][1] == pytest.approx(100 * (110 / 104 - 1))
    assert mom[1][1] == pytest.approx(2.0)

    diff = transform_series(values, "diff", "monthly")
    assert [v for _, v in diff] == [pytest.approx(6.0), pytest.approx(2.2)]


def test_transform_quarterly_steps_three_months() -> None:
    values = [
        (date(2026, 1, 1), 2.0),
        (date(2026, 4, 1), 3.5),
        (date(2026, 7, 1), 3.0),
    ]
    diff = transform_series(values, "diff", "quarterly")
    assert diff == [(date(2026, 4, 1), 1.5), (date(2026, 7, 1), -0.5)]
    mom = transform_series(values, "mom", "quarterly")
    assert mom[0][0] == date(2026, 4, 1)
    assert mom[0][1] == pytest.approx(75.0)


def test_transform_skips_a_zero_prior_for_percentages() -> None:
    values = [(date(2026, 1, 1), 0.0), (date(2026, 2, 1), 5.0)]
    assert transform_series(values, "mom", "monthly") == []
    assert transform_series(values, "diff", "monthly") == [(date(2026, 2, 1), 5.0)]


# -- the CDF ------------------------------------------------------------------------------


def daily_walk(
    n: int = 900, *, seed: int = 7, sigma: float = 0.01, end: date = date(2026, 11, 9)
) -> list[tuple[date, float]]:
    rng = random.Random(seed)
    x = 100.0
    out = []
    start = end - timedelta(days=n - 1)
    for i in range(n):
        x *= math.exp(rng.gauss(0.0, sigma))
        out.append((start + timedelta(days=i), x))
    return out


def quoted_match(target: date) -> Match:
    return Match("quoted", "X", "Series X", target, "log", "daily")


def test_abstains_on_no_values() -> None:
    out = anchor_cdf([], quoted_match(date(2026, 11, 20)), scaling())
    assert isinstance(out, AnchorAbstain)
    assert "no value dated at or before the open" in out.reason


def test_abstains_when_the_target_is_not_after_the_last_value() -> None:
    values = daily_walk()
    for target in (values[-1][0], values[-1][0] - timedelta(days=3)):
        out = anchor_cdf(values, quoted_match(target), scaling(1.0, 1000.0))
        assert isinstance(out, AnchorAbstain)
        assert "not after the last value" in out.reason


def test_abstains_when_the_last_value_is_outside_the_range() -> None:
    values = daily_walk()
    out = anchor_cdf(values, quoted_match(date(2026, 11, 20)), scaling(0.0, 5.0))
    assert isinstance(out, AnchorAbstain)
    assert "outside the question's range" in out.reason


def test_abstains_with_fewer_than_20_changes() -> None:
    values = daily_walk(18)
    out = anchor_cdf(values, quoted_match(date(2026, 11, 12)), scaling(1.0, 1000.0))
    assert isinstance(out, AnchorAbstain)
    assert "fewer than 20" in out.reason


def test_a_forecast_on_a_long_daily_series_is_valid() -> None:
    values = daily_walk()
    last = values[-1][1]
    sc = scaling(last / 3, last * 3)
    out = anchor_cdf(values, quoted_match(date(2026, 11, 14)), sc)
    assert isinstance(out, AnchorForecast)
    assert validate_cdf(out.cdf, sc) == []
    assert out.cdf[0] >= 0.02 - 1e-9
    assert out.cdf[-1] <= 0.98 + 1e-9
    assert out.last == last
    assert out.last_day == values[-1][0]
    assert out.h == 5
    assert out.changes >= 20
    assert abs(quantile(out.cdf, sc, 0.5) - last) / last < 0.03
    assert [lv for lv, _ in out.percentiles] == [0.1, 0.5, 0.9]
    assert "last value" in out.detail


def test_a_closed_bound_is_not_given_extra_mass() -> None:
    values = daily_walk()
    last = values[-1][1]
    sc = scaling(last / 3, last * 3, open_lo=False, open_hi=False)
    out = anchor_cdf(values, quoted_match(date(2026, 11, 14)), sc)
    assert isinstance(out, AnchorForecast)
    assert out.cdf[0] == pytest.approx(0.0, abs=1e-9)
    assert out.cdf[-1] == pytest.approx(1.0, abs=1e-9)


def test_a_symmetric_walk_is_centred_on_the_last_value() -> None:
    # Alternating +-1% log steps: the changes are symmetric about zero.
    values = []
    x = 100.0
    start = date(2025, 1, 1)
    for i in range(500):
        x *= math.exp(0.01 if i % 2 else -0.01)
        values.append((start + timedelta(days=i), x))
    sc = scaling(50.0, 200.0)
    out = anchor_cdf(values, quoted_match(values[-1][0] + timedelta(days=2)), sc)
    assert isinstance(out, AnchorForecast)
    assert quantile(out.cdf, sc, 0.5) == pytest.approx(out.last, rel=0.01)


def test_the_window_is_the_730_days_before_the_last_value() -> None:
    # Old changes outside the window are not counted: 900 days, h = 1.
    values = daily_walk(900)
    h, changes = step_changes(
        values, quoted_match(values[-1][0] + timedelta(days=1)), values[-1][0] + timedelta(days=1)
    )
    assert h == 1
    assert len(changes) == 730  # 731 values in the window, 730 one-step changes


def test_calendar_changes_count_only_pairs_of_days_both_present() -> None:
    d0 = date(2026, 11, 1)
    # Days 0, 1, 2, 4, 5 (day 3 is missing); h = 2 to day 7.
    present = {0: 10.0, 1: 11.0, 2: 14.0, 4: 20.0, 5: 21.0}
    values = [(d0 + timedelta(days=k), v) for k, v in sorted(present.items())]
    m = Match("counter", "c", "Counter", d0 + timedelta(days=7), "diff", "calendar")
    h, changes = step_changes(values, m, m.target)
    assert h == 2
    # (0,2) and (2,4) only: (1,3), (3,5), (4,6), (5,7) each lack a day.
    assert changes == [4.0, 6.0]
    out = anchor_cdf(values, m, scaling(0.0, 100.0))
    assert isinstance(out, AnchorAbstain)
    assert "2 past 2-step changes" in out.reason


def test_a_calendar_counter_forecasts_from_a_long_series() -> None:
    rng = random.Random(3)
    d0 = date(2026, 1, 1)
    values = [(d0 + timedelta(days=i), 100.0 + rng.randint(-20, 20)) for i in range(300)]
    m = Match("counter", "c", "Counter", values[-1][0] + timedelta(days=1), "diff", "calendar")
    sc = scaling(0.0, 300.0)
    out = anchor_cdf(values, m, sc)
    assert isinstance(out, AnchorForecast)
    assert validate_cdf(out.cdf, sc) == []
    assert out.h == 1
    assert out.changes == 299


def test_a_monthly_vintaged_series_forecasts_with_periods() -> None:
    values = []
    for i in range(130):
        y, mth = divmod(i, 12)
        values.append((date(2016 + y, mth + 1, 1), 3.0 + 0.5 * math.sin(i / 3)))
    last_day = values[-1][0]
    target = date(last_day.year + (last_day.month + 1) // 12, (last_day.month + 1) % 12 + 1, 1)
    m = Match("vintaged", "S", "S", target, "diff", "monthly")
    out = anchor_cdf(values, m, scaling(0.0, 10.0))
    assert isinstance(out, AnchorForecast)
    assert out.h == 2
    assert 100 <= out.changes <= 119


# -- floor_open_bounds --------------------------------------------------------------------


def test_floor_open_bounds_moves_only_when_needed() -> None:
    cdf = [0.05 + 0.9 * i / 10 for i in range(11)]
    assert floor_open_bounds(cdf, scaling()) == cdf


def test_floor_open_bounds_lifts_both_open_bounds_monotonically() -> None:
    cdf = [i / 10 for i in range(11)]
    out = floor_open_bounds(cdf, scaling())
    assert out[0] == pytest.approx(0.02)
    assert out[-1] == pytest.approx(0.98)
    assert all(b >= a for a, b in itertools.pairwise(out))


def test_floor_open_bounds_leaves_a_closed_bound_alone() -> None:
    cdf = [0.99 * i / 10 for i in range(11)]
    out = floor_open_bounds(cdf, scaling(open_lo=False, open_hi=True))
    assert out[0] == 0.0
    assert out[-1] == pytest.approx(0.98)
    assert all(b >= a for a, b in itertools.pairwise(out))
    # One open bound that is already satisfied: nothing moves.
    cdf2 = [0.03 + 0.9 * i / 10 for i in range(11)]
    assert floor_open_bounds(cdf2, scaling()) == cdf2


# -- scoring ------------------------------------------------------------------------------


def tight_cdf(sc: Scaling, centre: float, sd: float) -> list[float]:
    nd = statistics.NormalDist(centre, sd)
    return floor_open_bounds(cdf_from_percentiles([(lv, nd.inv_cdf(lv)) for lv in LEVELS], sc), sc)


def test_an_outcome_at_the_median_scores_positive_and_in_band() -> None:
    sc = scaling()
    cdf = tight_cdf(sc, 50.0, 3.0)
    assert validate_cdf(cdf, sc) == []
    scored = score_outcome(cdf, sc, 50.0, "numeric")
    assert scored.in_band is True
    assert scored.baseline > 0


def test_an_outcome_far_outside_scores_negative_and_out_of_band() -> None:
    sc = scaling()
    cdf = tight_cdf(sc, 50.0, 3.0)
    scored = score_outcome(cdf, sc, 95.0, "numeric")
    assert scored.in_band is False
    assert scored.baseline < 0
    assert 0 <= scored.bucket <= sc.inbound_outcome_count + 1

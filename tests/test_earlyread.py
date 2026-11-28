"""M19: the early-read cut, its quantities and P67 to P69, against PLAN.md's m19-registration."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import pytest

from augur import earlyread, stateval
from augur.q4 import Instance, load_corpus
from augur.replay import clip
from augur.report import REPO, render_earlyread

D0 = date(2026, 7, 1)


def _inst(key: str, known: date | None, outcome: int = 0, p: float = 0.5) -> Instance:
    return Instance(
        key=key,
        market=f"m:{key}",
        source="polymarket",
        question_set="2026-07-01",
        opened=D0,
        resolved=known or D0,
        known=known,
        outcome=outcome,
        p=p,
        price=None,
    )


def _item(
    key: str, day: int, outcome: int = 0, p: float = 0.5, rate: float = 0.5
) -> earlyread.Item:
    return earlyread.Item(_inst(key, D0 + timedelta(days=day), outcome, p), p, rate)


def test_a_cut_holds_every_instance_known_by_its_day() -> None:
    # Ten dated instances; days 1, 1, 1, 2, 3, ... so 10% is reached on day 1 with three.
    dated = [_item(f"q{k}", 1 if k < 3 else k) for k in range(10)]
    c = earlyread.cut(dated, 10)
    assert c.day == D0 + timedelta(days=1)
    assert [i.key for i in c.members] == ["q0", "q1", "q2"]
    assert c.reached == pytest.approx(0.3)
    # 25% needs 2.5, so three are already enough: the same day, never split.
    assert earlyread.cut(dated, 25).members == c.members
    # 50% needs 5: q0..q2 (day 1), q3 (day 3), q4 (day 4).
    assert len(earlyread.cut(dated, 50).members) == 5
    assert len(earlyread.cut(dated, 100).members) == 10


def test_the_threshold_is_exact_at_the_boundary() -> None:
    dated = [_item(f"q{k}", k + 1) for k in range(20)]
    # 25% of 20 is exactly 5: the fifth day, not the sixth.
    assert len(earlyread.cut(dated, 25).members) == 5
    assert len(earlyread.cut(dated, 10).members) == 2


def test_a_cut_refuses_undated_instances() -> None:
    undated = earlyread.Item(_inst("u", None), 0.5, 0.5)
    with pytest.raises(earlyread.EarlyReadError):
        earlyread.cut([_item("a", 1), undated], 10)
    with pytest.raises(earlyread.EarlyReadError):
        earlyread.cut([], 10)


def test_the_difference_is_augur_minus_the_base_rate() -> None:
    i = _item("a", 1, outcome=1, p=0.9, rate=0.3)
    assert i.augur_brier == pytest.approx(0.01)
    assert i.diff == pytest.approx(0.01 - 0.49)


def test_covers_includes_its_ends() -> None:
    assert earlyread.covers(-0.1, 0.1, 0.1)
    assert earlyread.covers(-0.1, 0.1, -0.1)
    assert not earlyread.covers(-0.1, 0.1, 0.1000001)


def test_normal_interval_is_mean_plus_minus_1_645_se() -> None:
    lo, hi = earlyread.normal_interval([0.0, 1.0, 0.0, 1.0])
    se = (1 / 3) ** 0.5 / 2
    assert (lo, hi) == pytest.approx((0.5 - 1.6448536 * se, 0.5 + 1.6448536 * se))
    assert earlyread.normal_interval([0.3]) == (0.3, 0.3)


def test_the_control_is_seeded_and_uses_the_same_count() -> None:
    dated = [_item(f"q{k}", k, outcome=k % 2, p=0.2 + 0.03 * k) for k in range(25)]
    a = earlyread.control(dated, 6, 0.0, seed=7)
    assert a == earlyread.control(list(reversed(dated)), 6, 0.0, seed=7)
    assert a["orders"] == earlyread.CONTROL_ORDERS
    assert 0 <= a["covered"] <= earlyread.CONTROL_ORDERS


@pytest.mark.parametrize(
    ("fraction", "percent"),
    [(0.05, 10), (0.1027, 10), (0.25, 25), (0.2499, 10), (0.74, 50), (0.9, 75), (1.0, 75)],
)
def test_a_progress_reading_takes_the_largest_fraction_not_above_it(
    fraction: float, percent: int
) -> None:
    assert earlyread.matched_percent(fraction) == percent


def _cov(missed25: int, missed75: int) -> list[dict[str, Any]]:
    return [
        {"percent": p, "sets": 7, "covered": 7 - {25: missed25, 75: missed75}.get(p, 0)}
        for p in earlyread.PERCENTS
    ]


def _table(yes25: float, final: float) -> dict[str, Any]:
    early = [{"percent": p, "yes_share": yes25 if p == 25 else final} for p in earlyread.PERCENTS]
    return {"sets": {}, earlyread.POOLED: {"final": {"yes_share": final}, "early": early}}


def test_hypotheses_apply_the_registered_rules() -> None:
    held = earlyread.hypotheses(_table(0.45, 0.30), _cov(3, 1))
    assert [h["verdict"] for h in held] == ["held", "held", "held"]
    failed = earlyread.hypotheses(_table(0.449, 0.30), _cov(2, 2))
    assert [h["verdict"] for h in failed] == ["failed", "failed", "failed"]
    assert [h["id"] for h in held] == ["P67", "P68", "P69"]


def _in_set(question_set: str, key: str, day: int, outcome: int) -> earlyread.Item:
    item = _item(key, day, outcome)
    return replace(item, instance=replace(item.instance, question_set=question_set))


def test_the_whole_set_is_the_final_value_and_the_pool_unites_each_sets_cut() -> None:
    a = [_in_set("A", f"a{k}", k + 1, k % 2) for k in range(10)]
    b = [_in_set("B", f"b{k}", 2 * k + 1, 1) for k in range(20)]
    t = earlyread.table([*a, *b])
    assert t["sets"]["A"]["final"]["n"] == 10
    pooled10 = t[earlyread.POOLED]["early"][0]
    assert pooled10["n"] == 1 + 2  # 10% of each set, cut on its own day
    assert t[earlyread.POOLED]["final"]["n"] == 30


# -- the committed C4 corpus ----------------------------------------------------------

C4 = REPO / "data/ledgers/m8-c4.sqlite"


@pytest.mark.skipif(not C4.exists(), reason="the C4 ledger is absent (an sdist)")
def test_items_are_m12s_walk_forward_set_with_its_base_rates() -> None:
    corpus = load_corpus(REPO)
    its = earlyread.items(corpus)
    rows = stateval.rows(corpus)
    assert [i.key for i in its] == [r.instance.key for r in rows]
    for i, r in zip(its, rows, strict=True):
        if r.arm_kind == "base-rate":
            assert i.base_rate == clip(r.forecasts["arm"])


@pytest.mark.skipif(
    not C4.exists() or not (REPO / earlyread.SNAPSHOT).exists(),
    reason="augur earlyread has not been run, or the C4 ledger is absent (an sdist)",
)
def test_committed_snapshot_matches_a_fresh_run() -> None:
    fresh = earlyread.dumps(earlyread.snapshot(REPO))
    assert (REPO / earlyread.SNAPSHOT).read_text(encoding="utf-8") == fresh
    snap = json.loads(fresh)
    assert snap["corpus"]["sets"] == 7
    assert [h["id"] for h in snap["hypotheses"]] == ["P67", "P68", "P69"]
    assert {p["milestone"] for p in snap["progress_readings"]} == {"M14", "M16", "M18"}


@pytest.mark.skipif(
    not (REPO / earlyread.SNAPSHOT).exists(), reason="augur earlyread has not been run"
)
def test_every_progress_reading_gets_one_sentence() -> None:
    text = render_earlyread(REPO)
    snap = json.loads((REPO / earlyread.SNAPSHOT).read_text(encoding="utf-8"))
    sentences = [line for line in text.splitlines() if line.startswith("- **M")]
    assert len(sentences) == len(snap["progress_readings"])
    m16 = next(s for s in sentences if "2026-11-08" in s)
    assert "10.3%" in m16
    assert "10% row" in m16


@pytest.mark.skipif(
    not (REPO / earlyread.SNAPSHOT).exists(), reason="augur earlyread has not been run"
)
def test_an_m14_snapshot_once_written_is_read_and_not_called_missing(tmp_path: Any) -> None:
    from augur.report import _er_sentence

    for rel in (earlyread.M16_SNAPSHOT, earlyread.M18_SNAPSHOT):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes((REPO / rel).read_bytes())
    m14 = tmp_path / earlyread.M14_SNAPSHOT
    m14.parent.mkdir(parents=True, exist_ok=True)
    rounds = [{"scored": 9, "both": 40}, {"scored": 3, "both": 20}]
    m14.write_text(json.dumps({"analysed_at": "2026-12-20T00:00:00+00:00", "rounds": rounds}))
    cov = json.loads((REPO / earlyread.SNAPSHOT).read_text(encoding="utf-8"))["coverage"]
    entry = next(
        p for p in earlyread.progress_readings(tmp_path, cov, 0.33) if p["milestone"] == "M14"
    )
    assert entry["exists"]
    assert (entry["resolved"], entry["of"]) == (12, 60)
    assert entry["matched_percent"] == 10  # 20% resolved: the largest fraction not above it
    sentence = _er_sentence(entry)
    assert "no reading exists" not in sentence
    assert "12 of 60" in sentence
    assert "20.0%" in sentence

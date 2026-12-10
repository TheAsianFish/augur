"""M27: every ForecastBench entrant under the outcome, the 14-day price and a day-0 stand-in."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from augur import cli, entrants, fbcompare, report, surrogate
from augur.entrants import AUGUR, Entrant, Inst, SetInput
from augur.errors import ConfigError
from augur.q4 import SETS

from .test_surrogate import BEFORE, _ledger_with

REPO = Path(__file__).resolve().parents[1]


# -- the extract: an imputed forecast is never scored ---------------------------------


def _forecast_set(question_set: str = "2026-07-05") -> fbcompare.ForecastSet:
    groups = ["zero-shot", "zero-shot-freeze", "external", "baseline"]
    return fbcompare.ForecastSet.model_validate(
        {
            "question_set": question_set,
            "provenance": {
                "url": "u",
                "bytes": 1,
                "sha256": "x",
                "last_modified": "m",
                "fetched": "f",
                "licence": "CC BY-SA 4.0",
                "attribution": "a",
                "extracted_by": "e",
            },
            "entrants": [
                {
                    "file": f"{g}.json",
                    "organization": "o",
                    "model": g,
                    "model_organization": "mo",
                    "leaderboard_eligible": True,
                    "group": g,
                    "web_search": False,
                }
                for g in groups
            ],
            "questions": [
                {
                    "source": "polymarket",
                    "id": f"q{i}",
                    "resolution_date": "2026-08-01",
                    "resolved": True,
                    "resolved_to": 1.0,
                    "market_value_on_due_date": 0.5,
                    "forecasts": [0.1, 0.2, None, 0.4],
                    # Every entrant's forecast on q1 is flagged imputed, the baseline's too.
                    "imputed": [0, 1, 2, 3] if i == 1 else [],
                }
                for i in range(3)
            ],
        }
    )


def test_an_imputed_forecast_is_never_scored_in_any_group() -> None:
    fs = _forecast_set()
    keys = [("2026-07-05", f"polymarket:q{i}") for i in range(3)]
    got = {e.cls: e for e in entrants.match(fs, keys)}
    assert got["not shown"].forecasts == {0: 0.1, 2: 0.1}
    assert got["shown"].forecasts == {0: 0.2, 2: 0.2}
    # Unlike M10, a baseline's imputed row is dropped too.
    assert got["baseline"].forecasts == {0: 0.4, 2: 0.4}
    assert got["baseline"].imputed == 1
    assert got["external"].forecasts == {}
    assert got["external"].missing == 3
    assert got["external"].imputed == 0


def test_a_row_of_another_set_is_never_read() -> None:
    fs = _forecast_set("2026-07-05")
    with pytest.raises(entrants.EntrantsError, match="not in the extract of 2026-07-05"):
        entrants.match(fs, [("2026-07-19", "polymarket:q0")])


def test_a_price_is_joined_only_to_its_own_sets_forecasts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each set's instances get the price from that set's own run, never another set's."""
    calls: list[str] = []
    code = {qs: 0.01 * (k + 1) for k, qs in enumerate(SETS)}

    def tagged(
        path: Path, question_set: str, freezes: dict[int, datetime], at_days: int = 14
    ) -> dict[int, surrogate.LaterPrice | str]:
        calls.append(question_set)
        when = datetime(2026, 1, 1, tzinfo=UTC)
        return {q: surrogate.LaterPrice(code[question_set], when) for q in freezes}

    monkeypatch.setattr(surrogate, "later_prices", tagged)
    inputs = entrants.set_inputs(REPO)
    assert calls == list(SETS)
    assert "2026-05-24" not in calls
    for inp in inputs:
        assert inp.instances, inp.question_set
        assert {i.q for i in inp.instances} == {code[inp.question_set]}


def test_the_committed_counts_are_the_registrations() -> None:
    """The count run quoted in m27-registration: eligible instances per set."""
    inputs = entrants.set_inputs(REPO)
    assert [len(i.instances) for i in inputs] == [94, 77, 74, 83, 91, 53, 60, 52, 29]


# -- the scores -----------------------------------------------------------------------


def test_pair_groups() -> None:
    assert entrants.pair_group("not shown", "not shown") == "neither shown"
    assert entrants.pair_group("shown", "shown") == "both shown"
    assert entrants.pair_group("shown", "not shown") == "one shown"
    assert entrants.pair_group("not shown", "external") == "other"
    assert entrants.pair_group("shown", "baseline") == "other"


def test_ranks_and_rank_correlation() -> None:
    assert entrants.competition_ranks([0.3, 0.1, 0.1, 0.2]) == [4, 1, 1, 3]
    assert entrants.average_ranks([0.3, 0.1, 0.1, 0.2]) == [4.0, 1.5, 1.5, 3.0]
    assert entrants.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert entrants.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)


def _synthetic(n: int = 40) -> SetInput:
    """Outcomes alternate; the price at 14 days leans toward them; four entrants and Augur."""
    insts = [Inst(f"m{k}", k % 2, 0.8 if k % 2 else 0.2) for k in range(n)]
    good = {k: (0.9 if k % 2 else 0.1) for k in range(n)}
    middling = {k: (0.6 if k % 2 else 0.4) for k in range(n)}
    bad = {k: (0.3 if k % 2 else 0.7) for k in range(n)}
    price_copy = {k: insts[k].q for k in range(n)}
    few = {k: 0.5 for k in range(10)}
    return SetInput(
        "2026-07-05",
        insts,
        [
            Entrant("good", "not shown", good),
            Entrant("middling", "not shown", middling),
            Entrant("bad", "external", bad),
            Entrant("price copy", "shown", price_copy),
            Entrant("few", "baseline", few),
        ],
        [0.5] * n,
        {},
    )


def test_a_synthetic_set_is_ordered_alike_and_the_price_copy_rises() -> None:
    out = entrants.analyse(_synthetic(), resamples=50)
    # "few" has 10 instances: scored for the day-0 median, never ranked or paired.
    assert out["ranked"] == 5
    names = [e["name"] for e in out["table"]]
    assert "few" not in names
    assert AUGUR in names
    # Four entrants, six pairs, all large; one is ordered unlike: under the price the
    # entrant that copies it beats the one closest to the outcome.
    assert out["pairs"]["large"]["n"] == 6
    assert out["pairs"]["large"]["alike"] == 5
    copy = next(e for e in out["table"] if e["name"] == "price copy")
    assert copy["rank_price"] == 1
    assert copy["price"] == 0.0
    assert copy["rank_outcome"] == 2
    assert out["rises"]["shown"] == [1]
    assert out["augur"]["of"] == 5
    assert out["readable"] == {"P100": False, "P101": False, "ranks": False}


def test_augur_is_never_in_a_pair() -> None:
    inp = _synthetic()
    ranked = [s for s in entrants.scored(inp) if len(s.idx) >= entrants.MIN_SHARED]
    for p in entrants.pairs(ranked):
        assert AUGUR not in (ranked[p.a].name, ranked[p.b].name)


def test_the_day0_stand_in_leaves_the_entrant_out() -> None:
    inp = SetInput(
        "s",
        [Inst("m", 1, 0.5)],
        [Entrant("a", "not shown", {0: 0.2}), Entrant("b", "not shown", {0: 0.6}),
         Entrant("c", "shown", {0: 0.9})],
        [0.5],
        {},
    )  # fmt: skip
    got = {s.name: s.day0[0] for s in entrants.scored(inp)}
    assert got["a"] == pytest.approx((0.2 - 0.75) ** 2)
    assert got["b"] == pytest.approx((0.6 - 0.55) ** 2)
    assert got[AUGUR] == pytest.approx((0.5 - 0.6) ** 2)


def test_the_bootstrap_is_seeded() -> None:
    a = entrants.analyse(_synthetic(), resamples=30, seed=7)
    b = entrants.analyse(_synthetic(), resamples=30, seed=7)
    assert a == b


def _set(share_large: float, share_small: float, rho: float, rho0: float, rise: int) -> Any:
    return {
        "set": "s",
        "readable": {"P100": True, "P101": True, "ranks": True},
        "pairs": {
            "large": {"n": 100, "alike": round(100 * share_large), "share": share_large,
                      "exact": share_large},
            "small": {"n": 100, "alike": round(100 * share_small), "share": share_small,
                      "exact": share_small},
        },
        "rho_price": {"point": rho, "exact": rho},
        "rho_day0": {"point": rho0, "exact": rho0},
        "rises": {"shown": [6, 5, 4], "not shown": [], "external": [], "baseline": []},
        "augur": {"rise": rise},
        "by_group": {"neither shown": {"large": {"n": 20, "alike": 19}}},
    }  # fmt: skip


def test_the_verdicts_and_the_decision_follow_the_registration() -> None:
    held = [_set(0.95, 0.70, 0.90, 0.50, 3), _set(0.90, 0.65, 0.85, 0.60, -10)]
    v = entrants.hypotheses(held)
    assert {k: x["verdict"] for k, x in v.items()} == dict.fromkeys(
        ("P100", "P101", "P102", "P103", "P104", "P105"), "held"
    )
    assert entrants.decision(held, v)["may_read_at_14_days"] is True
    failed = [_set(0.89, 0.64, 0.84, 0.61, 11)]
    v = entrants.hypotheses(failed)
    assert {x["verdict"] for k, x in v.items() if k != "P103"} == {"failed"}
    assert entrants.decision(failed, v)["endpoint"] == "the outcome"
    # P100 held but the pairs never shown the price fell below 90%: the outcome still.
    neither = _set(0.95, 0.70, 0.90, 0.50, 3)
    neither["by_group"]["neither shown"]["large"] = {"n": 20, "alike": 17}
    v = entrants.hypotheses([neither])
    assert v["P100"]["verdict"] == "held"
    assert entrants.decision([neither], v)["may_read_at_14_days"] is False


# -- the refusal still holds ----------------------------------------------------------


@pytest.mark.parametrize(
    "tournament",
    [
        "forecastbench:2026-11-08-llm.json",
        "forecastbench:2026-11-22-llm.json+reader",
        "forecastbench-dbnomics:m18",
        "minibench-2026-11-30",
        "fall-futureeval-2026",
    ],
)
def test_the_m14_m16_m18_and_m21_ledgers_are_still_refused(tmp_path: Path, tournament: str) -> None:
    path = _ledger_with(tmp_path, tournament)
    assert surrogate.refusal(path, BEFORE) is not None
    for name in ("m16-reader-newer.sqlite", "m18-dbnomics.sqlite"):
        assert surrogate.refusal(tmp_path / name, BEFORE) is not None
    for d in ("m18", "m21"):
        assert surrogate.refusal(REPO / "data" / "forecastbench" / d, BEFORE) is not None


def test_entrants_refuses_a_registered_ledger_with_exit_2_before_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _ledger_with(tmp_path, "forecastbench:2026-11-22-llm.json", "m16-reader-newer.sqlite")

    def no_read(*_: object) -> object:
        raise AssertionError("an input was read past a refused ledger")

    class Before:
        def now(self) -> datetime:
            return datetime(2026, 12, 9, tzinfo=UTC)

    monkeypatch.setattr(entrants, "snapshot", no_read)
    monkeypatch.setattr(cli, "SystemClock", Before)
    code = cli.main(["surrogate", "--entrants", "--prices", str(path)])
    assert code == 2
    assert "refused until 2027-01-11" in capsys.readouterr().err


def test_entrants_refuses_another_price_ledger_rather_than_ignore_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    other = _ledger_with(tmp_path, "forecastbench:2026-07-05-llm.json", "other-prices.sqlite")

    def no_read(*_: object) -> object:
        raise AssertionError("the snapshot ran with a --prices it does not read")

    monkeypatch.setattr(entrants, "snapshot", no_read)
    code = cli.main(["surrogate", "--entrants", "--prices", str(other)])
    assert code != 0
    assert "drop --prices" in capsys.readouterr().err


def test_entrants_takes_no_ledger_or_arm(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_read(*_: object) -> object:
        raise AssertionError("read")

    monkeypatch.setattr(entrants, "snapshot", no_read)
    with pytest.raises(ConfigError):
        cli._surrogate(cli._parser().parse_args(["surrogate", "--entrants", "--ledger", "x"]))


# -- RESULTS.md -----------------------------------------------------------------------


def test_results_carry_the_registration_verbatim() -> None:
    plan = (REPO / "PLAN.md").read_text(encoding="utf-8")
    want = plan.split("<!-- m27-registration:begin -->\n", 1)[1].split(
        "<!-- m27-registration:end -->", 1
    )[0]
    assert report.render_m27_registration(REPO) == want
    results = (REPO / "RESULTS.md").read_text(encoding="utf-8")
    start = "<!-- augur:begin m27-registration -->\n"
    assert results.split(start, 1)[1].split("<!-- augur:end m27-registration -->", 1)[0] == want
    assert re.findall(r"- (P\d+):", want) == ["P100", "P101", "P102", "P103", "P104", "P105"]
    assert "**P106.**" in want


# -- the port's reading (P106) --------------------------------------------------------


def test_the_port_reading_scores_two_arms_on_every_resolved_question() -> None:
    led = REPO / "data" / "ledgers"
    got = surrogate.outcome_pair(
        REPO,
        [led / "m6-c2-open.sqlite", led / "m5-replay-c2.sqlite"],
        "forecastbench:2026-06-21-llm.json+onepass-asof-open",
        "forecastbench:2026-06-21-llm.json",
        today=BEFORE,
    )
    assert got["n"] == 64
    assert got["readable"] is True
    # Briefings pass only with the interval wholly below 0.
    assert got["passes"] is (got["difference"]["high"] < 0)


def test_the_port_reading_refuses_a_registered_ledger(tmp_path: Path) -> None:
    path = _ledger_with(tmp_path, "forecastbench:2026-11-22-llm.json")
    with pytest.raises(surrogate.SurrogateRefused):
        surrogate.outcome_pair(
            REPO,
            [path],
            "forecastbench:2026-11-22-llm.json",
            "forecastbench:2026-11-22-llm.json+briefs3-asof-open",
            today=BEFORE,
        )

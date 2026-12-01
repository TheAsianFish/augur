"""M23: later prices recorded at freeze + 14 days, the surrogate endpoint, and the refusal."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from augur import cli, report, surrogate
from augur.clock import FixedClock
from augur.leakage import RunMode, admit_source
from augur.ledger import Ledger
from augur.surrogate import (
    LATE_PRICE,
    NO_PRICE,
    RESOLVED,
    UNDATED,
    UNREADABLE,
    Candidate,
    LaterPrice,
    Row,
)

from .fakes.forecastbench import QUESTION_SET, small_set
from .fakes.later_markets import NOW, T14, F, LateServer, searcher


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(path)) as conn:
        return [tuple(r) for r in conn.execute(sql)]


# -- reading -----------------------------------------------------------------------------


async def test_the_scorer_never_reads_a_price_dated_after_t14(tmp_path: Path) -> None:
    """A ledger whose cutoff was written too late still cannot hand the scorer a late price."""
    *_, questions = small_set(tmp_path)
    path = tmp_path / "bad.sqlite"
    fb = questions[0]
    wrong = T14 + timedelta(days=2)
    server = LateServer()
    s, http = searcher(server)
    async with http:
        quote = await s.exact_quote("manifold", fb.fb_id, T14 + timedelta(days=1))
        assert quote is not None
        assert quote.probability == pytest.approx(0.97)
        source = s.to_source(quote, fb.question)
    name = f"forecastbench:{QUESTION_SET.removesuffix('-llm.json')}-llm.json:prices-at-14d"
    with Ledger.open(path, FixedClock(NOW)) as ledger:
        run_id = ledger.start_run(
            mode=RunMode.BACKTEST,
            tournament=name,
            provider="markets",
            model="none",
            settings={},
            code_version="test",
        )
        q = fb.to_question().model_copy(update={"open_time": wrong})
        ledger.record_question(run_id, q, wrong, {})
        ledger.record_source(source)
        ledger.record_admission(
            run_id, fb.question_id, admit_source(source, wrong, RunMode.BACKTEST)
        )
    got = surrogate.later_prices(
        path, QUESTION_SET.removesuffix("-llm.json"), {fb.question_id: fb.freeze_datetime}
    )
    assert got == {fb.question_id: LATE_PRICE}


# -- the endpoints -----------------------------------------------------------------------


def _row(a: float, b: float, y: int, q: float, market: str = "m", days: int = 30) -> Row:
    return Row("k", market, T14, T14 + timedelta(days=days), y, a, b, q)


def test_the_two_differences_differ_by_minus_two_a_minus_b_times_y_minus_q() -> None:
    for a, b, y, q in ((0.7, 0.4, 1, 0.9), (0.2, 0.5, 0, 0.35), (0.6, 0.6, 1, 0.1)):
        r = _row(a, b, y, q)
        assert r.d - r.s == pytest.approx(-2 * (a - b) * (y - q))
    assert _row(0.7, 0.4, 1, 0.9, days=10).days_saved == 10


def _cand(source: str, market: str, qid: int = 1) -> Candidate:
    return Candidate("k", market, source, qid, "s", F, 1, 0.6, 0.5)


def test_exclusions_follow_the_registered_order() -> None:
    known: dict[str, datetime | None] = {
        "manifold:a": T14 + timedelta(days=3),
        "manifold:b": None,
        "manifold:c": T14,
        "polymarket:d": T14 + timedelta(days=1),
        "polymarket:e": T14 + timedelta(days=1),
        "metaculus:f": T14 + timedelta(days=5),
    }
    prices: dict[str, dict[int, LaterPrice | str]] = {"s": {1: LaterPrice(0.7, T14), 5: LATE_PRICE}}
    cands = [
        _cand("manifold", "manifold:a", 1),
        _cand("manifold", "manifold:b", 2),
        _cand("manifold", "manifold:c", 3),
        _cand("polymarket", "polymarket:d", 4),
        _cand("polymarket", "polymarket:e", 5),
        _cand("metaculus", "metaculus:f", 6),
    ]
    left: Counter[str] = Counter()
    rows = surrogate.eligible(cands, known, prices, left)
    assert [r.market for r in rows] == ["manifold:a"]
    assert rows[0].q == 0.7
    assert left == Counter({UNDATED: 1, RESOLVED: 1, NO_PRICE: 1, LATE_PRICE: 1, UNREADABLE: 1})


def _many(shift: float, n: int = 120) -> list[Row]:
    rows = []
    for i in range(n):
        y = i % 2
        q = 0.8 if y else 0.2
        wobble = (i % 7) / 50
        a = 0.6 + shift + wobble if y else 0.4 - shift - wobble
        rows.append(_row(a, 0.5, y, q, market=f"m{i}", days=i))
    return rows


def test_a_calibrated_later_price_keeps_the_sign_and_tightens() -> None:
    rows = _many(0.1)
    out = surrogate.score(rows, Counter(), surrogate.MIN_PRIMARY)
    assert out["outcome"]["mean"] < 0
    assert out["surrogate"]["mean"] < 0
    assert out["sd_ratio"]["point"] <= 1.0
    assert out["days_saved"]["median"] == pytest.approx(59.5)
    h = surrogate.hypotheses(out, {})
    assert h["P80"]["verdict"] in ("held", "failed")
    assert h["P83"]["verdict"] == "held"  # no C2 comparison: vacuous, as all() is


def test_too_few_instances_are_not_readable() -> None:
    out = surrogate.score(_many(0.1, n=20), Counter(), surrogate.MIN_PRIMARY)
    c2 = {"retrieval": surrogate.score(_many(0.1, n=5), Counter(), surrogate.MIN_C2)}
    h = surrogate.hypotheses(out, c2)
    assert {h[p]["verdict"] for p in ("P80", "P81", "P82", "P83")} == {"not readable"}


def _gap(low: float, high: float) -> dict[str, Any]:
    return {
        "n": 50,
        "readable": True,
        "gap": {"mean": 0.0, "low": round(low, 4), "high": round(high, 4)},
        "exact": {"gap_low": low, "gap_high": high},
    }


def test_p83_fails_when_one_gap_is_inside_the_band() -> None:
    narrow, wide = _gap(-0.01, 0.01), _gap(-0.05, 0.04)
    assert surrogate._p83({"x": wide, "y": wide})["verdict"] == "held"
    assert surrogate._p83({"x": wide, "y": narrow})["verdict"] == "failed"


def test_p83_reads_the_unrounded_gap_not_its_display() -> None:
    # +0.02004 displays as +0.0200, inside the band; the verdict must see it is outside.
    assert surrogate._p83({"x": _gap(-0.01, 0.02004)})["verdict"] == "held"
    assert surrogate._p83({"x": _gap(-0.01, 0.01996)})["verdict"] == "failed"


def test_n_needed_scales_with_the_detectable_effect() -> None:
    assert surrogate.n_needed(100, 0.02) == 400
    assert surrogate.n_needed(100, 0.005) == 25


def test_c2_arms_are_m7s() -> None:
    assert surrogate.C2_ARMS == report.Q3_ARMS


# -- the refusal ---------------------------------------------------------------------------

BEFORE = date(2026, 12, 1)


def _ledger_with(tmp_path: Path, tournament: str, name: str = "x.sqlite") -> Path:
    path = tmp_path / name
    with Ledger.open(path, FixedClock(NOW)) as ledger:
        ledger.start_run(
            mode=RunMode.BACKTEST,
            tournament=tournament,
            provider="replay",
            model="m",
            settings={},
            code_version="test",
        )
    return path


@pytest.mark.parametrize(
    "tournament",
    [
        "forecastbench:2026-11-08-llm.json",
        "forecastbench:2026-11-22-llm.json+reader",
        "forecastbench-dbnomics:m18",
        "minibench",
        "minibench-2026-11-30+reader",
        "33121",
        "fall-futureeval-2026",
    ],
)
def test_a_registered_ledger_is_refused_before_2027_01_11(tmp_path: Path, tournament: str) -> None:
    path = _ledger_with(tmp_path, tournament)
    assert surrogate.refusal(path, BEFORE) is not None
    assert surrogate.refusal(path, date(2027, 1, 11)) is None
    with pytest.raises(surrogate.SurrogateRefused):
        surrogate.guard([path], BEFORE)


def test_registered_files_and_directories_are_refused_by_name(tmp_path: Path) -> None:
    for name in ("m16-reader-current.sqlite", "m16-reader-newer.sqlite", "m18-dbnomics.sqlite"):
        assert surrogate.refusal(tmp_path / name, BEFORE) is not None
    m21 = tmp_path / "data" / "forecastbench" / "m21" / "later"
    assert surrogate.refusal(m21, BEFORE) is not None
    assert surrogate.refusal(tmp_path / "data" / "forecastbench" / "m18" / "x.json", BEFORE)


def test_an_unregistered_ledger_is_not_refused(tmp_path: Path) -> None:
    path = _ledger_with(tmp_path, "forecastbench:2026-07-05-llm.json")
    assert surrogate.refusal(path, BEFORE) is None
    repo = Path(__file__).resolve().parents[1]
    for committed in ("m8-c4", "m5-replay-c2", "m6-c2-open", "m7-c2-twopass", "m7-c2-draws"):
        assert surrogate.refusal(repo / "data" / "ledgers" / f"{committed}.sqlite", BEFORE) is None


def test_the_cli_refuses_with_exit_2_before_reading_a_forecast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _ledger_with(tmp_path, "forecastbench:2026-11-08-llm.json", "m16-reader-current.sqlite")

    def no_read(*_: object) -> dict[int, float]:
        raise AssertionError("a forecast was read from a refused ledger")

    class Before:
        def now(self) -> datetime:
            return datetime(2026, 12, 1, tzinfo=UTC)

    monkeypatch.setattr(surrogate, "forecasts", no_read)
    monkeypatch.setattr(cli, "SystemClock", Before)
    code = cli.main(
        [
            "surrogate",
            "--ledger",
            str(path),
            "--arm",
            "forecastbench:2026-11-08-llm.json",
            "--arm",
            "forecastbench:2026-11-08-llm.json+reader",
        ]
    )
    assert code == 2
    assert "refused until 2027-01-11" in capsys.readouterr().err


def test_results_carry_the_registration_verbatim() -> None:
    repo = Path(__file__).resolve().parents[1]
    plan = (repo / "PLAN.md").read_text(encoding="utf-8")
    want = plan.split("<!-- m23-registration:begin -->\n", 1)[1].split(
        "<!-- m23-registration:end -->", 1
    )[0]
    assert report.render_m23_registration(repo) == want
    results = (repo / "RESULTS.md").read_text(encoding="utf-8")
    start = "<!-- augur:begin m23-registration -->\n"
    assert results.split(start, 1)[1].split("<!-- augur:end m23-registration -->", 1)[0] == want
    assert re.findall(r"\*\*(P\d+)\.\*\*", want) == ["P80", "P81", "P82", "P83"]

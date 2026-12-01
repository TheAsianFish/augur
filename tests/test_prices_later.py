"""M23's recording step: market prices as of freeze + 14 days, held to that instant."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from augur.clock import FixedClock, parse_iso
from augur.errors import LeakageError
from augur.leakage import RunMode, admit_source, scan_ledger
from augur.ledger import Ledger
from augur.replay import NOT_READABLE, recorded_prices
from augur.research.quotes import MarketQuote

from .fakes.forecastbench import small_set
from .fakes.later_markets import NOW, T14, TOURNAMENT, LateServer, record, searcher


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(path)) as conn:
        return [tuple(r) for r in conn.execute(sql)]


async def test_a_price_dated_after_t14_is_never_recorded(tmp_path: Path) -> None:
    *_, questions = small_set(tmp_path)
    path = tmp_path / "later.sqlite"
    await record(path, questions)
    prices = recorded_prices(path, TOURNAMENT, at_days=14)
    by_id = {q.fb_id: q.question_id for q in questions}
    assert sorted(prices) == sorted([by_id["a"], by_id["b"]])
    for fb_id in ("a", "b"):
        quote = prices[by_id[fb_id]].quote
        assert quote is not None
        assert quote.probability == pytest.approx(0.62)
        assert quote.price_time <= T14
    # Each later price is held against a question whose open time and cutoff are T14.
    cutoffs = _rows(path, "SELECT DISTINCT open_time, cutoff FROM questions")
    assert [tuple(parse_iso(x) for x in row) for row in cutoffs] == [(T14, T14)]
    assert scan_ledger(path) == []
    outcomes = _rows(path, "SELECT status, reason FROM question_outcomes ORDER BY rowid")
    assert outcomes[2] == ("skipped", f"no usable price: {NOT_READABLE}")
    # The freeze-price run is untouched: M5's arm (d) reads its own suffix.
    assert recorded_prices(path, TOURNAMENT) == {}


async def test_the_ledger_refuses_an_admitted_price_dated_after_t14(tmp_path: Path) -> None:
    *_, questions = small_set(tmp_path)
    path = tmp_path / "later.sqlite"
    await record(path, questions)
    fb = questions[0]
    late = MarketQuote(
        platform="manifold",
        market_id=fb.fb_id,
        title=fb.question,
        url=fb.url,
        outcome="Yes",
        probability=0.97,
        price_time=T14 + timedelta(hours=1),
        as_of=T14 + timedelta(hours=1),
        match="exact",
    )
    server = LateServer()
    s, http = searcher(server)
    async with http:
        source = s.to_source(late, fb.question)
    with Ledger.open(path, FixedClock(NOW)) as ledger:
        (run_id,) = ledger.connection.execute("SELECT run_id FROM runs").fetchone()
        ledger.record_source(source)
        forced = admit_source(source, T14 + timedelta(days=1), RunMode.BACKTEST)
        assert forced.admitted
        with pytest.raises(LeakageError):
            ledger.record_admission(run_id, fb.question_id, forced)


async def test_a_rerun_records_nothing_twice(tmp_path: Path) -> None:
    *_, questions = small_set(tmp_path)
    path = tmp_path / "later.sqlite"
    await record(path, questions)
    server = await record(path, questions)
    assert server.calls == 0
    assert _rows(path, "SELECT count(*) FROM question_outcomes") == [(3,)]


async def test_a_t14_still_in_the_future_is_not_asked(tmp_path: Path) -> None:
    *_, questions = small_set(tmp_path)
    path = tmp_path / "later.sqlite"
    server = await record(path, questions, now=T14 - timedelta(days=1))
    assert server.calls == 0
    reasons = {r for (r,) in _rows(path, "SELECT reason FROM question_outcomes")}
    assert "no usable price: freeze + 14 days is still in the future" in reasons


async def test_a_rerun_after_t14_asks_what_was_still_in_the_future(tmp_path: Path) -> None:
    *_, questions = small_set(tmp_path)
    path = tmp_path / "later.sqlite"
    early = await record(path, questions, now=T14 - timedelta(days=1))
    assert early.calls == 0
    later = await record(path, questions)
    assert later.calls > 0
    prices = recorded_prices(path, TOURNAMENT, at_days=14)
    by_id = {q.fb_id: q.question_id for q in questions}
    assert sorted(prices) == sorted([by_id["a"], by_id["b"]])

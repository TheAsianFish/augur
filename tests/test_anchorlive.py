"""M24's live arm: the ``anchor`` reference row on a shadow tick (``augur anchor --live``).

Offline: a real run ledger built in a temporary directory, with Augur's
aggregates and the template, ``stat`` and ``blend`` rows a tick leaves, and a
fake value source in place of :class:`augur.anchorfetch.AnchorFetcher`.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import math
import sqlite3
import time
from collections.abc import Iterable
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from augur import floor
from augur.anchor import ANCHOR, Fetched, Match, load_registry
from augur.anchorlive import (
    TOURNAMENT_SUFFIX,
    AnchorResult,
    add_live_arguments,
    candidates,
    live_main,
    run_anchor,
)
from augur.clock import to_iso
from augur.config import Settings
from augur.errors import SearchError
from augur.export import export_jsonl
from augur.importer import import_exports
from augur.leakage import RunMode, scan_ledger
from augur.ledger import Ledger
from augur.questions import question_from_post
from augur.research.source import DateEvidence, Source
from augur.roundcov import project
from augur.scorecard import format_summary, load, summarise

from .conftest import T0
from .fakes.metaculus import MINIBENCH_DISCRETE_DETAIL, NUMERIC_DETAIL, binary_post, load_fixture

TOURNAMENT = "minibench-2026-11-30"
OPEN = datetime(2026, 11, 10, tzinfo=UTC)
NVDA_TITLE = "What will Nvidia's (NVDA) closing share price be on Friday, November 27, 2026?"
UNRATE_TITLE = "What will be the US unemployment rate for November 2026, according to the BLS?"
UNREACHED_TITLE = "How many cats will be adopted in Lyon in the week of 23 November 2026?"
NVDA, UNRATE, UNREACHED, DISCRETE, BINARY = 701, 711, 721, 731, 741
REGISTRY = load_registry()


class StepClock:
    """One second later at every reading, so write order shows in ``recorded_at``."""

    def __init__(self, start: datetime) -> None:
        self._at = start

    def now(self) -> datetime:
        self._at += timedelta(seconds=1)
        return self._at


# -- the ledger a tick leaves --------------------------------------------------------


def numeric_post(
    post_id: int, title: str, lo: float, hi: float, closes: str = "2026-11-27T12:00:00Z"
) -> dict[str, Any]:
    post = load_fixture(NUMERIC_DETAIL)
    post["id"] = post_id
    post["title"] = title
    q = post["question"]
    q.update(id=post_id + 1, post_id=post_id, title=title, short_title=title, unit="")
    q["open_time"] = "2026-11-10T00:00:00.000000Z"
    q["scheduled_close_time"] = closes
    q["scheduled_resolve_time"] = "2026-11-29T00:00:00Z"
    post["scheduled_close_time"] = closes
    post["scheduled_resolve_time"] = q["scheduled_resolve_time"]
    step = (hi - lo) / 200
    q["scaling"] = {
        "continuous_range": [lo + step * i for i in range(201)],
        "inbound_outcome_count": 200,
        "nominal_min": lo,
        "nominal_max": hi,
        "open_lower_bound": True,
        "open_upper_bound": True,
        "range_min": lo,
        "range_max": hi,
        "zero_point": None,
    }
    q["open_lower_bound"] = True
    q["open_upper_bound"] = True
    return post


def discrete_post(post_id: int, title: str) -> dict[str, Any]:
    post = load_fixture(MINIBENCH_DISCRETE_DETAIL)
    post["id"] = post_id
    post["title"] = title
    q = post["question"]
    q.update(id=post_id + 1, post_id=post_id, title=title, short_title=title)
    q["open_time"] = "2026-11-10T00:00:00.000000Z"
    q["scheduled_close_time"] = post["scheduled_close_time"] = "2026-11-28T12:00:00Z"
    return post


def _cdf(n: int) -> dict[str, Any]:
    cdf = [round(0.02 + 0.96 * i / (n - 1), 6) for i in range(n)]
    return {"cdf": cdf, "percentiles": [[0.5, 1.0]]}


def _values(post: dict[str, Any]) -> dict[str, Any]:
    q = question_from_post(post)
    if q.type == "binary":
        return {"probability": 0.4}
    assert q.scaling is not None
    return _cdf(q.scaling.inbound_outcome_count + 1)


def build_tick(path: Path, posts: Iterable[dict[str, Any]], clock: StepClock) -> None:
    """Augur's run with an aggregate on each post, then template, stat and blend rows."""
    with Ledger.open(path, clock) as led:
        run_id = led.start_run(
            mode=RunMode.DRY_RUN,
            tournament=TOURNAMENT,
            provider="openrouter",
            model="nvidia/nemotron-3-ultra-550b-a55b:free",
            settings={},
            code_version="test",
        )
        for post in posts:
            q = question_from_post(post)
            values = _values(post)
            led.record_question(run_id, q, T0, post)
            led.record_forecast(
                run_id=run_id,
                question_id=q.question_id,
                kind="aggregate",
                member=None,
                method="median",
                probability=values.get("probability"),
                reasoning="r",
                call_id=None,
                question_type=q.type,
                values=values,
            )
            for who in ("stat", "blend", "template"):
                led.record_reference(
                    question_id=q.question_id,
                    post_id=q.post_id,
                    question_type=q.type,
                    forecaster=who,
                    detail=f"{who} row",
                    values=values,
                    as_of=T0,
                    source="test",
                )


def all_posts() -> list[dict[str, Any]]:
    return [
        numeric_post(NVDA, NVDA_TITLE, 50.0, 400.0, closes="2026-11-27T12:00:00Z"),
        numeric_post(UNRATE, UNRATE_TITLE, 0.0, 10.0, closes="2026-11-28T00:00:00Z"),
        numeric_post(UNREACHED, UNREACHED_TITLE, 0.0, 1000.0, closes="2026-11-28T06:00:00Z"),
        discrete_post(DISCRETE, UNREACHED_TITLE.replace("cats", "dogs")),
        binary_post(BINARY, BINARY + 1, title=NVDA_TITLE.replace("be on", "close above $200 on")),
    ]


# -- a fake value source ------------------------------------------------------------


def _daily() -> tuple[tuple[date, float], ...]:
    start = date(2025, 1, 2)
    days = (date(2026, 11, 9) - start).days + 1
    return tuple(
        (start + timedelta(days=i), 150.0 * math.exp(0.05 * math.sin(i / 7))) for i in range(days)
    )


def _monthly() -> tuple[tuple[date, float], ...]:
    out = []
    for i in range(129):  # 2016-01 to 2026-09
        y, m = divmod(i, 12)
        out.append((date(2016 + y, m + 1, 1), round(4.0 + 0.3 * math.sin(i / 5), 2)))
    return tuple(out)


SERIES = {"NVDA": _daily(), "UNRATE": _monthly()}
DATED = {"NVDA": OPEN, "UNRATE": datetime(2026, 11, 7, tzinfo=UTC)}


class FakeSource:
    """Values dated before the open, unless told to be late, undated, slow or broken."""

    def __init__(
        self,
        *,
        late: Iterable[str] = (),
        undated: Iterable[str] = (),
        slow: Iterable[str] = (),
        fail: Iterable[str] = (),
        sleep_s: float = 5.0,
    ) -> None:
        self.late, self.undated = set(late), set(undated)
        self.slow, self.fail = set(slow), set(fail)
        self.sleep_s = sleep_s
        self.calls: list[tuple[str, datetime]] = []

    async def fetch(self, match: Match, as_of: datetime) -> Fetched:
        self.calls.append((match.key, as_of))
        if match.key in self.slow:
            await asyncio.sleep(self.sleep_s)
        if match.key in self.fail:
            raise SearchError(f"{match.key}: the host refused; retry later")
        values = SERIES[match.key]
        published: datetime | None = DATED[match.key]
        # As the real fetcher writes them: Yahoo's closes as M12's series source, every
        # other value dated by an archive capture.
        searcher, evidence = "anchor", DateEvidence.ARCHIVE_CAPTURE
        if match.rule == "quoted":
            searcher, evidence = "series", DateEvidence.PRICE_HISTORY
        if match.key in self.late:
            published = as_of + timedelta(days=1)
            searcher, evidence = "anchor", DateEvidence.ARCHIVE_CAPTURE
        if match.key in self.undated:
            published, evidence = None, DateEvidence.NONE
            searcher = "anchor"
        source = Source.build(
            searcher=searcher,
            query=match.label,
            url=f"https://example.invalid/{match.key}",
            title=f"{match.label} values",
            excerpt="\n".join(f"{d.isoformat()} {v:.4f}" for d, v in values),
            published_at=published,
            retrieved_at=T0,
            as_of=as_of,
            date_evidence=evidence,
            evidence_detail="test" if published is None else f"dated={to_iso(published)}",
        )
        return Fetched(values, source)


# -- helpers --------------------------------------------------------------------------


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def snapshot(path: Path) -> dict[str, list[tuple[Any, ...]]]:
    with closing(_ro(path)) as conn:
        tables = [
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        return {
            t: conn.execute(f'SELECT rowid, * FROM "{t}" ORDER BY rowid').fetchall() for t in tables
        }


def anchor_rows(path: Path) -> dict[int, tuple[Any, ...]]:
    with closing(_ro(path)) as conn:
        rows = conn.execute(
            "SELECT question_id, rowid, recorded_at, values_json, as_of, source, question_type "
            "FROM reference_forecasts WHERE forecaster = ? ORDER BY rowid",
            (ANCHOR,),
        ).fetchall()
    return {int(r[0]): tuple(r[1:]) for r in rows}


async def run(
    path: Path,
    source: FakeSource,
    clock: StepClock,
    *,
    shadow: Path | None = None,
    per_question_s: float = 0.2,
    total_s: float = 5.0,
) -> AnchorResult:
    with Ledger.open(path, clock) as led:
        return await run_anchor(
            ledger=led,
            ledger_path=path,
            shadow_path=shadow,
            source=source,
            clock=clock,
            per_question_s=per_question_s,
            total_s=total_s,
            registry=REGISTRY,
        )


@pytest.fixture
def tick(tmp_path: Path) -> tuple[Path, StepClock]:
    clock = StepClock(T0)
    path = tmp_path / "run.sqlite"
    build_tick(path, all_posts(), clock)
    return path, clock


# -- the tests ------------------------------------------------------------------------


async def test_the_arm_writes_an_anchor_row_as_of_the_open_on_each_reached_question(
    tick: tuple[Path, StepClock],
) -> None:
    path, clock = tick
    source = FakeSource()
    result = await run(path, source, clock)
    assert (result.written, result.failed) == (2, 0)
    rows = anchor_rows(path)
    assert set(rows) == {NVDA + 1, UNRATE + 1}
    for _rowid, _at, values, as_of, src, qtype in rows.values():
        cdf = json.loads(values)["cdf"]
        assert len(cdf) == 201
        assert qtype == "numeric"
        assert all(b >= a for a, b in itertools.pairwise(cdf))
        assert as_of == "2026-11-10T00:00:00.000000Z"
        assert src == "augur anchor (M24), unpublished"
    # Values are asked for as of each question's open, never as of the tick.
    assert {at for _, at in source.calls} == {OPEN}
    with closing(_ro(path)) as conn:
        runs = conn.execute(
            "SELECT tournament, mode, provider, model FROM runs WHERE tournament LIKE ?",
            ("%" + TOURNAMENT_SUFFIX,),
        ).fetchall()
        cutoffs = conn.execute(
            "SELECT DISTINCT q.cutoff FROM questions q JOIN runs r ON r.run_id = q.run_id "
            "WHERE r.tournament LIKE ?",
            ("%" + TOURNAMENT_SUFFIX,),
        ).fetchall()
        calls = conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0]
    assert runs == [(TOURNAMENT + TOURNAMENT_SUFFIX, "dry_run", "none", "none")]
    assert cutoffs == [("2026-11-10T00:00:00.000000Z",)]
    assert calls == 0, "the arm never calls a model"
    assert project(TOURNAMENT + TOURNAMENT_SUFFIX) == "minibench"
    assert scan_ledger(path) == []


async def test_a_value_dated_after_the_open_is_refused_and_gets_no_row(
    tick: tuple[Path, StepClock],
) -> None:
    path, clock = tick
    result = await run(path, FakeSource(late={"NVDA"}, undated={"UNRATE"}), clock)
    assert (result.written, result.abstained) == (0, 2)
    assert anchor_rows(path) == {}
    with closing(_ro(path)) as conn:
        uses = conn.execute(
            "SELECT u.question_id, u.admitted, u.reason FROM source_uses u "
            "JOIN runs r ON r.run_id = u.run_id WHERE r.tournament LIKE ? ORDER BY u.rowid",
            ("%" + TOURNAMENT_SUFFIX,),
        ).fetchall()
    by_question = {int(q): (int(a), str(r)) for q, a, r in uses}
    assert by_question[NVDA + 1][0] == 0
    assert "after the cutoff" in by_question[NVDA + 1][1]
    assert by_question[UNRATE + 1][0] == 0
    assert "undated" in by_question[UNRATE + 1][1]
    assert any("leakage gate refused" in line for line in result.lines)
    assert scan_ledger(path) == []


async def test_the_row_is_written_last_and_changes_no_other_row(
    tick: tuple[Path, StepClock],
) -> None:
    path, clock = tick
    before = snapshot(path)
    await run(path, FakeSource(), clock)
    after = snapshot(path)
    for table, rows in before.items():
        assert after[table][: len(rows)] == rows, f"{table}: an earlier row changed"
    assert after["forecasts"] == before["forecasts"], "the arm never writes a forecast"
    old = before["reference_forecasts"]
    new = after["reference_forecasts"][len(old) :]
    assert {r[5] for r in new} == {ANCHOR}, "only anchor rows are added to the references"
    last_old = max(str(r[-1]) for r in old)
    for rowid, recorded_at, *_ in anchor_rows(path).values():
        assert rowid > max(int(r[0]) for r in old)
        assert recorded_at > last_old


async def test_a_slow_source_cannot_delay_or_remove_another_row(
    tick: tuple[Path, StepClock],
) -> None:
    path, clock = tick
    before = snapshot(path)
    started = time.monotonic()
    result = await run(path, FakeSource(slow={"NVDA"}), clock, per_question_s=0.2, total_s=1.0)
    elapsed = time.monotonic() - started
    assert elapsed < 1.0, "the question's cap stopped the slow fetch"
    assert set(anchor_rows(path)) == {UNRATE + 1}, "the next question's row is still written"
    assert result.failed == 1
    assert any(f"post {NVDA}: failed" in line and "longer than" in line for line in result.lines)
    after = snapshot(path)
    for table, rows in before.items():
        assert after[table][: len(rows)] == rows


async def test_a_failing_source_costs_only_its_own_question(
    tick: tuple[Path, StepClock],
) -> None:
    path, clock = tick
    before = snapshot(path)
    result = await run(path, FakeSource(fail={"NVDA"}), clock)
    assert set(anchor_rows(path)) == {UNRATE + 1}
    assert result.failed == 1
    assert any("SearchError" in line for line in result.lines)
    after = snapshot(path)
    for table, rows in before.items():
        assert after[table][: len(rows)] == rows


async def test_the_step_budget_bounds_the_whole_arm(tick: tuple[Path, StepClock]) -> None:
    path, clock = tick
    source = FakeSource(slow={"NVDA", "UNRATE"})
    started = time.monotonic()
    result = await run(path, source, clock, per_question_s=0.2, total_s=0.3)
    assert time.monotonic() - started < 0.6
    assert anchor_rows(path) == {}
    assert result.failed == 2
    spent = await run(path, FakeSource(), clock, total_s=0.0)
    assert spent.written == 0
    assert spent.skipped == 4
    assert sum("are spent" in line for line in spent.lines) == 2


async def test_unreached_binary_and_already_anchored_questions_get_no_row(
    tmp_path: Path, tick: tuple[Path, StepClock]
) -> None:
    path, clock = tick
    shadow = tmp_path / "shadow.sqlite"
    with Ledger.open(shadow, clock) as led:
        led.record_reference(
            question_id=UNRATE + 1,
            post_id=UNRATE,
            question_type="numeric",
            forecaster=ANCHOR,
            detail="an earlier tick's anchor",
            values=_cdf(201),
            as_of=OPEN,
            source="test",
        )
    with Ledger.open(path, clock) as led:
        found = {c.question.question_id for c in candidates(led, shadow)}
    assert found == {NVDA + 1, UNREACHED + 1, DISCRETE + 1}, "never the binary question"
    source = FakeSource()
    result = await run(path, source, clock, shadow=shadow)
    assert set(anchor_rows(path)) == {NVDA + 1}
    assert [k for k, _ in source.calls] == ["NVDA"]
    for post in (UNREACHED, DISCRETE):
        assert f"post {post}: not reached by the registry; no row" in result.lines
    assert not any(f"post {BINARY}" in line for line in result.lines)
    # A second pass over the same ledger repeats nothing.
    again = await run(path, FakeSource(), clock, shadow=shadow)
    assert again.written == 0
    assert set(anchor_rows(path)) == {NVDA + 1}


async def test_an_export_and_import_round_trip_keeps_the_anchor_row(
    tmp_path: Path, tick: tuple[Path, StepClock]
) -> None:
    path, clock = tick
    await run(path, FakeSource(), clock)
    out = tmp_path / "export" / "tick.jsonl"
    export_jsonl(path, out)
    rebuilt = tmp_path / "rebuilt.sqlite"
    import_exports([out], rebuilt, clock)
    with closing(_ro(path)) as a, closing(_ro(rebuilt)) as b:
        query = (
            "SELECT * FROM reference_forecasts WHERE forecaster = 'anchor' ORDER BY reference_id"
        )
        original = a.execute(query).fetchall()
        assert len(original) == 2
        assert b.execute(query).fetchall() == original
    assert scan_ledger(rebuilt) == []


async def test_the_anchor_is_scored_beside_augur_and_is_never_the_floors_candidate(
    tick: tuple[Path, StepClock],
) -> None:
    path, clock = tick
    await run(path, FakeSource(), clock)
    with Ledger.open(path, clock) as led:
        led.record_resolution(
            question_id=NVDA + 1,
            post_id=NVDA,
            question_type="numeric",
            status="resolved",
            value="155.0",
            resolved_at=None,
            source="manual",
            evidence="test",
        )
    loaded = load([path])
    text = format_summary(summarise(loaded.scored, resamples=200), loaded)
    assert ANCHOR in text
    assert ANCHOR not in floor.CANDIDATES


async def test_live_main_is_a_no_op_without_a_run_ledger(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = argparse.ArgumentParser()
    add_live_arguments(parser)
    args = parser.parse_args(["--live", "--ledger", str(tmp_path / "absent.sqlite")])
    assert args.max_seconds == 150.0
    assert args.shadow_ledger is None
    settings = Settings.model_validate({"provider": "replay", "model": "qwen2.5:7b"})
    assert await live_main(args, settings) == 0
    assert "nothing for the anchor" in capsys.readouterr().out
    assert not (tmp_path / "absent.sqlite").exists()


async def test_versus_template_scores_the_anchor_row_against_the_templates(
    tick: tuple[Path, StepClock],
) -> None:
    from augur.anchoreval import versus_template

    path, clock = tick
    await run(path, FakeSource(), clock)
    assert versus_template({NVDA}, [path])["n"] == 0  # no resolution yet
    with Ledger.open(path, clock) as led:
        led.record_resolution(
            question_id=NVDA + 1,
            post_id=NVDA,
            question_type="numeric",
            status="resolved",
            value="155.0",
            resolved_at=None,
            source="manual",
            evidence="test",
        )
    result = versus_template({NVDA}, [path])
    assert result["n"] == 1
    assert [r["post_id"] for r in result["rows"]] == [NVDA]
    assert result["P88"] == "not yet readable"  # below five
    assert versus_template({UNRATE}, [path])["n"] == 0  # another round's posts

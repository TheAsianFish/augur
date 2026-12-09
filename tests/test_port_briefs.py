"""M27's first port: the seeded sample, ``--retrieval open`` on an open set, and ``--briefs K``."""

from __future__ import annotations

import json
import random
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from augur.agents.forecaster import FORECASTER_SYSTEM
from augur.agents.researcher import BRIEF_SYSTEM
from augur.backtest import (
    SEEDED_SAMPLE_SEED,
    PinnedClock,
    Retrieval,
    run_forecastbench,
    seeded_sample,
)
from augur.cli import main
from augur.clock import FixedClock
from augur.config import Settings
from augur.errors import ConfigError
from augur.forecastbench import FBMarketQuestion, load_open_set
from augur.leakage import scan_ledger
from augur.ledger import Ledger
from augur.llm.base import LlmRequest, LlmResponse
from augur.llm.router import Router

from .fakes.forecastbench import LOCAL, QUESTION_SET, RELEASED, free_local_catalog, raw_question
from .fakes.llm import ScriptedProvider
from .test_backtest_arms import FREEZE, LATE_TITLE, DatedSearcher

TOURNAMENT = f"forecastbench:{QUESTION_SET}"


class BriefBySeed(ScriptedProvider):
    """The scripted provider, with each brief naming the seed it was written at."""

    async def complete(self, request: LlmRequest) -> LlmResponse:
        if request.messages[0].content == BRIEF_SYSTEM:
            self.requests.append(request)
            return LlmResponse(
                text=f"Brief number {request.seed} says the status quo holds [S1].",
                model=request.model,
                input_tokens=100,
                output_tokens=20,
            )
        return await super().complete(request)


def _open_set(tmp_path: Path, raws: list[dict[str, Any]]) -> list[FBMarketQuestion]:
    qs = tmp_path / "open.json"
    qs.write_text(
        json.dumps(
            {"forecast_due_date": "2025-03-02", "question_set": QUESTION_SET, "questions": raws}
        ),
        encoding="utf-8",
    )
    return load_open_set(qs, released=RELEASED).kept


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(path)) as conn:
        return [tuple(r) for r in conn.execute(sql)]


async def _run(
    db: Path,
    questions: list[FBMarketQuestion],
    retrieval: Retrieval,
    provider: ScriptedProvider,
    forecasters: int = 3,
) -> Any:
    clock = PinnedClock(datetime(2026, 1, 1, tzinfo=UTC))
    router = Router.single(LOCAL, provider, free_local_catalog(), FixedClock(clock.now()))
    settings = Settings.model_validate(
        {"provider": "replay", "model": "qwen2.5:7b", "forecasters": forecasters}
    )
    with Ledger.open(db, clock) as ledger:
        return await run_forecastbench(
            questions=questions,
            tournament=TOURNAMENT + "+" + retrieval.label(),
            settings=settings,
            router=router,
            ledger=ledger,
            clock=clock,
            code_version="test",
            out=lambda _line: None,
            retrieval=retrieval,
            extra_settings={"resolutions": "not published when forecast"},
        )


def _by_system(provider: ScriptedProvider, system: str) -> list[LlmRequest]:
    return [r for r in provider.requests if r.messages[0].content == system]


def _planner(provider: ScriptedProvider) -> list[LlmRequest]:
    known = {BRIEF_SYSTEM, FORECASTER_SYSTEM}
    return [r for r in provider.requests if r.messages[0].content not in known]


# -- the seeded sample (item 9) ----------------------------------------------------------


def _mixed(tmp_path: Path) -> list[FBMarketQuestion]:
    raws = [raw_question(f"m{i:02d}") for i in range(7)]
    raws += [raw_question(f"p{i:02d}", source="polymarket") for i in range(6)]
    raws += [raw_question(f"i{i:02d}", source="infer") for i in range(4)]
    raws += [raw_question(f"x{i:02d}", source="metaculus") for i in range(3)]
    return _open_set(tmp_path, raws)


def test_the_seeded_sample_is_the_registered_draw_of_polymarket_and_manifold(
    tmp_path: Path,
) -> None:
    questions = _mixed(tmp_path)
    drawn = seeded_sample(questions, 5)
    pool = sorted(
        (q for q in questions if q.source in ("polymarket", "manifold")),
        key=lambda q: (q.source, q.fb_id),
    )
    assert SEEDED_SAMPLE_SEED == 20261119
    assert drawn == random.Random(20261119).sample(pool, 5)
    assert {q.source for q in drawn} <= {"polymarket", "manifold"}
    # Deterministic, and independent of the order the set lists its questions in.
    assert seeded_sample(list(reversed(questions)), 5) == drawn
    assert seeded_sample(questions, 5) == drawn
    # All of them, still in the seeded order, when fewer than N.
    every = seeded_sample(questions, 60)
    assert every == random.Random(20261119).sample(pool, 13)
    assert sorted(q.fb_id for q in every) == sorted(q.fb_id for q in pool)
    with pytest.raises(ConfigError):
        seeded_sample(questions, 0)


# -- arm B: K briefs, member k on brief k --------------------------------------------------


async def test_three_briefs_are_sampled_at_seeds_0_to_2_and_member_k_reads_brief_k(
    tmp_path: Path,
) -> None:
    [q] = _open_set(tmp_path, [raw_question("a", source="polymarket")])
    provider = BriefBySeed((30, 45, 40))
    db = tmp_path / "b.sqlite"
    result = await _run(db, [q], Retrieval([DatedSearcher()], briefs=3), provider)
    assert (result.forecast, result.failed) == (1, 0)

    plans = _planner(provider)
    briefs = _by_system(provider, BRIEF_SYSTEM)
    draws = _by_system(provider, FORECASTER_SYSTEM)
    assert sorted((r.temperature, r.seed) for r in plans) == [(0.7, 0), (0.7, 1), (0.7, 2)]
    assert sorted((r.temperature, r.seed) for r in briefs) == [(0.7, 0), (0.7, 1), (0.7, 2)]
    assert sorted(r.seed or 0 for r in draws) == [0, 1, 2]
    for draw in draws:
        user = draw.messages[-1].content
        named = [k for k in range(3) if f"Brief number {k} " in user]
        assert named == [draw.seed or 0], "member k reads brief k and no other"

    # Three distinct briefs, each a recorded call before the draw that read it.
    rows = _rows(db, "SELECT role, member, response_text FROM llm_calls ORDER BY rowid")
    written = [text for role, _, text in rows if role == "researcher"]
    assert len(set(written)) == 3
    for k in range(3):
        brief_at = next(i for i, r in enumerate(rows) if r[0] == "researcher" and f"{k} " in r[2])
        draw_at = next(i for i, r in enumerate(rows) if r[0] == "forecaster" and r[1] == k)
        assert brief_at < draw_at

    members = _rows(
        db, "SELECT member, probability FROM forecasts WHERE kind = 'member' ORDER BY member"
    )
    assert members == [(0, 0.30), (1, 0.45), (2, 0.40)]
    [(p, method)] = _rows(db, "SELECT probability, method FROM forecasts WHERE kind='aggregate'")
    assert (p, method) == (0.40, "median")
    [(mode, tournament, settings)] = _rows(db, "SELECT mode, tournament, settings_json FROM runs")
    assert mode == "backtest"
    assert tournament == TOURNAMENT + "+briefs3-asof-open"
    assert json.loads(settings)["briefs"] == 3
    assert scan_ledger(db) == []


async def test_the_default_arm_writes_one_brief_at_temperature_0_seed_0(tmp_path: Path) -> None:
    [q] = _open_set(tmp_path, [raw_question("a", source="polymarket")])
    provider = BriefBySeed((30, 45, 40))
    db = tmp_path / "d.sqlite"
    retrieval = Retrieval([DatedSearcher()])
    result = await _run(db, [q], retrieval, provider)
    assert (result.forecast, result.failed) == (1, 0)
    assert [(r.temperature, r.seed) for r in _planner(provider)] == [(0.0, 0)]
    assert [(r.temperature, r.seed) for r in _by_system(provider, BRIEF_SYSTEM)] == [(0.0, 0)]
    draws = _by_system(provider, FORECASTER_SYSTEM)
    assert sorted(r.seed or 0 for r in draws) == [0, 1, 2]
    assert len({r.messages[-1].content for r in draws}) == 1, "every draw reads the one brief"
    [(tournament, settings)] = _rows(db, "SELECT tournament, settings_json FROM runs")
    assert tournament == TOURNAMENT + "+onepass-asof-open"
    assert "briefs" not in json.loads(settings)
    assert retrieval.label() != Retrieval([DatedSearcher()], briefs=3).label()


async def test_an_open_set_with_retrieval_is_a_backtest_and_refuses_a_page_after_the_freeze(
    tmp_path: Path,
) -> None:
    [q] = _open_set(tmp_path, [raw_question("a")])
    searcher = DatedSearcher()
    db = tmp_path / "o.sqlite"
    result = await _run(db, [q], Retrieval([searcher], briefs=3), BriefBySeed((30, 35, 40)))
    assert (result.forecast, result.failed) == (1, 0)
    assert _rows(db, "SELECT mode FROM runs") == [("backtest",)]
    assert {as_of for _, as_of in searcher.calls} == {FREEZE}
    refused = {
        t
        for (t,) in _rows(
            db,
            "SELECT s.title FROM source_uses u JOIN sources s USING (source_id) "
            "WHERE u.admitted = 0",
        )
    }
    assert refused == {LATE_TITLE}
    assert not any(LATE_TITLE in r for (r,) in _rows(db, "SELECT request_json FROM llm_calls"))
    assert scan_ledger(db) == []


async def test_briefs_need_as_many_forecasters_as_briefs(tmp_path: Path) -> None:
    [q] = _open_set(tmp_path, [raw_question("a")])
    with pytest.raises(ConfigError, match="AUGUR_FORECASTERS"):
        await _run(
            tmp_path / "x.sqlite", [q], Retrieval([DatedSearcher()], briefs=3), BriefBySeed(), 5
        )


def test_briefs_refuse_the_loop_a_second_pass_and_a_shared_plan() -> None:
    for bad in ({"loop_steps": 2}, {"passes": 2}, {"queries": {1: ["q"]}}):
        with pytest.raises(ConfigError, match="--briefs"):
            Retrieval([DatedSearcher()], briefs=3, **bad)


# -- the command line ------------------------------------------------------------------------


@pytest.fixture
def local_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUGUR_PROVIDER", "ollama")
    monkeypatch.setenv("AUGUR_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")  # nothing listens; must not be called
    monkeypatch.setenv("AUGUR_FORECASTERS", "3")
    for name in ("AUGUR_FORECAST_MODELS", "AUGUR_RESEARCH_MODELS"):
        monkeypatch.delenv(name, raising=False)


OPEN_ONLY = "only the no-retrieval arm and --retrieval open"


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        (["--retrieval", "now"], OPEN_ONLY),
        (["--retrieval", "open", "--loop", "2"], OPEN_ONLY),
        (["--retrieval", "open", "--passes", "2"], OPEN_ONLY),
        (["--retrieval", "open", "--plan-out", "plan.json"], OPEN_ONLY),
        (["--briefs", "3"], "--briefs K needs --retrieval open"),
        (["--retrieval", "open", "--sample", "2", "--seeded-sample", "2"], "two samples"),
        (["--retrieval", "open", "--briefs", "5"], "AUGUR_FORECASTERS must be 5"),
    ],
)
def test_the_command_refuses_what_an_open_set_or_the_briefs_cannot_run(
    tmp_path: Path,
    local_env: None,
    extra: list[str],
    reason: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _open_set(tmp_path, [raw_question("a")])
    code = main(
        [
            "backtest",
            "forecastbench",
            "--questions",
            str(tmp_path / "open.json"),
            "--ledger",
            str(tmp_path / "l.sqlite"),
            *extra,
        ]
    )
    assert code == 2
    assert reason in capsys.readouterr().err
    assert not (tmp_path / "l.sqlite").exists(), "refused before any ledger or model call"

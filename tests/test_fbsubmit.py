"""M26's forecast sets: the validator, the arms, the draws' cutoff and cap, and what a run
never touches (a resolution set, a shadow row)."""

from __future__ import annotations

import builtins
import hashlib
import importlib.util
import json
import math
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from augur import fbsubmit
from augur.cli import main
from augur.clock import FixedClock
from augur.config import Settings
from augur.errors import ModelUnavailableError
from augur.fbsubmit import (
    SUPER_VL,
    ULTRA,
    QuestionSet,
    SubmitError,
    Value,
    forecast_set,
    load_question_set,
    validate,
)
from augur.leakage import RunMode
from augur.ledger import Ledger
from augur.llm.endpoints import PRESETS, parse_route
from augur.llm.router import Router
from augur.replay import blend, mean_logodds

from .fakes.llm import ScriptedProvider
from .helpers import free_catalog

REPO = Path(__file__).resolve().parents[1]
SET_FILE = REPO / "data/forecastbench/m26/2026-12-06-llm.json"
ARM1_FILE = REPO / "data/forecastbench/m26/arm1/2026-12-06.augur.1.json"
FREEZE = "2026-12-01T00:00:00+00:00"
DATES = ["2026-12-13", "2027-01-05", "2027-03-06"]


def _market(qid: str, source: str = "polymarket", value: str = "0.2") -> dict[str, Any]:
    return {
        "id": qid,
        "source": source,
        "question": f"Will {qid} happen?",
        "resolution_criteria": f"Resolves to the outcome of {qid}.",
        "background": "N/A",
        "market_info_open_datetime": "2026-01-01T00:00:00+00:00",
        "market_info_close_datetime": "2027-01-01T00:00:00+00:00",
        "market_info_resolution_criteria": "N/A",
        "url": f"https://example.org/{qid}",
        "freeze_datetime": FREEZE,
        "freeze_datetime_value": value,
        "freeze_datetime_value_explanation": "The market price.",
        "source_intro": "Predict the outcome of a prediction market.",
        "resolution_dates": "N/A",
    }


def _dataset(qid: str = "UNRATE", source: str = "fred") -> dict[str, Any]:
    raw = _market(qid, source=source, value="4.1")
    raw.update(
        question="Will the series have increased by {resolution_date}?",
        market_info_close_datetime="N/A",
        resolution_dates=DATES,
    )
    return raw


def _write(tmp_path: Path, questions: list[dict[str, Any]], name: str = "qs.json") -> Path:
    path = tmp_path / name
    path.write_text(
        json.dumps(
            {
                "forecast_due_date": "2026-12-06",
                "question_set": "2026-12-06-llm.json",
                "questions": questions,
            }
        ),
        encoding="utf-8",
    )
    return path


def _write_unnamed(tmp_path: Path) -> Path:
    path = tmp_path / "unnamed.json"
    path.write_text(
        json.dumps({"forecast_due_date": "2026-12-06", "questions": [_market("m1")]}),
        encoding="utf-8",
    )
    return path


def _fixture(tmp_path: Path) -> QuestionSet:
    return load_question_set(
        _write(tmp_path, [_market("m1"), _market("m2", "kalshi", "0.7"), _dataset()])
    )


def _base(qs: QuestionSet) -> dict[tuple[str, str], Value]:
    return fbsubmit.arm1(qs, REPO)


def _valid_doc(qs: QuestionSet) -> dict[str, Any]:
    doc, _ = forecast_set(1, qs, _base(qs), {}, "augur")
    return doc


# -- the validator ---------------------------------------------------------------------------


def test_a_complete_file_is_valid(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    v = validate(_valid_doc(qs), qs, "2026-12-06.augur.1.json")
    assert v.ok, v.errors
    assert (v.market_covered, v.dataset_covered, v.rows) == (2, 1, 5)


def test_a_missing_market_id_is_refused(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    doc = _valid_doc(qs)
    doc["forecasts"] = [r for r in doc["forecasts"] if r["id"] != "m2"]
    v = validate(doc, qs)
    assert not v.ok
    assert any("kalshi:m2: no forecast" in e for e in v.errors)


def test_a_missing_resolution_date_is_refused(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    doc = _valid_doc(qs)
    doc["forecasts"] = [r for r in doc["forecasts"] if r["resolution_date"] != DATES[1]]
    v = validate(doc, qs)
    assert not v.ok
    assert any(f"fred:UNRATE: no forecast at resolution date(s) {DATES[1]}" in e for e in v.errors)
    assert v.dataset_covered == 0


@pytest.mark.parametrize("bad", [1.2, -0.01, math.nan, math.inf, True, "0.5", None])
def test_a_forecast_outside_zero_one_is_refused(tmp_path: Path, bad: object) -> None:
    qs = _fixture(tmp_path)
    doc = _valid_doc(qs)
    doc["forecasts"][0]["forecast"] = bad
    v = validate(doc, qs)
    assert any("is not a number in [0, 1]" in e for e in v.errors)


def test_zero_and_one_are_forecasts(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    doc = _valid_doc(qs)
    doc["forecasts"][0]["forecast"] = 0
    doc["forecasts"][1]["forecast"] = 1.0
    assert validate(doc, qs).ok


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.update(question_set="2026-11-22-llm.json"), "question_set"),
        (lambda d: d.pop("model_organization"), "top-level keys"),
        (lambda d: d.update(model=""), "'model' must be a non-empty string"),
        (lambda d: d["forecasts"][0].update(resolution_date="2026-12-13"), "must be null"),
        (lambda d: d["forecasts"][2].update(resolution_date="2026-12-14"), "not one the"),
        (lambda d: d["forecasts"].append(dict(d["forecasts"][0])), "two forecasts"),
        (lambda d: d["forecasts"][0].update(id="nope"), "is not a question of"),
        (lambda d: d["forecasts"][0].update(extra=1), "unknown keys"),
        (lambda d: d["forecasts"][0].update(reasoning=3), "reasoning must be"),
    ],
)
def test_the_wiki_format_is_enforced(tmp_path: Path, change: Any, message: str) -> None:
    qs = _fixture(tmp_path)
    doc = _valid_doc(qs)
    change(doc)
    v = validate(doc, qs)
    assert any(message in e for e in v.errors), v.errors


@pytest.mark.parametrize(
    "name",
    [
        "2026-12-06.augur.4.json",
        "2026-12-20.augur.1.json",
        "2026-12-06.Augur.1.json",
        "2026-12-06.someone-else.1.json",
        "forecasts.json",
    ],
)
def test_the_file_name_is_checked(tmp_path: Path, name: str) -> None:
    qs = _fixture(tmp_path)
    assert not validate(_valid_doc(qs), qs, name).ok


def test_without_complete_only_the_organisers_95_percent_binds(tmp_path: Path) -> None:
    qs = load_question_set(_write(tmp_path, [_market(f"m{i}") for i in range(20)]))
    doc = _valid_doc(qs)
    doc["forecasts"] = doc["forecasts"][1:]
    assert validate(doc, qs, complete=False).ok  # 19 of 20 = 95%
    doc["forecasts"] = doc["forecasts"][1:]
    v = validate(doc, qs, complete=False)
    assert any("under the organiser's 95%" in e for e in v.errors)


def test_an_anonymous_organization_names_its_file() -> None:
    assert fbsubmit.filename(date(2026, 12, 20), "Anonymous 12", 2) == (
        "2026-12-20.anonymous-12.2.json"
    )


# -- the question set ------------------------------------------------------------------------


def test_a_resolution_set_is_never_read(tmp_path: Path) -> None:
    path = _write(tmp_path, [_market("m1")], name="2026-12-06_resolution_set.json")
    with pytest.raises(SubmitError, match="resolution set"):
        load_question_set(path)
    doc = {
        "question_set": "x",
        "forecast_due_date": "2026-12-06",
        "questions": [],
        "resolutions": [],
    }
    (tmp_path / "r.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(SubmitError, match="carries resolutions"):
        load_question_set(tmp_path / "r.json")
    with pytest.raises(SubmitError, match="carries an outcome"):
        load_question_set(_write(tmp_path, [{**_market("m1"), "resolved_to": 1.0}]))


def test_combination_and_duplicate_questions_are_refused(tmp_path: Path) -> None:
    with pytest.raises(SubmitError, match="no question_set"):
        load_question_set(_write_unnamed(tmp_path))
    with pytest.raises(SubmitError, match="combination"):
        load_question_set(_write(tmp_path, [{**_market("m1"), "id": ["a", "b"]}]))
    with pytest.raises(SubmitError, match="listed twice"):
        load_question_set(_write(tmp_path, [_market("m1"), _market("m1")]))


def test_template_key_is_the_scripts_rule() -> None:
    spec = importlib.util.spec_from_file_location(
        "extract_dataset_questions", REPO / "scripts/extract_dataset_questions.py"
    )
    assert spec is not None
    assert spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    qs = load_question_set(SET_FILE)
    for item in qs.dataset:
        assert fbsubmit.template_key(item.source, item.id, item.text) == script.template_key(
            item.source, item.id, item.text
        )
    for source, qid, text in [
        ("wikipedia", "x", "Will Ding Liren's FIDE ranking be..."),
        ("acled", "x", "Will there be more than ten times as many..."),
        ("dbnomics", "meteofrance_TEMPERATURE_07149", "Will the temperature..."),
        ("serpapi", "trend__abc", "Will ..."),
    ]:
        assert fbsubmit.template_key(source, qid, text) == script.template_key(source, qid, text)


# -- arm 1 and the composition ---------------------------------------------------------------


def test_arm1_is_the_freeze_value_and_x_at_every_date(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    doc, counts = forecast_set(1, qs, _base(qs), {}, "augur")
    by = {(r["source"], r["id"], r["resolution_date"]): r["forecast"] for r in doc["forecasts"]}
    assert by[("polymarket", "m1", None)] == 0.2
    assert by[("kalshi", "m2", None)] == 0.7
    xs = {by[("fred", "UNRATE", d)] for d in DATES}
    assert len(xs) == 1
    assert 0.0 < xs.pop() < 1.0
    assert counts.as_dict() == {
        "market": 2,
        "dataset": 1,
        "rows": 5,
        "freeze_fallbacks": 0,
        "draw_fallbacks": 0,
        "one_draw": 0,
        "two_draws": 0,
    }


def test_an_unreadable_freeze_value_is_half_and_counted(tmp_path: Path) -> None:
    qs = load_question_set(
        _write(tmp_path, [_market("m1", value="N/A"), _market("m2", value="1.3")])
    )
    doc, counts = forecast_set(1, qs, _base(qs), {}, "augur")
    assert [r["forecast"] for r in doc["forecasts"]] == [0.5, 0.5]
    assert counts.freeze_fallbacks == 2


def test_arms_two_and_three_blend_and_fall_back(tmp_path: Path) -> None:
    qs = load_question_set(
        _write(tmp_path, [_market("a", value="0.2"), _market("b", value="0.6"), _market("c")])
    )
    base = _base(qs)
    draws = {
        ULTRA: {("polymarket", "a"): 0.5, ("polymarket", "b"): 0.9},
        SUPER_VL: {("polymarket", "a"): 0.3},
    }
    two, c2 = forecast_set(2, qs, base, draws, "augur")
    three, c3 = forecast_set(3, qs, base, draws, "augur")
    p2 = [r["forecast"] for r in two["forecasts"]]
    p3 = [r["forecast"] for r in three["forecasts"]]
    assert p2 == [blend(0.5, 0.2), blend(0.9, 0.6), 0.2]
    assert p3 == [blend(mean_logodds([0.5, 0.3]), 0.2), blend(0.9, 0.6), 0.2]
    assert (c2.draw_fallbacks, c2.one_draw, c2.two_draws) == (1, 2, 0)
    assert (c3.draw_fallbacks, c3.one_draw, c3.two_draws) == (1, 1, 1)
    assert two["model_organization"] == "NVIDIA"
    assert three["model"].startswith("ensemble")
    assert three["model_organization"] == "augur"


def test_the_committed_arm1_file_is_what_the_set_gives_and_valid() -> None:
    qs = load_question_set(SET_FILE)
    doc, _ = forecast_set(1, qs, fbsubmit.arm1(qs, REPO), {}, "augur")
    text = fbsubmit.dumps(doc)
    assert ARM1_FILE.read_text(encoding="utf-8") == text
    assert validate(json.loads(text), qs, ARM1_FILE.name).ok


# -- the draws -------------------------------------------------------------------------------


def _router_for(failing: set[str] | None = None) -> Any:
    def build(route: str) -> Router:
        r = parse_route(route, PRESETS)
        percents: tuple[float | None, ...] = (None,) if route in (failing or set()) else (40,)
        return Router.single(
            r,
            ScriptedProvider(percents),
            free_catalog(r),
            FixedClock(datetime(2026, 12, 6, tzinfo=UTC)),
        )

    return build


SETTINGS = Settings.model_validate({"provider": "replay", "model": "qwen2.5:7b"})


async def _draw(
    qs: QuestionSet,
    db: Path,
    clock: FixedClock,
    routes: tuple[str, ...] = (ULTRA, SUPER_VL),
    **kw: Any,
) -> fbsubmit.DrawPlan:
    return await fbsubmit.draw(
        qs=qs,
        routes=routes,
        settings=kw.pop("settings", SETTINGS),
        ledger_path=db,
        cutoff=kw.pop("cutoff", clock.now() + timedelta(hours=20)),
        clock=clock,
        code_version="test",
        out=lambda _l: None,
        router_for=kw.pop("router_for", _router_for()),
        **kw,
    )


def _rows(db: Path, sql: str, args: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(db)) as conn:
        return [tuple(r) for r in conn.execute(sql, args)]


async def test_one_draw_per_route_and_question_and_never_a_second(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    db = tmp_path / "draws.sqlite"
    clock = FixedClock(datetime(2026, 12, 6, 1, tzinfo=UTC))
    plan = await _draw(qs, db, clock, router_for=_router_for(failing={SUPER_VL}))
    assert plan.calls == 4  # 2 market questions x 2 routes; the dataset question is not drawn
    per_route = _rows(
        db,
        "SELECT r.tournament, COUNT(*) FROM llm_calls c JOIN runs r ON r.run_id = c.run_id "
        "GROUP BY r.tournament ORDER BY r.tournament",
    )
    assert [n for _t, n in per_route] == [2, 2]
    draws = fbsubmit.read_draws(db, qs, (ULTRA, SUPER_VL))
    assert draws[ULTRA] == {("polymarket", "m1"): 0.4, ("kalshi", "m2"): 0.4}
    assert draws[SUPER_VL] == {}  # every draw failed: arm 3 falls to ultra alone
    # A second run takes up nothing again, not even the failed draws (item 6's cap).
    again = await _draw(qs, db, clock)
    assert again.calls == 0
    assert _rows(db, "SELECT COUNT(*) FROM llm_calls") == [(4,)]
    _, c3 = forecast_set(3, qs, _base(qs), draws, "augur")
    assert (c3.one_draw, c3.two_draws, c3.draw_fallbacks) == (2, 0, 0)


async def test_a_question_never_sent_to_the_model_is_still_owed(tmp_path: Path) -> None:
    # One unavailable answer switches the route off for the rest of the run: the
    # next question is recorded but never reaches the model. It was not drawn,
    # so a re-run must still draw it; the question that was sent is never redrawn.
    qs = _fixture(tmp_path)
    db = tmp_path / "draws.sqlite"
    clock = FixedClock(datetime(2026, 12, 6, 1, tzinfo=UTC))

    class Down(ScriptedProvider):
        async def complete(self, request: Any) -> Any:
            raise ModelUnavailableError("upstream 503 after retries")

    def down(route: str) -> Router:
        r = parse_route(route, PRESETS)
        return Router.single(r, Down((40,)), free_catalog(r), FixedClock(clock.now()))

    await _draw(qs, db, clock, routes=(ULTRA,), router_for=down)
    sent = _rows(db, "SELECT COUNT(DISTINCT question_id) FROM llm_calls")
    assert sent == [(1,)]
    again = await _draw(qs, db, clock, routes=(ULTRA,))
    assert again.calls == 1  # the question the route never saw
    assert fbsubmit.read_draws(db, qs, (ULTRA,))[ULTRA] != {}
    third = await _draw(qs, db, clock, routes=(ULTRA,))
    assert third.calls == 0


async def test_no_question_starts_after_the_cutoff(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    db = tmp_path / "draws.sqlite"
    clock = FixedClock(datetime(2026, 12, 6, 19, 59, tzinfo=UTC))
    cutoff = datetime(2026, 12, 6, 20, tzinfo=UTC)

    class Late(ScriptedProvider):
        async def complete(self, request: Any) -> Any:
            clock.advance(120)  # the first draw ends past 20:00
            return await super().complete(request)

    def build(route: str) -> Router:
        r = parse_route(route, PRESETS)
        return Router.single(r, Late((40,)), free_catalog(r), FixedClock(clock.now()))

    await _draw(qs, db, clock, routes=(ULTRA,), cutoff=cutoff, router_for=build)
    assert _rows(db, "SELECT COUNT(*) FROM llm_calls") == [(1,)]
    skipped = _rows(db, "SELECT status, reason FROM question_outcomes WHERE status = 'skipped'")
    assert len(skipped) == 1
    assert "past the cutoff" in skipped[0][1]
    # The one draw was recorded after the cutoff: it is not read, so arm 2 falls back.
    assert fbsubmit.read_draws(db, qs, (ULTRA,))[ULTRA] == {}
    # Past the cutoff nothing is drawn, and the file is still written from arm 1 (item 5).
    later = await _draw(qs, db, clock, routes=(ULTRA,), cutoff=cutoff)
    assert later.calls == 1  # the skipped question is still owed, but never drawn now
    assert _rows(db, "SELECT COUNT(*) FROM llm_calls") == [(1,)]
    doc, counts = forecast_set(2, qs, _base(qs), fbsubmit.read_draws(db, qs, (ULTRA,)), "a")
    assert counts.draw_fallbacks == 2
    assert validate(doc, qs).ok


async def test_a_dry_runs_draws_never_reach_the_real_file(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    db = tmp_path / "draws.sqlite"
    clock = FixedClock(datetime(2026, 12, 6, 1, tzinfo=UTC))
    await _draw(qs, db, clock, routes=(ULTRA,), dry_run=True)
    assert fbsubmit.read_draws(db, qs, (ULTRA,), dry_run=True)[ULTRA] != {}
    assert fbsubmit.read_draws(db, qs, (ULTRA,))[ULTRA] == {}
    # ...and the real run still owes every draw.
    real = await _draw(qs, db, clock, routes=(ULTRA,))
    assert real.calls == 2


async def test_a_real_draw_after_twenty_hundred_is_never_read(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    db = tmp_path / "draws.sqlite"
    clock = FixedClock(datetime(2026, 12, 6, 21, tzinfo=UTC))
    # A run whose own recorded cutoff is later than the registered one.
    await _draw(qs, db, clock, routes=(ULTRA,), cutoff=datetime(2026, 12, 7, tzinfo=UTC))
    assert _rows(db, "SELECT COUNT(*) FROM llm_calls") == [(2,)]
    assert fbsubmit.read_draws(db, qs, (ULTRA,))[ULTRA] == {}


def test_a_bare_open_day_is_read_as_utc_midnight(tmp_path: Path) -> None:
    raw = {**_market("m1"), "market_info_open_datetime": "2026-11-23"}
    [item] = load_question_set(_write(tmp_path, [raw])).market
    q = fbsubmit.market_question(item)
    assert q is not None
    assert q.market_open == datetime(2026, 11, 23, tzinfo=UTC)


def test_the_cutoff_is_twenty_hundred_on_the_due_day(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    started = datetime(2026, 12, 9, 10, tzinfo=UTC)
    assert fbsubmit.cutoff_for(qs, started, False) == datetime(2026, 12, 6, 20, tzinfo=UTC)
    assert fbsubmit.cutoff_for(qs, started, True) == started + timedelta(hours=20)


async def test_the_run_does_not_start_without_the_days_allowance(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    db = tmp_path / "draws.sqlite"
    clock = FixedClock(datetime(2026, 12, 6, 1, tzinfo=UTC))
    live = Settings.model_validate({"provider": "ollama", "model": "qwen2.5:7b"})

    async def few() -> int | None:
        return 303  # 4 planned + 300 kept for the shadow job = 304

    async def unknown() -> int | None:
        return None

    with pytest.raises(SubmitError, match="303 free requests left today"):
        await _draw(qs, db, clock, settings=live, remaining=few)
    with pytest.raises(SubmitError, match="could not read"):
        await _draw(qs, db, clock, settings=live, remaining=unknown)
    assert _rows(db, "SELECT COUNT(*) FROM llm_calls") == [(0,)]


def _shadow_ledger(path: Path) -> None:
    clock = FixedClock(datetime(2026, 12, 1, tzinfo=UTC))
    with Ledger.open(path, clock) as ledger:
        ledger.start_run(
            mode=RunMode.DRY_RUN,
            tournament="minibench",
            provider="openrouter",
            model="m",
            settings={"shadow": True},
            code_version="test",
        )


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def test_a_run_never_writes_to_a_shadow_ledger(tmp_path: Path) -> None:
    qs = _fixture(tmp_path)
    shadow = tmp_path / "shadow.sqlite"
    _shadow_ledger(shadow)
    before = _digest(shadow)
    clock = FixedClock(datetime(2026, 12, 6, 1, tzinfo=UTC))
    with pytest.raises(SubmitError, match="a ledger of its own"):
        await _draw(qs, shadow, clock)
    assert _digest(shadow) == before
    # Its own ledger beside it: the shadow file is still byte for byte the same.
    await _draw(qs, tmp_path / "own.sqlite", clock)
    assert _digest(shadow) == before


def test_no_run_opens_a_resolution_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    real_open = builtins.open
    real_read_bytes = Path.read_bytes
    real_read_text = Path.read_text

    def spy_open(file: Any, *a: Any, **k: Any) -> Any:
        opened.append(str(file))
        return real_open(file, *a, **k)

    def spy_bytes(self: Path) -> bytes:
        opened.append(str(self))
        return real_read_bytes(self)

    def spy_text(self: Path, *a: Any, **k: Any) -> str:
        opened.append(str(self))
        return real_read_text(self, *a, **k)

    monkeypatch.chdir(REPO)
    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(Path, "read_bytes", spy_bytes)
    monkeypatch.setattr(Path, "read_text", spy_text)
    out = tmp_path / "out"
    assert main(["fbsubmit", "--question-set", str(SET_FILE), "--arm", "1", "--out", str(out)]) == 0
    assert opened
    bad = [
        p
        for p in opened
        if "resolution" in Path(p).name or "/later" in p or Path(p).name.endswith("-res.json")
    ]
    assert bad == []
    assert (out / ARM1_FILE.name).read_text(encoding="utf-8") == ARM1_FILE.read_text("utf-8")


async def test_the_dry_run_report_reads_the_ledger(tmp_path: Path) -> None:
    qs = load_question_set(_write(tmp_path, [_market(f"m{i}") for i in range(6)]))
    db = tmp_path / "dry.sqlite"
    clock = FixedClock(datetime(2026, 12, 9, 1, tzinfo=UTC))
    await _draw(qs, db, clock, sample=4, router_for=_router_for(failing={SUPER_VL}), dry_run=True)
    report = fbsubmit.dry_run_report(db, qs, (ULTRA, SUPER_VL))
    assert report["sample"] == 4
    assert report["draws_planned"] == 8
    assert report["draws_returned_in_time"] == 4
    assert report["calls"] == 8
    assert report["routes"][SUPER_VL]["outcomes"] == {"failed": 4}
    assert report["p99"]["verdict"] == "failed"
    assert report["market_questions"] == 6
    assert report["wall_minutes"] == 0.0  # the fixed clock never moves
    assert fbsubmit.dumps_report(report) == fbsubmit.dumps_report(
        fbsubmit.dry_run_report(db, qs, (ULTRA, SUPER_VL))
    )

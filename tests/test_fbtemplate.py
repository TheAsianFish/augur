"""M21's template keys, arm T, the composite X and the pin, against PLAN.md's m21-registration."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from augur import fbtemplate
from augur.fbdataset import DQuestion, History
from augur.fbtemplate import ManifestChanged, TemplateError, TemplateHistory

REPO = Path(__file__).resolve().parent.parent


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"_m21_{name}", REPO / "scripts" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ex = _script("extract_dataset_questions")


# -- item 1: the template key -------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "qid", "text", "key"),
    [
        (
            "wikipedia",
            "h1",
            "According to Wikipedia, will a vaccine have been developed for Lassa fever by "
            "{resolution_date}?",
            "wikipedia:vaccine",
        ),
        (
            "wikipedia",
            "h2",
            "According to Wikipedia, will Gukesh D have an Elo rating on {resolution_date} that's "
            "at least 1% higher than on {forecast_due_date}?",
            "wikipedia:fide-elo",
        ),
        (
            "wikipedia",
            "h3",
            "According to Wikipedia, will R Praggnanandhaa have a FIDE ranking on "
            "{resolution_date} as high or higher than their ranking on {forecast_due_date}?",
            "wikipedia:fide-rank",
        ),
        (
            "wikipedia",
            "h4",
            "According to Wikipedia, will Pan Zhanle still hold the world record for 100m "
            "freestyle in long course (50 metres) swimming pools on {resolution_date}?",
            "wikipedia:swimming-record",
        ),
        ("wikipedia", "h5", "Some new Wikipedia template?", "wikipedia"),
        (
            "acled",
            "a1",
            "Will there be more than ten times as many 'Battles' in Nauru for the 30 days before "
            "{resolution_date} compared to one plus the 30-day average of 'Battles' over ...?",
            "acled:ten-times",
        ),
        (
            "acled",
            "a2",
            "Will there be more 'Battles' in Algeria for the 30 days before {resolution_date} "
            "compared to the 30-day average of 'Battles' over the 360 days ...?",
            "acled:30-day-average",
        ),
        ("dbnomics", "meteofrance_TEMPERATURE_celsius.07005.D", "...", "dbnomics:meteofrance"),
        ("dbnomics", "ECB_EXR_D.H01.CYP.NN00.A", "...", "dbnomics:ECB"),
        (
            "yfinance",
            "JBL",
            "Will JBL's market close price on ... be higher ...?",
            "yfinance:one-ticker",
        ),
        (
            "yfinance",
            "WDC_PEP",
            "Will Western Digital Corporation (WDC) have a higher rate of return than PepsiCo?",
            "yfinance:two-tickers",
        ),
        (
            "serpapi",
            "flight_departure_delay__sq322-sin-lhr",
            "...",
            "serpapi:flight_departure_delay",
        ),
        ("fred", "BAA10Y", "Will Moody's ... have increased by ...?", "fred"),
    ],
)
def test_the_template_key_follows_the_registered_rules(
    source: str, qid: str, text: str, key: str
) -> None:
    assert ex.template_key(source, qid, text) == key


def test_only_the_first_line_of_the_question_is_read() -> None:
    text = "Will JBL's close be higher?\n\ne.g. a higher rate of return than its peers"
    assert ex.template_key("yfinance", "JBL", text) == "yfinance:one-ticker"


def _qset(due: str, questions: list[dict[str, Any]]) -> dict[str, Any]:
    return {"question_set": f"{due}-llm.json", "forecast_due_date": due, "questions": questions}


def _q(source: str, qid: str, text: str, dates: list[str], freeze: str) -> dict[str, Any]:
    return {
        "source": source,
        "id": qid,
        "question": text,
        "resolution_dates": dates,
        "freeze_datetime": freeze,
        "freeze_datetime_value": 1.0,
        "url": "",
    }


def test_a_cut_writes_the_template_and_all_forms_keeps_serpapi() -> None:
    qs = _qset(
        "2026-11-08",
        [
            _q("serpapi", "flight_departure_delay__x", "Will the delay ...?", ["2026-11-15"], "F"),
            _q(
                "yfinance",
                "A_B",
                "Will A have a higher rate of return than B?",
                ["2026-11-15"],
                "F",
            ),
            _q("fred", "BAA10Y", "Will it have increased?", ["2026-11-15"], "F"),
        ],
    )
    rows = [
        {"source": s, "id": i, "resolution_date": "2026-11-15", "resolved": True, "resolved_to": 1}
        for s, i in (
            ("serpapi", "flight_departure_delay__x"),
            ("yfinance", "A_B"),
            ("fred", "BAA10Y"),
        )
    ]
    res = {"question_set": "2026-11-08-llm.json", "resolutions": rows}
    plain = ex.cut(qs, res, "2026-11-30")
    assert [q["template"] for q in plain["questions"]] == ["fred"]
    every = ex.cut(qs, res, "2026-11-30", all_forms=True)
    assert sorted(q["template"] for q in every["questions"]) == [
        "fred",
        "serpapi:flight_departure_delay",
        "yfinance:two-tickers",
    ]


def test_templates_and_prospective_read_question_sets_alone(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    wiki = "According to Wikipedia, will a vaccine have been developed for X by {resolution_date}?"
    acled = "Will there be more 'Battles' in Y ... compared to the 30-day average of ...?"
    early = _qset(
        "2026-09-27",
        [
            _q("wikipedia", "w", wiki, ["2026-10-04", "2026-11-29", "2027-01-12"], "2026-09-17"),
            _q("fred", "F1", "Will it have increased?", ["2026-12-26"], "2026-09-17"),
            _q("fred", "F2", "Will it have increased?", ["2026-12-26"], "2026-09-17"),
        ],
    )
    late = _qset(
        "2026-11-22",
        [
            _q("acled", "c", acled, ["2026-11-29", "2026-12-22"], "2026-11-12"),
            _q("fred", "F3", "Will it have increased?", ["2026-11-29", "2026-12-22"], "2026-11-12"),
        ],
    )
    (raw / "2026-09-27-llm.json").write_text(json.dumps(early))
    (raw / "2026-11-22-llm.json").write_text(json.dumps(late))
    # A later set on disk is never read (the pin stops at 2026-11-22).
    (raw / "2026-12-06-llm.json").write_text("not json")
    gate = tmp_path / "gate.json"
    gate.write_text(
        json.dumps(
            {
                "question_set": "2026-09-27",
                "instances": [
                    {"source": "fred", "id": "F1", "resolution_date": "2026-12-26"},
                    {"source": "wikipedia", "id": "w", "resolution_date": "2026-11-29"},
                ],
            }
        )
    )
    t = ex.templates(raw, "2026-11-30")
    assert set(t["question_sets"]) == {"2026-09-27", "2026-11-22"}
    assert t["templates"]["2026-11-22"] == {"acled:30-day-average": ["c"], "fred": ["F3"]}
    p = ex.prospective(raw, gate)
    got = {(r["id"], r["resolution_date"]): (r["group"], r["gate"]) for r in p["instances"]}
    assert got == {
        ("w", "2026-11-29"): ("a", True),
        ("F1", "2026-12-26"): ("d", True),
        ("c", "2026-12-22"): ("b", False),
        ("F3", "2026-12-22"): ("c", False),
    }
    gate.write_text(
        json.dumps(
            {
                "question_set": "2026-09-27",
                "instances": [{"source": "fred", "id": "nope", "resolution_date": "2026-12-26"}],
            }
        )
    )
    with pytest.raises(ex.ExtractError):
        ex.prospective(raw, gate)


# -- items 2 to 5: the arms ----------------------------------------------------------------

FREEZE = datetime(2026, 9, 17, tzinfo=UTC)


def _dq(
    qset: str, source: str, qid: str, outcomes: list[tuple[date, int]], freeze: datetime
) -> DQuestion:
    return DQuestion(qset, source, qid, freeze, None, "", tuple(outcomes))


def _arms(qs: list[DQuestion], keys: dict[tuple[str, str, str], str], **kw: Any) -> Any:
    args: dict[str, Any] = {
        "source": "wikipedia",
        "series": "wikipedia:new",
        "template": "wikipedia:vaccine",
        "freeze": FREEZE,
        "history": History(qs),
        "templates": TemplateHistory(qs, keys),
    }
    args.update(kw)
    return fbtemplate.arms(**args)


def _history(
    n_known: int, *, late: int = 0, yes: int = 0
) -> tuple[list[DQuestion], dict[Any, str]]:
    """``n_known`` vaccine outcomes (all 0 except ``yes``) dated 14 days or more before the
    freeze, and ``late`` outcomes of 1 dated from 13 days before the freeze to after it."""
    known_day = FREEZE.date() - timedelta(days=14)
    qs: list[DQuestion] = []
    keys: dict[tuple[str, str, str], str] = {}
    for i in range(n_known):
        q = _dq("2026-08-30", "wikipedia", f"k{i}", [(known_day, 1 if i < yes else 0)], FREEZE)
        qs.append(q)
        keys[(q.question_set, q.source, q.id)] = "wikipedia:vaccine"
    for i in range(late):
        day = FREEZE.date() - timedelta(days=13) + timedelta(days=i)
        q = _dq("2026-08-30", "wikipedia", f"l{i}", [(day, 1)], FREEZE)
        qs.append(q)
        keys[(q.question_set, q.source, q.id)] = "wikipedia:vaccine"
    return qs, keys


def test_the_pin_reads_no_outcome_from_the_last_14_days_or_after_the_freeze() -> None:
    qs, keys = _history(20, late=30)
    a = _arms(qs, keys)
    # Thirty outcomes of 1, dated from 13 days before the freeze to 16 days after it,
    # change nothing: only the 20 known outcomes (all 0) are counted.
    assert (a.template_yes, a.template_n) == (0, 20)
    assert a.t == pytest.approx(1 / 22)
    assert a.latest_known == FREEZE.date() - timedelta(days=14)
    alone, keys_alone = _history(20)
    assert _arms(alone, keys_alone) == a


def test_t_needs_twenty_outcomes_and_falls_back_to_c_then_b() -> None:
    qs, keys = _history(19, yes=19)
    a = _arms(qs, keys)
    assert a.t_rule == "B"
    assert a.t == a.b == a.c
    assert a.x_rule == "B"
    assert a.x == a.b
    assert a.t0 == a.c  # the template has 19 known outcomes: T0 is T
    own = _dq("2026-08-30", "wikipedia", "new", [(FREEZE.date() - timedelta(days=20), 1)], FREEZE)
    keys[("2026-08-30", "wikipedia", "new")] = "wikipedia:fide-elo"
    b = _arms([*qs, own], keys)
    assert b.t_rule == "C"
    assert b.t == b.c != b.b
    qs, keys = _history(20, yes=20)
    c = _arms(qs, keys)
    assert c.t_rule == "T"
    assert c.t == pytest.approx(21 / 22)
    assert c.x == c.t == c.t0


def test_t0_is_a_half_where_the_template_has_no_known_outcome() -> None:
    qs, keys = _history(0, late=5)
    a = _arms(qs, keys)
    assert a.template_n == 0
    assert a.t_rule == "B"
    assert a.t0 == 0.5
    assert a.t == a.c


def test_a_template_with_no_outcome_in_the_files_is_a_half_and_s_wins_on_temperatures() -> None:
    qs, keys = _history(30)
    a = _arms(qs, keys, template="serpapi:flight_departure_delay", source="serpapi")
    assert (a.t, a.t0, a.x, a.t_rule, a.x_rule) == (0.5, 0.5, 0.5, "0.5", "0.5")
    s = _arms(qs, keys, s=0.123)
    assert s.x == 0.123
    assert s.x_rule == "S"
    assert s.t_rule == "T"


def test_a_question_without_a_template_key_is_refused() -> None:
    qs, keys = _history(3)
    with pytest.raises(TemplateError, match="no template key"):
        TemplateHistory(qs, {})
    assert keys


# -- items 6 and 7: the committed pin ---------------------------------------------------------


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    return fbtemplate.verify(REPO)


def test_the_committed_manifest_is_the_pin(manifest: dict[str, Any]) -> None:
    rows = manifest["instances"]
    assert Counter(r["group"] for r in rows) == {"a": 300, "b": 556, "c": 369, "d": 124}
    assert sum(r["gate"] for r in rows) == 248
    a = [r for r in rows if r["group"] == "a"]
    assert sum(r["t_rule"] == "T" for r in a) == 250
    rank = [r for r in a if r["template"] == "wikipedia:fide-rank" and r["t_rule"] == "T"]
    assert len(rank) == 66
    # P75's "(506)" is a counting slip noted under the registration: (b) holds 456 ACLED
    # instances and 100 ECB ones.
    b = Counter(r["template"].split(":")[0] for r in rows if r["group"] == "b")
    assert b == {"acled": 456, "dbnomics": 100}
    assert {
        r["x_rule"] for r in rows if r["template"].startswith(("serpapi:", "yfinance:two"))
    } == {"0.5"}
    assert all(r["T"] == r["T0"] == r["X"] == 0.5 for r in a if r["question_set"] == "2026-01-04")


def test_no_pinned_forecast_rests_on_an_outcome_on_or_after_its_freeze(
    manifest: dict[str, Any],
) -> None:
    for r in manifest["instances"]:
        if r["latest_known"] is None:
            continue
        freeze = datetime.fromisoformat(r["freeze_datetime"]).date()
        known = date.fromisoformat(r["latest_known"])
        assert known + timedelta(days=14) <= freeze, r


def test_the_pin_records_every_input_hash(manifest: dict[str, Any]) -> None:
    inputs = manifest["inputs"]
    assert "data/forecastbench/m21/templates.json" in inputs
    assert "data/forecastbench/m18/holdout/2026-10-11.json" in inputs
    assert not any("later" in k for k in inputs)


def _copy_root(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for rel in ("data/forecastbench/dataset", "data/forecastbench/m18", "data/forecastbench/m21"):
        shutil.copytree(REPO / rel, root / rel)
    (root / "data/ledgers").mkdir(parents=True)
    shutil.copy(REPO / "data/ledgers/m18-dbnomics.sqlite", root / "data/ledgers")
    return root


def test_a_manifest_edited_after_the_pin_is_refused(tmp_path: Path) -> None:
    root = _copy_root(tmp_path)
    fbtemplate.verify(root)
    path = root / fbtemplate.MANIFEST
    text = path.read_text(encoding="utf-8")
    first = next(r for r in json.loads(text)["instances"] if r["X"] != 0.5)
    edited = text.replace(f'"X": {json.dumps(first["X"])}', '"X": 0.5', 1)
    assert edited != text
    path.write_text(edited, encoding="utf-8")
    with pytest.raises(ManifestChanged, match="edited after the pin"):
        fbtemplate.verify(root)
    # Even with its new hash accepted, the edit is not what the pin computes.
    with pytest.raises(ManifestChanged, match="not what the pin computes"):
        fbtemplate.verify(root, expected=fbtemplate.sha256_bytes(edited.encode()))


def test_the_pin_is_written_once(tmp_path: Path) -> None:
    root = _copy_root(tmp_path)
    with pytest.raises(TemplateError, match="written once"):
        fbtemplate.write(root)
    (root / fbtemplate.MANIFEST).unlink()
    assert fbtemplate.write(root) == fbtemplate.MANIFEST_SHA256

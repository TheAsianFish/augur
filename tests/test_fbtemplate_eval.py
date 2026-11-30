"""M21's reading of the pinned instances, on hand-built outcomes (item 8 to 11)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from augur import fbdataset_eval, fbtemplate_eval
from augur.fbtemplate import TemplateError

Key = tuple[str, str, str, str]


def _row(
    i: int,
    group: str,
    template: str,
    *,
    t: float,
    b: float = 0.3,
    c: float = 0.3,
    x: float | None = None,
    t_rule: str = "T",
    gate: bool = False,
) -> dict[str, Any]:
    source = template.split(":", 1)[0]
    return {
        "group": group,
        "question_set": "2026-09-27",
        "source": source,
        "id": f"q{i}",
        "resolution_date": "2026-12-26",
        "template": template,
        "gate": gate,
        "T": t,
        "T0": t,
        "X": t if x is None else x,
        "B": b,
        "C": c,
        "t_rule": t_rule,
    }


def _key(r: dict[str, Any]) -> Key:
    return (r["question_set"], r["source"], r["id"], r["resolution_date"])


def _doc(n: int = 30) -> dict[str, Any]:
    """(a): vaccine instances T gets right; FIDE rank ones it gets wrong; (b): ACLED."""
    rows = [_row(i, "a", "wikipedia:vaccine", t=0.02, gate=i < 10) for i in range(n)]
    rows += [_row(100 + i, "a", "wikipedia:fide-rank", t=0.7) for i in range(n)]
    rows += [_row(200 + i, "b", "acled:30-day-average", t=0.2, b=0.1) for i in range(n)]
    rows += [_row(300 + i, "c", "serpapi:x", t=0.5, t_rule="0.5") for i in range(5)]
    return {"instances": rows}


def _outcomes(doc: dict[str, Any]) -> dict[Key, int]:
    out: dict[Key, int] = {}
    for r in doc["instances"]:
        if r["group"] == "c":
            continue  # not published yet
        n = int(r["id"][1:])
        if r["template"] == "wikipedia:vaccine":
            out[_key(r)] = 0
        elif r["template"] == "wikipedia:fide-rank":
            out[_key(r)] = n % 2  # a coin: T's 0.7 scores 0.29
        else:
            out[_key(r)] = 1 if n % 4 == 0 else 0  # yes share 0.25
    return out


def _stat(doc: dict[str, Any], p: float) -> dict[Key, dict[str, float]]:
    return {_key(r): {"stat-v1": p, "Naive": 0.5} for r in doc["instances"] if r["gate"]}


def _verdicts(snap: dict[str, Any]) -> dict[str, str]:
    return {h["id"]: h["verdict"] for h in snap["hypotheses"]}


def test_nothing_is_readable_before_the_reading_day() -> None:
    doc = _doc()
    snap = fbtemplate_eval.reading(doc, _outcomes(doc), _stat(doc, 0.1), "2026-12-30")
    assert snap["kind"] == "progress reading"
    assert set(_verdicts(snap).values()) == {"not yet readable"}
    progress = {p["group"]: (p["resolved"], p["planned"]) for p in snap["progress"]}
    assert progress == {"a": (60, 60), "b": (30, 30), "c": (0, 5), "d": (0, 0)}
    assert snap["resolved"] == 90


def test_on_the_reading_day_each_prediction_is_held_or_failed() -> None:
    doc = _doc()
    snap = fbtemplate_eval.reading(doc, _outcomes(doc), _stat(doc, 0.1), "2027-01-11")
    assert snap["kind"] == "registered reading"
    v = _verdicts(snap)
    # P73 pools vaccine (T right) and FIDE rank (T at 0.7 on a coin): Brier 0.1452 > 0.10.
    assert v["P73"] == "failed"
    assert v["P74"] == "held"  # Brier(T) 0.29 on the FIDE rank instances, at least 0.25
    # ACLED: Brier(T) 0.2000 on the 30-day average template, 0.05 from a coin (> 0.03).
    assert v["P75"] == "failed"
    # The gate: X 0.02 against stat-v1 0.1 on outcomes of 0: X is better, so it opens and P76
    # (predicted shut, point from 0 to +0.02) fails.
    assert v["gate"] == "opens"
    assert v["P76"] == "failed"


def test_the_gate_stays_shut_when_x_trails() -> None:
    doc = _doc()
    for r in doc["instances"]:
        if r["gate"]:
            r["X"] = 0.15
    snap = fbtemplate_eval.reading(doc, _outcomes(doc), _stat(doc, 0.1), "2027-01-11")
    v = _verdicts(snap)
    assert v["gate"] == "stays shut"
    # X − stat-v1 = 0.0225 − 0.01 = +0.0125: from 0 to +0.02, and above +0.01, so it stays shut.
    assert v["P76"] == "held"


def test_a_re_cut_after_the_reading_day_is_a_late_reading() -> None:
    assert fbtemplate_eval.kind("2027-01-12") == "late reading"
    assert fbtemplate_eval.kind(None) == "progress reading"


def test_an_entry_beside_x_is_read_only_where_it_published() -> None:
    doc = _doc()
    snap = fbtemplate_eval.reading(doc, _outcomes(doc), _stat(doc, 0.1), "2026-12-30")
    entrants = {e["entrant"]: e["n"] for e in snap["entrants"]}
    assert entrants == {"stat-v1": 10, "Naive": 10}


def test_an_interval_over_one_series_reads_the_question_level() -> None:
    c = {"clusters": 1, "low": 0.0, "high": 0.0, "question_level": {"low": -0.2, "high": 0.1}}
    assert fbtemplate_eval.interval(c) == (-0.2, 0.1)
    c["clusters"] = 5
    assert fbtemplate_eval.interval(c) == (0.0, 0.0)


def test_later_outcomes_read_only_later_recuts(tmp_path: Path) -> None:
    directory = tmp_path / "data/forecastbench/m21/later"
    directory.mkdir(parents=True)
    doc = {
        "role": "later",
        "forecast_due_date": "2026-09-27",
        "provenance": {"fetched": "2027-01-11"},
        "questions": [{"source": "acled", "id": "q1", "resolutions": {"2026-12-26": 1}}],
    }
    (directory / "2026-09-27.json").write_text(json.dumps(doc))
    got, as_of = fbtemplate_eval.later_outcomes(tmp_path)
    assert got == {("2026-09-27", "acled", "q1", "2026-12-26"): 1}
    assert as_of == "2027-01-11"
    doc["role"] = "corpus"
    (directory / "2026-09-27.json").write_text(json.dumps(doc))
    with pytest.raises(TemplateError, match="not a later re-cut"):
        fbtemplate_eval.later_outcomes(tmp_path)


def test_every_external_entry_is_named() -> None:
    def entrant(file: str, org: str, model: str) -> fbdataset_eval._Entrant:
        return fbdataset_eval._Entrant(file=file, organization=org, model=model)

    assert fbtemplate_eval.entrant_name(
        entrant("ForecastBench.naive-forecaster.json", "ForecastBench", "Naive")
    ) == ("Naive")
    assert (
        fbtemplate_eval.entrant_name(
            entrant(
                "external.a.json",
                "Anonymous 39",
                "stat-v1 (calibrated market anchor + dataset base rates)",
            )
        )
        == "stat-v1"
    )
    assert fbtemplate_eval.entrant_name(entrant("external.b.json", "Lab", "m-1")) == "Lab · m-1"
    assert fbtemplate_eval.entrant_name(entrant("ForecastBench.gpt.json", "OpenAI", "gpt")) is None


def test_the_committed_snapshot_is_a_progress_reading() -> None:
    root = Path(__file__).resolve().parent.parent
    snap = json.loads((root / fbtemplate_eval.SNAPSHOT).read_text(encoding="utf-8"))
    assert snap["manifest"]["instances"] == 1349
    assert snap["reading"]["kind"] == "progress reading"
    assert {h["verdict"] for h in snap["reading"]["hypotheses"]} == {"not yet readable"}


def test_p75_waits_for_both_of_its_halves() -> None:
    doc = _doc()
    for r in doc["instances"]:
        if r["template"] == "acled:30-day-average":
            r["template"] = "acled:ten-times"
    snap = fbtemplate_eval.reading(doc, _outcomes(doc), _stat(doc, 0.1), "2027-01-11")
    assert _verdicts(snap)["P75"] == "not yet readable"


def test_the_reading_is_as_old_as_its_oldest_re_cut(tmp_path: Path) -> None:
    directory = tmp_path / "data/forecastbench/m21/later"
    directory.mkdir(parents=True)
    for s, day in (("2026-09-27", "2027-01-11"), ("2026-11-22", "2026-12-20")):
        doc = {
            "role": "later",
            "forecast_due_date": s,
            "provenance": {"fetched": day},
            "questions": [],
        }
        (directory / f"{s}.json").write_text(json.dumps(doc))
    _got, as_of = fbtemplate_eval.later_outcomes(tmp_path)
    assert as_of == "2026-12-20"
    assert fbtemplate_eval.kind(as_of) == "progress reading"


def test_the_gate_widens_only_to_forecasts_published_by_the_reading_day() -> None:
    doc = _doc()
    # Ten more vaccine instances outside P65's list, each with a stat-v1 forecast.
    extra = [_row(400 + i, "a", "wikipedia:vaccine", t=0.02) for i in range(10)]
    doc["instances"] += extra
    forecasts = _stat(doc, 0.1)
    forecasts.update({_key(r): {"stat-v1": 0.1} for r in extra})
    outcomes = _outcomes(doc)
    on_time = fbtemplate_eval.reading(doc, outcomes, forecasts, "2027-01-11")
    assert on_time["gate"]["n"] == 20
    # The same forecasts from an archive last modified after 2027-01-11: P65's ten stay in
    # the gate, the ten widening instances drop out of it (but are still reported beside X).
    late = frozenset(_key(r) for r in doc["instances"])
    snap = fbtemplate_eval.reading(doc, outcomes, forecasts, "2027-01-11", late)
    assert snap["gate"]["n"] == 10
    assert {e["entrant"]: e["n"] for e in snap["entrants"]}["stat-v1"] == 20


def test_an_archive_is_on_time_only_if_last_modified_by_the_reading_day(tmp_path: Path) -> None:
    directory = tmp_path / "data/forecastbench/m21/later-forecasts"
    directory.mkdir(parents=True)
    for s, modified in (
        ("2026-11-08", "Mon, 11 Jan 2027 23:59:59 GMT"),
        ("2026-11-22", "Tue, 12 Jan 2027 00:00:01 GMT"),
        ("2026-09-27", None),
    ):
        doc = {
            "question_set": s,
            "entrants": [],
            "instances": [
                {
                    "source": "fred",
                    "id": "x",
                    "resolution_date": "2026-12-31",
                    "forecasts": [],
                    "imputed": [],
                }
            ],
            "provenance": {} if modified is None else {"last_modified": modified},
        }
        (directory / f"{s}.json").write_text(json.dumps(doc))
    late = fbtemplate_eval.late_forecast_keys(tmp_path)
    assert late == {
        ("2026-11-22", "fred", "x", "2026-12-31"),
        ("2026-09-27", "fred", "x", "2026-12-31"),
    }

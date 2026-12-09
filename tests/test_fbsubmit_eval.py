"""M26's arm 1 on seen data (augur.fbsubmit_eval): synthetic fixtures, then the real snapshot."""

from __future__ import annotations

import json
import time
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from augur import fbsubmit_eval as m
from augur.fbcompare import ForecastSet
from augur.fbtemplate_eval import Item
from augur.q4 import Instance

ROOT = Path(__file__).resolve().parent.parent
QS = "2026-08-02"


def _inst(fb_id: str, outcome: int, price: float | None, source: str = "polymarket") -> Instance:
    return Instance(
        key=f"{QS}:{source}:{fb_id}",
        market=f"{source}:{fb_id}",
        source=source,
        question_set=QS,
        opened=date(2026, 8, 2),
        resolved=date(2026, 9, 1),
        known=None,
        outcome=outcome,
        p=0.5,
        price=price,
    )


def _entrant(file: str, org: str, model: str, group: str) -> dict[str, Any]:
    return {
        "file": file,
        "organization": org,
        "model": model,
        "model_organization": org,
        "leaderboard_eligible": True,
        "group": group,
        "web_search": False,
    }


def _sets(rows: list[tuple[str, int, list[float | None], list[int]]]) -> dict[str, ForecastSet]:
    fs = ForecastSet.model_validate(
        {
            "question_set": QS,
            "provenance": {
                "url": "u",
                "bytes": 1,
                "sha256": "s",
                "last_modified": "l",
                "fetched": "f",
                "licence": "CC BY-SA 4.0",
                "attribution": "a",
                "extracted_by": "e",
            },
            "entrants": [
                _entrant(
                    "ForecastBench.naive-forecaster.json",
                    "ForecastBench",
                    "Naive Forecaster",
                    "baseline",
                ),
                _entrant(
                    "external.anonymous-20.1.json", "Anonymous 20", "statistical-v1", "external"
                ),
            ],
            "questions": [
                {
                    "source": "polymarket",
                    "id": fb_id,
                    "resolution_date": "2026-09-01",
                    "resolved": True,
                    "resolved_to": float(y),
                    "market_value_on_due_date": None,
                    "forecasts": forecasts,
                    "imputed": imputed,
                }
                for fb_id, y, forecasts, imputed in rows
            ],
        }
    )
    return {QS: fs}


def test_market_value_falls_back_to_half() -> None:
    assert m.market_value(0.3) == (0.3, False)
    assert m.market_value(None) == (0.5, True)
    assert m.market_value(1.7) == (0.5, True)
    assert m.market_value(-0.1) == (0.5, True)


def test_market_half_pairs_only_where_both_forecast() -> None:
    instances = [
        _inst("a", 1, 0.8),
        _inst("b", 0, None),  # unreadable freeze value: arm 1 takes 0.5
        _inst("c", 0, 0.2),
        _inst("x", 1, 0.9, source="infer"),  # not a market question (item 1)
    ]
    sets = _sets(
        [
            ("a", 1, [0.7, 0.6], []),
            ("b", 0, [0.4, None], []),  # statistical-v1 did not forecast b
            ("c", 0, [0.1, 0.3], [1]),  # statistical-v1's imputed forecast on c is left out
        ]
    )
    got = m.market_half(instances, sets)
    assert got["instances"] == 3
    assert got["left_out_not_market"] == 1
    assert got["fallbacks"] == 1
    assert got["brier_exact"] == pytest.approx((0.04 + 0.25 + 0.04) / 3)
    rows = {e["entrant"]: e for e in got["entrants"]}
    assert rows["statistical-v1"]["n"] == 1
    assert rows["statistical-v1"]["imputed_excluded"] == 1
    assert rows["statistical-v1"]["missing"] == 1
    assert rows["statistical-v1"]["arm1_brier"] == pytest.approx(0.04)
    assert rows["statistical-v1"]["entrant_brier"] == pytest.approx(0.16)
    assert rows["statistical-v1"]["diff"]["low"] is None  # one market: no interval
    naive = rows["Naive"]
    assert naive["n"] == 3
    expected = ((0.04 - 0.09) + (0.25 - 0.16) + (0.04 - 0.01)) / 3
    assert naive["diff"]["mean"] == pytest.approx(round(expected, 4))
    assert rows["stat-v1"]["n"] == 0
    assert "no forecast" in rows["stat-v1"]["note"]
    assert rows["Imputed"]["n"] == 0


def _item(n: int, y: int, x: float, b: float, extra: dict[str, float], meteo: bool = False) -> Item:
    source, ident = ("dbnomics", f"meteofrance_TEMPERATURE_{n}") if meteo else ("fred", f"S{n}")
    values = {"X": x, "B": b, **extra}
    return Item(("2026-07-05", source, ident, "2026-08-01"), y, values, f"{source}:{n % 3}", "t")


def test_dataset_half_reports_entrants_and_n_zero() -> None:
    items = [
        _item(
            i,
            i % 2,
            0.6 if i % 2 else 0.3,
            0.5,
            {"Imputed": 0.5, **({"stat-v1": 0.4} if i < 4 else {})},
            meteo=i == 5,
        )
        for i in range(8)
    ]
    got = m.dataset_half(items)
    rows = {e["entrant"]: e for e in got["entrants"]}
    assert rows["statistical-v1"]["n"] == 0
    assert "no forecast" in rows["statistical-v1"]["note"]
    assert rows["Naive"]["n"] == 0
    assert rows["stat-v1"]["n"] == 4
    assert rows["Imputed"]["n"] == 8
    assert got["meteo_france"] == 1
    # arm 1 takes B on the Meteo-France question, X elsewhere
    x = [0.3, 0.6, 0.3, 0.6, 0.3, 0.6, 0.3, 0.6]
    ys = [i % 2 for i in range(8)]
    bx = sum((p - y) ** 2 for p, y in zip(x, ys, strict=True)) / 8
    a = list(x)
    a[5] = 0.5
    ba = sum((p - y) ** 2 for p, y in zip(a, ys, strict=True)) / 8
    assert got["exact"]["Imputed"]["X"] == pytest.approx(bx - 0.25)
    assert got["exact"]["Imputed"]["arm 1"] == pytest.approx(ba - 0.25)
    assert rows["Imputed"]["brier"]["Imputed"] == 0.25


def test_mark_and_hypotheses() -> None:
    assert m.mark(0.0, 0.0, 0.03) == "held"
    assert m.mark(0.03, 0.0, 0.03) == "held"
    assert m.mark(-0.0001, 0.0, 0.03) == "failed"
    assert m.mark(None, 0.0, 0.03) == "no data"
    market = {"brier_exact": 0.105}
    dataset = {"exact": {"Imputed": {"X": 0.01, "arm 1": 0.04}}}
    hs = {h["id"]: h for h in m.hypotheses(market, dataset)}
    assert hs["P93"]["verdict"] == "failed"  # read on arm 1 as registered (0.04)
    assert hs["P93"]["x_with_s_on_meteo"]["verdict"] == "held"
    assert hs["P94"]["verdict"] == "no data"
    assert hs["P95"]["verdict"] == "held"
    assert all(h["label"] == "seen data" for h in hs.values())
    hs = {h["id"]: h for h in m.hypotheses({"brier_exact": 0.1101}, dataset)}
    assert hs["P95"]["verdict"] == "failed"


def test_dumps_is_byte_stable() -> None:
    a = {"b": [1, {"z": 0.5, "a": None}], "a": "é"}
    b = {"a": "é", "b": [1, {"a": None, "z": 0.5}]}
    assert m.dumps(a) == m.dumps(b)
    assert m.dumps(a).endswith("\n")
    assert "é" in m.dumps(a)


def test_committed_snapshot_matches_a_fresh_run() -> None:
    if not (ROOT / m.SNAPSHOT).exists():
        pytest.skip(f"no {m.SNAPSHOT}")
    start = time.monotonic()
    lines: list[str] = []
    assert m.main(ROOT, check=True, out=lines.append) == 0, lines
    assert time.monotonic() - start < 60
    snap = json.loads((ROOT / m.SNAPSHOT).read_text(encoding="utf-8"))
    assert snap["label"].startswith("seen data")
    assert {h["id"] for h in snap["hypotheses"]} == {"P93", "P94", "P95"}

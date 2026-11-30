"""Cut ForecastBench's question and resolution sets down to their dataset questions (M15).

    python -I scripts/extract_dataset_questions.py RAW_DIR OUT_DIR --fetched 2026-11-26

``RAW_DIR`` holds the files as published, renamed ``<set>-llm.json`` and
``<set>-res.json`` (the question set and its resolution set, from
``forecastingresearch/forecastbench-datasets``, ``datasets/question_sets``
and ``datasets/resolution_sets``). For every 2026 set from :data:`FIRST` to
:data:`LAST`, writes ``OUT_DIR/<set>.json``: each single-series dataset
question (source, id, freeze instant, freeze value, URL) with its outcome at
every resolution date the resolution set resolves to 0 or 1, and the count
of everything left out, by reason. A provenance header gives both files'
URLs, sizes, SHA-256 and the fetch date. The sets from :data:`CORPUS_FIRST`
on are the scored corpus; the earlier ones are history only
(PLAN.md, ``m15-registration``, items 1 and 2).

M18 adds ``--sets`` (cut these due dates, any year range) and ``--role``
(``holdout`` for the 2026-10-11 and 2026-10-25 sets, ``later`` for a re-cut of
earlier sets at a later fetch day, read for the confirmatory instances), and
counts the two-ticker return questions ``yfinance`` asks from 2026-10-11 on as
out of scope (``m18-registration``, item 12, P66).

M21 writes a ``template`` key into every question it keeps (:func:`template_key`,
PLAN.md, ``m21-registration``, item 1), adds ``--all-forms`` (keep ``serpapi`` and
the two-ticker form too, for M21's re-cut of the outcomes it scores) and
``--templates DIR``, which reads the question sets alone, never a resolution
set: ``DIR/templates.json`` (every dataset question's template key, by set) and
``DIR/prospective.json`` (M21's pinned instances, item 6, with ``--gate`` naming
P65's instance list).

The files are untrusted data: read only as JSON, standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

BASE = "https://raw.githubusercontent.com/forecastingresearch/forecastbench-datasets/main/datasets"
LICENCE = "ForecastBench datasets, Forecasting Research Institute, CC BY-SA 4.0"
DATASET_SOURCES = frozenset({"acled", "dbnomics", "fred", "wikipedia", "yfinance"})
ALL_FORMS_SOURCES = DATASET_SOURCES | {"serpapi"}
"""With ``--all-forms`` (M21): every dataset source a 2026 set asks about."""
MARKET_SOURCES = frozenset({"manifold", "metaculus", "polymarket", "infer", "kalshi"})
FIRST = "2026-01-04"
CORPUS_FIRST = "2026-07-05"
LAST = "2026-09-27"
TEMPLATES_LAST = "2026-11-22"
"""M21 reads the question sets up to this one, and none later (``m21-registration``)."""
WIKIPEDIA_WINDOW = ("2026-11-29", "2027-01-11")
WINDOW = ("2026-11-30", "2027-01-11")
PIN_SETS = frozenset({"2026-11-08", "2026-11-22"})


class ExtractError(ValueError):
    """The input is not what this script expects; nothing is written."""


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _outcome(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value) if value in (0, 1) else None


def _freeze_value(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def template_key(source: str, qid: str, text: str) -> str:
    """M21's template key, from the first line of the question text (item 1).

    The first rule that matches wins; a question no rule matches gets its source.
    """
    first = text.split("\n", 1)[0]
    if source == "wikipedia":
        for phrase, key in (
            ("will a vaccine have been developed for", "vaccine"),
            ("Elo rating", "fide-elo"),
            ("FIDE ranking", "fide-rank"),
            ("still hold the world record", "swimming-record"),
        ):
            if phrase in first:
                return f"wikipedia:{key}"
    elif source == "acled":
        if "more than ten times as many" in first:
            return "acled:ten-times"
        if "30-day average" in first:
            return "acled:30-day-average"
    elif source == "dbnomics" and "_" in qid:
        return f"dbnomics:{qid.split('_', 1)[0]}"
    elif source == "yfinance":
        return "yfinance:two-tickers" if "rate of return than" in first else "yfinance:one-ticker"
    elif source == "serpapi" and "__" in qid:
        return f"serpapi:{qid.split('__', 1)[0]}"
    return source


def cut(
    questions: dict[str, Any],
    resolutions: dict[str, Any],
    fetched: str,
    *,
    all_forms: bool = False,
) -> dict[str, Any]:
    """One set's single-series dataset questions with their resolved outcomes.

    ``fetched`` (ISO day) splits the listed dates with no resolved row into
    those still ahead (a horizon not reached) and those already past. With
    ``all_forms`` (M21) ``serpapi`` and the two-ticker form are kept as well.
    """
    sources = ALL_FORMS_SOURCES if all_forms else DATASET_SOURCES
    if questions.get("question_set") != resolutions.get("question_set"):
        raise ExtractError(
            f"the resolution set resolves {resolutions.get('question_set')!r}, "
            f"not {questions.get('question_set')!r}"
        )
    removed: dict[str, int] = {}

    def remove(reason: str, n: int = 1) -> None:
        removed[reason] = removed.get(reason, 0) + n

    resolved: dict[tuple[str, str], dict[str, int]] = {}
    for r in resolutions.get("resolutions", []):
        if str(r.get("source")) not in sources or not isinstance(r.get("id"), str):
            continue
        key = (str(r["source"]), str(r["id"]))
        day = str(r.get("resolution_date"))[:10]
        y = _outcome(r.get("resolved_to")) if r.get("resolved") is True else None
        if y is None:
            remove("a dated row not resolved to 0 or 1")
            continue
        if day in resolved.setdefault(key, {}):
            raise ExtractError(f"{key[0]}:{key[1]} is resolved twice at {day}")
        resolved[key][day] = y
    kept: list[dict[str, Any]] = []
    total = 0
    for q in questions.get("questions", []):
        source = str(q.get("source"))
        if source in MARKET_SOURCES:
            continue
        total += 1
        if source not in sources:
            remove(f"another dataset source ({source})")
            continue
        if not isinstance(q.get("id"), str):
            remove("a pair question (a list of ids)")
            continue
        text = str(q.get("question", ""))
        if not all_forms and source == "yfinance" and "rate of return than" in text:
            remove("a two-ticker return question (the form from 2026-10-11)")
            resolved.pop((source, str(q["id"])), None)
            continue
        key = (source, str(q["id"]))
        outcomes = resolved.pop(key, {})
        listed = [str(d)[:10] for d in q.get("resolution_dates") or []]
        missing = [d for d in listed if d not in outcomes]
        ahead = [d for d in missing if d > fetched]
        if ahead:
            remove("a listed resolution date after the fetch day", len(ahead))
        if len(missing) > len(ahead):
            remove(
                "a listed past resolution date with no row resolved to 0 or 1",
                len(missing) - len(ahead),
            )
        if not outcomes:
            remove("a question with no resolved date")
            continue
        kept.append(
            {
                "source": source,
                "id": key[1],
                "freeze_datetime": str(q.get("freeze_datetime")),
                "freeze_value": _freeze_value(q.get("freeze_datetime_value")),
                "url": str(q.get("url") or ""),
                "resolutions": dict(sorted(outcomes.items())),
                "template": template_key(source, key[1], text),
            }
        )
    if resolved:
        remove("a resolution row whose question is not in the question set", len(resolved))
    return {
        "question_set": str(questions.get("question_set")),
        "forecast_due_date": str(questions.get("forecast_due_date")),
        "dataset_questions": total,
        "removed": dict(sorted(removed.items())),
        "questions": sorted(kept, key=lambda d: (d["source"], d["id"])),
    }


# -- M21: the template keys and the pinned instances, from question sets alone ----------


def _set_files(raw: Path) -> list[tuple[str, Path]]:
    files = sorted(
        (p.name.removesuffix("-llm.json"), p)
        for p in raw.glob("2026-*-llm.json")
        if FIRST <= p.name[:10] <= TEMPLATES_LAST
    )
    if not files:
        raise ExtractError(f"no question set from {FIRST} to {TEMPLATES_LAST} in {raw}")
    return files


def _file_entry(s: str, path: Path) -> dict[str, Any]:
    return {
        "url": f"{BASE}/question_sets/{s}-llm.json",
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
    }


def _dataset_questions(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The single-series dataset questions of a question set (any dataset source)."""
    return [
        q
        for q in doc.get("questions", [])
        if str(q.get("source")) in ALL_FORMS_SOURCES and isinstance(q.get("id"), str)
    ]


def templates(raw: Path, fetched: str) -> dict[str, Any]:
    """Every dataset question's template key, by set and template (item 1)."""
    sets: dict[str, Any] = {}
    keys: dict[str, dict[str, list[str]]] = {}
    for s, path in _set_files(raw):
        doc = json.loads(path.read_text(encoding="utf-8"))
        if str(doc.get("forecast_due_date"))[:10] != s:
            raise ExtractError(f"{path.name} is due {doc.get('forecast_due_date')}, not {s}")
        sets[s] = _file_entry(s, path)
        by: dict[str, list[str]] = {}
        for q in _dataset_questions(doc):
            key = template_key(str(q["source"]), str(q["id"]), str(q.get("question", "")))
            by.setdefault(key, []).append(str(q["id"]))
        keys[s] = {k: sorted(v) for k, v in sorted(by.items())}
    return {
        "fetched": fetched,
        "licence": LICENCE,
        "extracted_by": "scripts/extract_dataset_questions.py --templates",
        "rule": "PLAN.md, m21-registration, item 1; question sets only, no resolution set read",
        "question_sets": sets,
        "templates": keys,
    }


def prospective(raw: Path, gate_path: Path) -> dict[str, Any]:
    """M21's pinned instances (item 6), from the question sets and P65's list alone."""
    gate = json.loads(gate_path.read_text(encoding="utf-8"))
    gate_set = str(gate["question_set"])
    in_gate = {
        (str(r["source"]), str(r["id"]), str(r["resolution_date"])) for r in gate["instances"]
    }
    rows: list[dict[str, Any]] = []
    found_gate: set[tuple[str, str, str]] = set()
    for s, path in _set_files(raw):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for q in _dataset_questions(doc):
            source, qid = str(q["source"]), str(q["id"])
            key = template_key(source, qid, str(q.get("question", "")))
            for r in q.get("resolution_dates") or []:
                day = str(r)[:10]
                if source == "wikipedia" and WIKIPEDIA_WINDOW[0] <= day <= WIKIPEDIA_WINDOW[1]:
                    group = "a"
                elif key.startswith("acled:") or key == "dbnomics:ECB":
                    group = "b" if WINDOW[0] <= day <= WINDOW[1] else ""
                elif s in PIN_SETS and WINDOW[0] <= day <= WINDOW[1]:
                    group = "c"
                else:
                    group = ""
                if s == gate_set and (source, qid, day) in in_gate:
                    found_gate.add((source, qid, day))
                    group = group or "d"
                if not group:
                    continue
                rows.append(
                    {
                        "group": group,
                        "question_set": s,
                        "source": source,
                        "id": qid,
                        "freeze_datetime": str(q.get("freeze_datetime")),
                        "resolution_date": day,
                        "template": key,
                        "gate": s == gate_set and (source, qid, day) in in_gate,
                    }
                )
    if found_gate != in_gate:
        raise ExtractError(f"{len(in_gate - found_gate)} of P65's instances are not in the sets")
    rows.sort(key=lambda d: (d["question_set"], d["source"], d["id"], d["resolution_date"]))
    return {
        "rule": "PLAN.md, m21-registration, item 6: (a) wikipedia, r 2026-11-29 to 2027-01-11; "
        "(b) acled and dbnomics:ECB, r 2026-11-30 to 2027-01-11; (c) every other dataset "
        "instance of the 2026-11-08 and 2026-11-22 sets in that window; (d) the rest of P65's",
        "gate_list_sha256": sha256(gate_path),
        "instances": rows,
    }


def dumps(doc: dict[str, Any]) -> str:
    """Sorted keys; each question on a line of its own (byte-stable)."""
    lines = ["{"]
    keys = sorted(doc)
    for n, key in enumerate(keys):
        value = doc[key]
        end = "," if n < len(keys) - 1 else ""
        if isinstance(value, list):
            lines.append(f" {json.dumps(key)}: [")
            for m, item in enumerate(value):
                comma = "," if m < len(value) - 1 else ""
                lines.append("  " + json.dumps(item, sort_keys=True, ensure_ascii=False) + comma)
            lines.append(f" ]{end}")
        else:
            body = json.dumps(value, sort_keys=True, indent=1, ensure_ascii=False)
            lines.append(f" {json.dumps(key)}: " + body.replace("\n", "\n ") + end)
    lines.append("}")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("raw", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--fetched", required=True, help="the day the files were fetched")
    parser.add_argument(
        "--sets",
        help="comma-separated due dates to cut instead of every set from FIRST to LAST (M18)",
    )
    parser.add_argument(
        "--role", help="the role to write instead of corpus or history (M18: holdout, later)"
    )
    parser.add_argument(
        "--all-forms", action="store_true", help="keep serpapi and the two-ticker form (M21)"
    )
    parser.add_argument(
        "--templates",
        type=Path,
        metavar="DIR",
        help="M21: write DIR/templates.json and DIR/prospective.json from the question sets "
        "alone (OUT is ignored; no resolution set is read)",
    )
    parser.add_argument("--gate", type=Path, default=Path("data/forecastbench/m18/gate.json"))
    args = parser.parse_args(argv)
    if args.templates is not None:
        args.templates.mkdir(parents=True, exist_ok=True)
        tdoc = templates(args.raw, args.fetched)
        pdoc = prospective(args.raw, args.gate)
        (args.templates / "templates.json").write_text(dumps(tdoc), encoding="utf-8")
        (args.templates / "prospective.json").write_text(dumps(pdoc), encoding="utf-8")
        n = sum(len(v) for by in tdoc["templates"].values() for v in by.values())
        print(
            f"{len(tdoc['question_sets'])} question sets, {n} dataset questions keyed; "
            f"{len(pdoc['instances'])} prospective instances"
        )
        return 0
    if args.sets:
        sets = sorted(s.strip() for s in args.sets.split(",") if s.strip())
        absent = [s for s in sets if not (args.raw / f"{s}-llm.json").exists()]
        if absent:
            raise ExtractError(f"no question set {', '.join(absent)} in {args.raw}")
    else:
        sets = sorted(
            p.name.removesuffix("-llm.json")
            for p in args.raw.glob("2026-*-llm.json")
            if FIRST <= p.name[:10] <= LAST
        )
    if not sets:
        raise ExtractError(f"no question set from {FIRST} to {LAST} in {args.raw}")
    args.out.mkdir(parents=True, exist_ok=True)
    for s in sets:
        qpath, rpath = args.raw / f"{s}-llm.json", args.raw / f"{s}-res.json"
        if not rpath.exists():
            raise ExtractError(f"{s}: no resolution set {rpath.name}")
        doc = cut(
            json.loads(qpath.read_text(encoding="utf-8")),
            json.loads(rpath.read_text(encoding="utf-8")),
            args.fetched,
            all_forms=args.all_forms,
        )
        if doc["forecast_due_date"] != s:
            raise ExtractError(f"{qpath.name} is due {doc['forecast_due_date']}, not {s}")
        doc["role"] = args.role or ("corpus" if s >= CORPUS_FIRST else "history")
        doc["provenance"] = {
            "licence": LICENCE,
            "fetched": args.fetched,
            "extracted_by": "scripts/extract_dataset_questions.py",
            "questions": {
                "url": f"{BASE}/question_sets/{s}-llm.json",
                "bytes": qpath.stat().st_size,
                "sha256": sha256(qpath),
            },
            "resolutions": {
                "url": f"{BASE}/resolution_sets/{s}_resolution_set.json",
                "bytes": rpath.stat().st_size,
                "sha256": sha256(rpath),
            },
        }
        (args.out / f"{s}.json").write_text(dumps(doc), encoding="utf-8")
        n = sum(len(q["resolutions"]) for q in doc["questions"])
        print(f"{s} ({doc['role']}): {len(doc['questions'])} questions, {n} instances")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

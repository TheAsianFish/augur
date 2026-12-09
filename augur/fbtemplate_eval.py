"""M21's rows: arm T and the composite X on seen data, and on the pinned instances.

Reads only committed files, calls no model and no network:

* the pin (:data:`augur.fbtemplate.MANIFEST`), after :func:`augur.fbtemplate.verify`
  has checked its hash and recomputed every forecast;
* M15's extract and comparator cut (through :func:`augur.fbdataset_eval.build_rows`)
  and M18's hold-out with its baselines, for the replication of seen data
  (PLAN.md, ``m21-registration``, item 13);
* the later re-cuts that carry the pinned instances' outcomes and the
  entrants' forecasts as they are published (``m21/later``,
  ``m21/later-forecasts``, item 8), when they exist.

Every difference is Brier(first) − Brier(second), paired by instance, with a
95% interval from 10,000 bootstrap resamples (seed 20261119) over series, and
the question-level interval beside it (item 9). ``augur fbcompare`` writes
:data:`SNAPSHOT`; ``--check`` re-runs and compares byte for byte, as ``make
eval`` does; ``augur report`` renders it.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from augur import fbdataset, fbdataset_eval, fbseason, fbseason_eval, fbtemplate
from augur.fbdataset import History, brier
from augur.fbtemplate import TemplateError, TemplateHistory
from augur.score import DEFAULT_RESAMPLES, DEFAULT_SEED, paired_many

SNAPSHOT = Path("data/forecastbench/m21-composite.json")
LABEL = "a backtest row in raw Brier on matched instances, never a Brier Index (item 14)"
REPLICATION_LABEL = (
    "a replication of seen data: M15's corpus and M18's hold-out had been looked at before "
    "the registration (the plan's scratch run put T at 0.0435 against B at 0.158 on the "
    "corpus's 882 Wikipedia instances), so no verdict is read on them"
)
CAUTION = (
    "M19's caution: on C4 an early subset's level (yes share, Brier) was far from the full "
    "set's while its paired comparisons moved little; a progress reading is not the "
    "registered reading and marks nothing held or failed"
)
FEW_SERIES = 8
ARMS: tuple[str, ...] = ("A", "B", "C", "T", "T0", "X")
CORPUS_ENTRANTS: tuple[str, ...] = ("Naive", "stat-v1", "hybrid ensemble 1", "model-4")
GATE_BOUND = 0.01


@dataclass(frozen=True)
class Item:
    """One scored instance: its forecasters' values, outcome, series and template."""

    key: tuple[str, str, str, str]
    y: int
    values: dict[str, float]
    series: str
    template: str
    group: str = ""
    t_rule: str = ""

    @property
    def source(self) -> str:
        return self.key[1]


def _r(x: float, digits: int = 4) -> float:
    return round(x, digits)


def _with(items: Sequence[Item], *names: str) -> list[Item]:
    return [i for i in items if all(n in i.values for n in names)]


def _briers_exact(items: Sequence[Item], names: Sequence[str]) -> dict[str, float]:
    return {
        n: statistics.fmean(brier(i.values[n], i.y) for i in items)
        for n in names
        if items and all(n in i.values for i in items)
    }


def _briers(items: Sequence[Item], names: Sequence[str]) -> dict[str, float]:
    return {n: _r(b) for n, b in _briers_exact(items, names).items()}


Want = tuple[str, str, str, Sequence[Item]]


def diffs(wants: Sequence[Want]) -> list[dict[str, Any]]:
    """Each wanted difference, series-clustered, with the question-level interval (item 9)."""
    kept = [w for w in wants if w[3]]
    pairs: list[tuple[list[float], list[float], list[Hashable] | None]] = []
    for _g, first, second, items in kept:
        a = [brier(i.values[first], i.y) for i in items]
        b = [brier(i.values[second], i.y) for i in items]
        pairs.append((a, b, [i.series for i in items]))
        pairs.append((a, b, None))
    ests = paired_many(pairs)
    out = []
    for n, (group, first, second, _items) in enumerate(kept):
        e, q = ests[2 * n], ests[2 * n + 1]
        out.append(
            {
                "group": group,
                "first": first,
                "second": second,
                "n": e.n,
                "mean": e.mean,
                "low": e.low,
                "high": e.high,
                "clusters": e.clusters,
                "question_level": {"low": q.low, "high": q.high},
            }
        )
    return out


def find(rows: Sequence[dict[str, Any]], group: str, first: str, second: str) -> dict[str, Any]:
    for c in rows:
        if (c["group"], c["first"], c["second"]) == (group, first, second):
            return c
    raise TemplateError(f"internal: no comparison {group} {first} − {second}")


def interval(c: Mapping[str, Any]) -> tuple[float, float]:
    """What a verdict reads: the series interval, or the question level with one series."""
    if c["clusters"] < 2:
        return float(c["question_level"]["low"]), float(c["question_level"]["high"])
    return float(c["low"]), float(c["high"])


def _table(groups: Sequence[tuple[str, Sequence[Item]]], names: Sequence[str]) -> list[Any]:
    return [
        {
            "group": g,
            "n": len(sub),
            "series": len({i.series for i in sub}),
            "yes_share": _r(statistics.fmean(i.y for i in sub)) if sub else None,
            "brier": _briers(sub, names),
        }
        for g, sub in groups
        if sub
    ]


# -- the replication of seen data (item 13) ----------------------------------------------------


def _pin_history(root: Path) -> tuple[fbdataset.Loaded, History, TemplateHistory]:
    loaded, questions = fbtemplate.pin_questions(root)
    keys = fbtemplate.load_templates(root)
    return loaded, History(questions), TemplateHistory(questions, keys)


def corpus(root: Path, obs: Mapping[int, Mapping[date, float]]) -> dict[str, Any]:
    """M15's seven corpus sets with T, T0 and X added, beside the entrants: no verdict."""
    return _seen("corpus", corpus_items(root, obs), CORPUS_ENTRANTS)


def corpus_items(root: Path, obs: Mapping[int, Mapping[date, float]]) -> list[Item]:
    """M15's corpus instances, each with M15's arms, the entrants, T, T0, X and B+S."""
    rows, _meta = fbdataset_eval.build_rows(root)
    loaded, history, templates = _pin_history(root)
    keys = fbtemplate.load_templates(root)
    targets = [
        (r.inst.question, r.inst.resolution_date)
        for r in rows
        if fbseason.is_meteo(r.inst.question)
    ]
    s_values = fbtemplate.season_s(targets, loaded, obs)
    items: list[Item] = []
    for r in rows:
        q = r.inst.question
        template = keys[(q.question_set, q.source, q.id)]
        meteo = fbseason.is_meteo(q)
        s = s_values[(q.question_set, q.id, r.inst.resolution_date)] if meteo else None
        a = fbtemplate.arms(
            source=q.source,
            series=q.series,
            template=template,
            freeze=q.freeze,
            history=history,
            templates=templates,
            s=s,
        )
        values = dict(r.values)
        if abs(a.b - values["B"]) > 1e-12 or abs(a.c - values["C"]) > 1e-12:
            raise TemplateError(f"{r.inst.key}: B or C differs from M15's")
        values.update({"T": a.t, "T0": a.t0, "X": a.x, "B+S": a.x if meteo else a.b})
        items.append(Item(r.inst.key, r.y, values, q.series, template, t_rule=a.t_rule))
    return items


def holdout(root: Path) -> dict[str, Any]:
    """M18's hold-out (the 2026-10-11 and 2026-10-25 sets) with T, T0 and X: seen, no verdict."""
    _loaded, history, templates = _pin_history(root)
    keys = fbtemplate.load_templates(root)
    questions = fbseason_eval.load_extract(root / fbseason_eval.HOLDOUT_DIR, "holdout")
    forecasts = fbseason_eval._baseline_forecasts(root / fbseason_eval.HOLDOUT_FORECASTS)
    items: list[Item] = []
    for q in questions:
        template = keys[(q.question_set, q.source, q.id)]
        a = fbtemplate.arms(
            source=q.source,
            series=q.series,
            template=template,
            freeze=q.freeze,
            history=history,
            templates=templates,
        )
        for d, y in q.resolutions:
            key = (q.question_set, q.source, q.id, d.isoformat())
            values = {"A": 0.5, "B": a.b, "C": a.c, "T": a.t, "T0": a.t0, "X": a.x}
            values.update(forecasts.get(key, {}))
            items.append(Item(key, y, values, q.series, template, t_rule=a.t_rule))
    return _seen("hold-out", items, ("Naive", "Imputed"))


def _seen(name: str, items: Sequence[Item], entrants: Sequence[str]) -> dict[str, Any]:
    templates = sorted({i.template for i in items})
    sources = sorted({i.source for i in items})
    groups: list[tuple[str, Sequence[Item]]] = [("pooled", items)]
    groups += [(s, [i for i in items if i.source == s]) for s in sources]
    per_source = Counter(t.split(":", 1)[0] for t in templates)
    groups += [
        (t, [i for i in items if i.template == t])
        for t in templates
        if per_source[t.split(":", 1)[0]] > 1
    ]
    wants: list[Want] = []
    for g, sub in groups:
        for first, second in (("T", "B"), ("T", "C"), ("T0", "T"), ("X", "B")):
            wants.append((g, first, second, sub))
    if name == "corpus":
        wants.append(("pooled", "X", "B+S", items))
    entrant_rows = []
    for e in entrants:
        for g, sub in groups[: 1 + len(sources)]:
            got = _with(sub, e)
            if not got:
                continue
            entrant_rows.append(
                {
                    "entrant": e,
                    "group": g,
                    "n": len(got),
                    "brier": _briers(got, [e, "X", "T", "B"]),
                }
            )
            wants.append((g, "X", e, got))
    return {
        "label": REPLICATION_LABEL,
        "instances": len(items),
        "series": len({i.series for i in items}),
        "t_rules": dict(sorted(Counter(i.t_rule for i in items).items())),
        "table": _table(groups, ARMS),
        "entrants": entrant_rows,
        "comparisons": diffs(wants),
    }


# -- the manifest's counts ---------------------------------------------------------------------


def manifest_summary(doc: Mapping[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = list(doc["instances"])
    by_template = []
    for t in sorted({r["template"] for r in rows}):
        sub = [r for r in rows if r["template"] == t]
        by_template.append(
            {
                "template": t,
                "n": len(sub),
                "groups": dict(sorted(Counter(r["group"] for r in sub).items())),
                "t_rule": dict(sorted(Counter(r["t_rule"] for r in sub).items())),
                "x_rule": dict(sorted(Counter(r["x_rule"] for r in sub).items())),
                "mean_x": _r(statistics.fmean(r["X"] for r in sub)),
                "mean_b": _r(statistics.fmean(r["B"] for r in sub)),
                "median_template_n": statistics.median_low(r["template_n"] for r in sub),
            }
        )
    return {
        "sha256": fbtemplate.MANIFEST_SHA256,
        "registration_commit": fbtemplate.REGISTRATION_COMMIT,
        "instances": len(rows),
        "groups": {
            g: {"label": fbtemplate.GROUPS[g], "n": sum(1 for r in rows if r["group"] == g)}
            for g in fbtemplate.GROUPS
        },
        "gate": sum(1 for r in rows if r["gate"]),
        "x_rule": dict(sorted(Counter(r["x_rule"] for r in rows).items())),
        "t_rule": dict(sorted(Counter(r["t_rule"] for r in rows).items())),
        "first_set_wikipedia": sum(
            1 for r in rows if r["group"] == "a" and r["question_set"] == "2026-01-04"
        ),
        "by_template": by_template,
    }


# -- the reading (items 8 to 12) ---------------------------------------------------------------


def later_outcomes(root: Path) -> tuple[dict[tuple[str, str, str, str], int], str | None]:
    """Outcomes in M21's later re-cuts, by instance, and the earliest fetch day among them."""
    directory = root / fbtemplate.LATER_DIR
    if not directory.exists():
        return {}, None
    out: dict[tuple[str, str, str, str], int] = {}
    fetched: list[str] = []
    for path in sorted(directory.glob("2026-*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc.get("role") != "later" or doc.get("forecast_due_date") != path.stem:
            raise TemplateError(f"{path} is not a later re-cut")
        fetched.append(str(doc["provenance"]["fetched"]))
        for q in doc["questions"]:
            for d, y in q["resolutions"].items():
                out[(path.stem, str(q["source"]), str(q["id"]), d)] = int(y)
    # The reading is as old as its oldest re-cut: a set whose resolution file did not
    # download keeps an earlier progress re-cut, which must not pass as the registered one.
    return out, (min(fetched) if fetched else None)


def entrant_name(e: fbdataset_eval._Entrant) -> str | None:
    """ForecastBench's baselines and M15's named entries by short name; any other entry
    as ``organization · model`` (item 8: every entry that published on the pinned instances)."""
    short = fbdataset_eval._short(e)
    if short is not None:
        return short
    if e.file.startswith("ForecastBench."):
        return None
    return f"{e.organization} · {e.model}"


def later_forecasts(root: Path) -> dict[tuple[str, str, str, str], dict[str, float]]:
    """Every entrant's forecast that is not imputed (baselines kept), by instance."""
    directory = root / fbtemplate.LATER_FORECASTS
    out: dict[tuple[str, str, str, str], dict[str, float]] = {}
    if not directory.exists():
        return out
    for path in sorted(directory.glob("2026-*.json")):
        fs = fbdataset_eval._Set.model_validate_json(path.read_text(encoding="utf-8"))
        names = [entrant_name(e) for e in fs.entrants]
        for raw in fs.instances:
            key = (fs.question_set, raw.source, raw.id, raw.resolution_date)
            got = out.setdefault(key, {})
            for j, name in enumerate(names):
                p = raw.forecasts[j]
                if name is None or p is None:
                    continue
                if j in raw.imputed and name not in fbdataset_eval.BASELINES.values():
                    continue
                got[name] = p
    return out


def late_forecast_keys(root: Path) -> frozenset[tuple[str, str, str, str]]:
    """Instances whose forecasts come from an archive last modified after the reading day.

    Item 10 (P76) widens the gate beyond P65's 248 only to "stat-v1" forecasts published
    by 2027-01-11. The archive gives no per-forecast date, so a forecast counts as published
    by then only if the archive it was cut from was last modified on or before that day
    (UTC); an archive without a readable ``Last-Modified`` is treated as late.
    """
    directory = root / fbtemplate.LATER_FORECASTS
    late: set[tuple[str, str, str, str]] = set()
    if not directory.exists():
        return frozenset()
    for path in sorted(directory.glob("2026-*.json")):
        fs = fbdataset_eval._Set.model_validate_json(path.read_text(encoding="utf-8"))
        if _published_by_reading_day(fs.provenance.get("last_modified")):
            continue
        late.update(
            (fs.question_set, raw.source, raw.id, raw.resolution_date) for raw in fs.instances
        )
    return frozenset(late)


def _published_by_reading_day(last_modified: object) -> bool:
    if not isinstance(last_modified, str) or not last_modified.strip():
        return False
    try:
        when = parsedate_to_datetime(last_modified)
    except (TypeError, ValueError):
        return False
    if when.tzinfo is None:
        return False
    return when.astimezone(UTC).date() <= fbtemplate.READING_DAY


def _readable(as_of: str | None) -> bool:
    return as_of is not None and date.fromisoformat(as_of) >= fbtemplate.READING_DAY


def kind(as_of: str | None) -> str:
    if not _readable(as_of):
        return "progress reading"
    assert as_of is not None
    return (
        "registered reading"
        if date.fromisoformat(as_of) == fbtemplate.READING_DAY
        else "late reading"
    )


def reading(
    doc: Mapping[str, Any],
    outcomes: Mapping[tuple[str, str, str, str], int],
    forecasts: Mapping[tuple[str, str, str, str], Mapping[str, float]],
    as_of: str | None,
    late: frozenset[tuple[str, str, str, str]] = frozenset(),
) -> dict[str, Any]:
    """The pinned instances scored as their outcomes appear, and P73 to P76.

    ``late`` (:func:`late_forecast_keys`): instances whose forecasts were cut from an
    archive last modified after 2027-01-11; outside P65's 248 they stay out of the gate.
    """
    rows: list[dict[str, Any]] = list(doc["instances"])
    p65 = {
        (r["question_set"], r["source"], r["id"], r["resolution_date"]) for r in rows if r["gate"]
    }
    items: list[Item] = []
    for r in rows:
        key = (r["question_set"], r["source"], r["id"], r["resolution_date"])
        y = outcomes.get(key)
        if y is None:
            continue
        values = {"A": 0.5, **{a: float(r[a]) for a in ("B", "C", "T", "T0", "X")}}
        values.update(forecasts.get(key, {}))
        items.append(
            Item(key, y, values, f"{r['source']}:{r['id']}", r["template"], r["group"], r["t_rule"])
        )
    progress = []
    for g in fbtemplate.GROUPS:
        planned = sum(1 for r in rows if r["group"] == g)
        got = sum(1 for i in items if i.group == g)
        progress.append(
            {
                "group": g,
                "planned": planned,
                "resolved": got,
                "fraction": _r(got / planned) if planned else 0.0,
            }
        )
    groups: list[tuple[str, Sequence[Item]]] = [
        (g, [i for i in items if i.group == g]) for g in fbtemplate.GROUPS
    ]
    groups += [
        (t, [i for i in items if i.template == t]) for t in sorted({i.template for i in items})
    ]
    a_t = [i for i in items if i.group == "a" and i.t_rule == "T"]
    rank = [i for i in a_t if i.template == "wikipedia:fide-rank"]
    acled = [i for i in items if i.group == "b" and i.template.startswith("acled:")]
    acled30 = [i for i in acled if i.template == "acled:30-day-average"]
    gate = [i for i in _with(items, "stat-v1") if i.key in p65 or i.key not in late]
    named: dict[str, list[Item]] = {}
    for i in items:
        for n in i.values:
            if n not in ARMS:
                named.setdefault(n, []).append(i)
    wants: list[Want] = [
        ("P73", "T", "B", a_t),
        ("P73", "T", "C", a_t),
        ("P75", "T", "B", acled),
        ("gate", "X", "stat-v1", gate),
    ]
    for g, sub in groups:
        wants += [(g, "T", "B", sub), (g, "X", "B", sub)]
    for n, sub in sorted(named.items()):
        wants.append((f"entrant {n}", "X", n, sub))
    comps = diffs(wants)
    entrants = [
        {
            "entrant": n,
            "n": len(sub),
            "groups": dict(sorted(Counter(i.group for i in sub).items())),
            "brier": _briers(sub, [n, "X", "T", "B"]),
        }
        for n, sub in sorted(named.items())
    ]
    return {
        "outcomes_as_of": as_of,
        "kind": kind(as_of),
        "reading_day": fbtemplate.READING_DAY.isoformat(),
        "caution": CAUTION,
        "resolved": len(items),
        "planned": len(rows),
        "fraction": _r(len(items) / len(rows)) if rows else 0.0,
        "progress": progress,
        "table": _table(groups, ARMS),
        "entrants": entrants,
        "comparisons": comps,
        "gate": {"n": len(gate), "floor": sum(1 for r in rows if r["gate"])},
        "hypotheses": hypotheses(
            comps,
            {"P73": a_t, "P74": rank, "P75": acled, "P75 30-day": acled30, "gate": gate},
            as_of,
        ),
    }


def hypotheses(
    comps: Sequence[dict[str, Any]], subsets: Mapping[str, Sequence[Item]], as_of: str | None
) -> list[dict[str, Any]]:
    """P73 to P76 and the gate (item 10): not yet readable before 2027-01-11 or with no outcome."""
    readable = _readable(as_of)

    def mark(ok: bool, n: int) -> str:
        if not readable or n == 0:
            return "not yet readable"
        return "held" if ok else "failed"

    def bt(name: str) -> float:
        return _briers_exact(subsets[name], ["T"])["T"]

    out: list[dict[str, Any]] = []

    def add(pid: str, n: int, rule: Callable[[], tuple[bool, str]], empty: str) -> None:
        ok, text = rule() if n else (False, empty)
        if pid == "P75" and not subsets["P75 30-day"]:
            n = 0  # both halves of P75 need instances before it can be read
        out.append({"id": pid, "verdict": mark(ok, n), "reading": text, "n": n})

    def p73() -> tuple[bool, str]:
        tb, tc = find(comps, "P73", "T", "B"), find(comps, "P73", "T", "C")
        ok = bt("P73") <= 0.10 and tb["mean"] <= -0.04 and interval(tb)[1] < 0 and tc["mean"] <= 0
        lo, hi = interval(tb)
        return ok, (
            f"Brier(T) {bt('P73'):.4f}; T − B {tb['mean']:+.4f} [{lo:+.4f}, {hi:+.4f}]; "
            f"T − C {tc['mean']:+.4f}, on {tb['n']}"
        )

    def p74() -> tuple[bool, str]:
        b = bt("P74")
        return b >= 0.25, f"Brier(T) {b:.4f} on {len(subsets['P74'])}"

    def p75() -> tuple[bool, str]:
        tb = find(comps, "P75", "T", "B")
        lo, hi = interval(tb)
        sub = subsets["P75 30-day"]
        b30 = bt("P75 30-day") if sub else None
        ok = tb["mean"] <= -0.02 and hi < 0 and b30 is not None and abs(b30 - 0.25) <= 0.03
        tail = f"; 30-day average Brier(T) {b30:.4f} on {len(sub)}" if b30 is not None else ""
        return ok, f"T − B {tb['mean']:+.4f} [{lo:+.4f}, {hi:+.4f}] on {tb['n']}{tail}"

    def p76() -> tuple[bool, str]:
        g = find(comps, "gate", "X", "stat-v1")
        lo, hi = interval(g)
        opens = hi < GATE_BOUND
        ok = not opens and 0.0 <= g["mean"] <= 0.02
        return ok, (
            f"X − stat-v1 {g['mean']:+.4f} [{lo:+.4f}, {hi:+.4f}] on {g['n']}; the gate "
            + ("opens" if opens else "does not open")
        )

    add("P73", len(subsets["P73"]), p73, "no instance of (a) with T resolved yet")
    add("P74", len(subsets["P74"]), p74, "no FIDE rank instance resolved yet")
    add("P75", len(subsets["P75"]), p75, "no ACLED instance of (b) resolved yet")
    add(
        "P76",
        len(subsets["gate"]),
        p76,
        "no pinned instance with an outcome and a stat-v1 forecast",
    )
    gate = subsets["gate"]
    if gate:
        g = find(comps, "gate", "X", "stat-v1")
        opens = interval(g)[1] < GATE_BOUND
        state = ("opens" if opens else "stays shut") if readable else "not yet readable"
    else:
        state = "not yet readable"
    out.append(
        {
            "id": "gate",
            "verdict": state,
            "reading": "decides only whether a blend of Augur with X may be registered (item 11)",
            "n": len(gate),
        }
    )
    return out


# -- the snapshot -----------------------------------------------------------------------------


def snapshot(root: Path) -> dict[str, Any]:
    """Every number M21's rows report; refuses a manifest the pin does not reproduce."""
    doc = fbtemplate.verify(root)
    obs = fbseason.ledger_observations(root / fbseason.LEDGER)
    outcomes, as_of = later_outcomes(root)
    return {
        "label": LABEL,
        "method": {
            "statistic": "Brier(first) − Brier(second), paired by instance; negative: first is "
            "better",
            "bootstrap": f"95%, {DEFAULT_RESAMPLES:,} resamples, seed {DEFAULT_SEED}, over "
            "series; the question-level interval beside it",
            "arms": {
                "T": "the template's (yes + 1) / (n + 2) once it has 20 known outcomes, else "
                "M15's C, else B",
                "T0": "T, with 0.5 where the template has no known outcome",
                "X": "M18's S on Meteo-France temperatures, T where it has 20, 0.5 for a "
                "template with no outcome in the pin's files, B otherwise",
                "B+S": "M18's composite: S on Meteo-France, B elsewhere",
            },
        },
        "manifest": manifest_summary(doc),
        "corpus": corpus(root, obs),
        "holdout": holdout(root),
        "reading": reading(doc, outcomes, later_forecasts(root), as_of, late_forecast_keys(root)),
    }


def dumps(snap: Mapping[str, Any]) -> str:
    return json.dumps(snap, indent=1, sort_keys=True, ensure_ascii=False) + "\n"

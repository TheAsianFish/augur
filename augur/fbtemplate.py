"""M21: one rate per question template, pinned before its outcomes exist.

PLAN.md's ``m21-registration`` block in code. ForecastBench's dataset
questions come in a handful of fixed templates (a Wikipedia vaccine list, a
FIDE ranking, an ACLED count against ten times its average...), and M15's
source base rate B pools templates whose yes shares run from 0.00 to 0.98.
This module gives each template its own walk-forward rate and pins the
resulting forecasts on 1,349 instances whose outcomes did not exist when the
pin was computed:

* :func:`load_templates` reads ``data/forecastbench/m21/templates.json``, the
  template key of every dataset question, written from the question sets alone
  by ``scripts/extract_dataset_questions.py --templates`` (item 1);
* :class:`TemplateHistory` counts each template's known outcomes under M15's
  rule (an outcome dated D is known at F only if D + 14 days is on or before
  F's day, item 2), beside M15's own :class:`augur.fbdataset.History`;
* :func:`arms` is arm T, T0 and the composite X on one (question, freeze)
  (items 3 to 5);
* :func:`pin` computes every prospective instance's forecasts from the files
  committed before 2026-11-29 and nothing else; :func:`verify` refuses a
  manifest whose SHA-256 is not :data:`MANIFEST_SHA256` or whose forecasts the
  pin does not reproduce byte for byte (item 7).

No model is called anywhere here. The scoring is :mod:`augur.fbtemplate_eval`.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from augur import fbdataset, fbseason, fbseason_eval
from augur.clock import ensure_utc, parse_iso
from augur.fbdataset import DatasetError, DQuestion, History, arm_b, arm_c

M21_DIR = Path("data/forecastbench/m21")
TEMPLATES = M21_DIR / "templates.json"
PROSPECTIVE = M21_DIR / "prospective.json"
MANIFEST = M21_DIR / "manifest.json"
LATER_DIR = M21_DIR / "later"
LATER_FORECASTS = M21_DIR / "later-forecasts"
HOLDOUT_DIR = fbseason.M18_DIR / "holdout"
GATE = fbseason.M18_DIR / "gate.json"
REGISTRATION_COMMIT = "7a6971c"
READING_DAY = date(2027, 1, 11)
"""The registered reading (item 8); earlier readings are progress readings."""
MIN_TEMPLATE = 20
"""T is the template's own rate from this many known outcomes (item 3)."""
NO_HISTORY_P = 0.5
MANIFEST_SHA256 = "8e8252fefc70e8462b65cb9d52598c6376a1b5b5c30e52fa8680873d482866bf"
"""The manifest's SHA-256, written here in the commit that adds the manifest (item 7)."""

GROUPS: dict[str, str] = {
    "a": "Wikipedia, r 2026-11-29 to 2027-01-11",
    "b": "ACLED and ECB, r 2026-11-30 to 2027-01-11",
    "c": "other dataset instances of the 2026-11-08 and 2026-11-22 sets",
    "d": "the rest of P65's 248 (2026-09-27 set)",
}


class TemplateError(DatasetError):
    """M21's committed files are not what the registration describes."""


class ManifestChanged(TemplateError):
    """The manifest differs from the pin: edited after it, or its inputs changed."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# -- the inputs ---------------------------------------------------------------------------


def load_templates(root: Path) -> dict[tuple[str, str, str], str]:
    """Every dataset question's template key, by (set, source, id) (item 1)."""
    path = root / TEMPLATES
    if not path.exists():
        raise TemplateError(
            f"no template keys at {path}; run scripts/extract_dataset_questions.py --templates"
        )
    doc = json.loads(path.read_text(encoding="utf-8"))
    out: dict[tuple[str, str, str], str] = {}
    for s, by in doc["templates"].items():
        for key, ids in by.items():
            source = str(key).split(":", 1)[0]
            for i in ids:
                out[(str(s), source, str(i))] = str(key)
    return out


def template_set_hashes(root: Path) -> dict[str, str]:
    doc = json.loads((root / TEMPLATES).read_text(encoding="utf-8"))
    return {str(s): str(v["sha256"]) for s, v in doc["question_sets"].items()}


@dataclass(frozen=True)
class Prospect:
    """One pinned instance as the question set lists it (item 6)."""

    group: str
    question_set: str
    source: str
    id: str
    freeze: datetime
    resolution_date: date
    template: str
    gate: bool

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.question_set, self.source, self.id, self.resolution_date.isoformat())

    @property
    def series(self) -> str:
        return f"{self.source}:{self.id}"

    @property
    def meteo(self) -> bool:
        return self.source == "dbnomics" and self.id.startswith(fbseason.PREFIX)


def load_prospective(root: Path) -> list[Prospect]:
    path = root / PROSPECTIVE
    if not path.exists():
        raise TemplateError(f"no prospective instance list at {path}")
    doc = json.loads(path.read_text(encoding="utf-8"))
    out = [
        Prospect(
            group=str(r["group"]),
            question_set=str(r["question_set"]),
            source=str(r["source"]),
            id=str(r["id"]),
            freeze=ensure_utc(parse_iso(str(r["freeze_datetime"]))),
            resolution_date=date.fromisoformat(str(r["resolution_date"])),
            template=str(r["template"]),
            gate=bool(r["gate"]),
        )
        for r in doc["instances"]
    ]
    if len({p.key for p in out}) != len(out):
        raise TemplateError(f"{path} lists an instance twice")
    if any(p.group not in GROUPS for p in out):
        raise TemplateError(f"{path} has an instance outside the groups {', '.join(GROUPS)}")
    return out


def pin_questions(root: Path) -> tuple[fbdataset.Loaded, list[DQuestion]]:
    """The extract (history and corpus) and every question whose outcomes the pin reads (item 2).

    M15's extract and M18's hold-out, both committed before 2026-11-29, and
    nothing else: no later re-cut is read here.
    """
    loaded = fbdataset.load(root)
    holdout = fbseason_eval.load_extract(root / HOLDOUT_DIR, "holdout")
    return loaded, [*loaded.questions, *holdout]


def input_files(root: Path) -> list[Path]:
    """Every file :func:`pin` reads, for the manifest's provenance."""
    files = sorted((root / fbdataset.DATASET_DIR).glob("2026-*.json"))
    files += sorted((root / HOLDOUT_DIR).glob("2026-*.json"))
    files += [root / TEMPLATES, root / PROSPECTIVE, root / GATE, root / fbseason.LEDGER]
    return files


# -- the template history -------------------------------------------------------------------


class TemplateHistory:
    """Each template's outcomes, read walk-forward under M15's rule (item 2)."""

    def __init__(
        self, questions: Iterable[DQuestion], templates: Mapping[tuple[str, str, str], str]
    ) -> None:
        rows: list[tuple[date, str, int]] = []
        for q in questions:
            key = templates.get((q.question_set, q.source, q.id))
            if key is None:
                raise TemplateError(f"{q.question_set} {q.series} has no template key")
            rows.extend((d, key, y) for d, y in q.resolutions)
        self._outcomes = sorted(rows)
        self.ever: frozenset[str] = frozenset(k for _, k, _ in rows)
        """Templates with at least one outcome in the pin's files (item 4)."""
        self._cache: dict[date, tuple[dict[str, tuple[int, int]], date | None]] = {}

    def at(self, freeze: datetime) -> tuple[Mapping[str, tuple[int, int]], date | None]:
        """``(yes, n)`` by template known at ``freeze``, and the latest outcome date counted."""
        day = ensure_utc(freeze).date()
        cached = self._cache.get(day)
        if cached is not None:
            return cached
        bound = History.known_on(day)
        counts: dict[str, tuple[int, int]] = {}
        latest: date | None = None
        for d, key, y in self._outcomes:
            if d > bound:
                break
            yes, n = counts.get(key, (0, 0))
            counts[key] = (yes + y, n + 1)
            latest = d
        self._cache[day] = (counts, latest)
        return counts, latest


# -- the arms ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Arms:
    """T, T0, X, B and C on one (question, freeze), and what each rested on."""

    t: float
    t0: float
    x: float
    b: float
    c: float
    template_yes: int
    template_n: int
    series_n: int
    source_n: int
    t_rule: str
    """``T`` (the template's rate), ``C`` (the series' rate), ``B`` (C with no series
    history), or ``0.5`` (a template with no outcome in the pin's files)."""
    x_rule: str
    """``S``, ``T``, ``B`` or ``0.5``."""
    latest_known: date | None


def arm_t(yes: int, n: int) -> float:
    """The template's Laplace-smoothed rate (item 3); only for ``n`` ≥ :data:`MIN_TEMPLATE`."""
    return (yes + 1) / (n + 2)


def arms(
    *,
    source: str,
    series: str,
    template: str,
    freeze: datetime,
    history: History,
    templates: TemplateHistory,
    s: float | None = None,
) -> Arms:
    """Items 3 to 5 on one question frozen at ``freeze``; ``s`` is M18's S on a temperature."""
    known = history.at(freeze)
    counts, latest_t = templates.at(freeze)
    bound = History.known_on(ensure_utc(freeze).date())
    for latest in (known.latest, latest_t):
        if latest is not None and latest > bound:
            raise TemplateError(f"{series}: an outcome not known at {freeze} was counted")
    b = arm_b(known, source)
    c = arm_c(known, series, b)
    series_n = known.by_series.get(series, (0, 0))[1]
    yes, n = counts.get(template, (0, 0))
    if template not in templates.ever:
        t = t0 = NO_HISTORY_P
        t_rule = "0.5"
    elif n >= MIN_TEMPLATE:
        t = t0 = arm_t(yes, n)
        t_rule = "T"
    else:
        t = c
        t0 = NO_HISTORY_P if n == 0 else c
        t_rule = "C" if series_n else "B"
    if s is not None:
        x, x_rule = s, "S"
    elif t_rule == "T":
        x, x_rule = t, "T"
    elif t_rule == "0.5":
        x, x_rule = NO_HISTORY_P, "0.5"
    else:
        x, x_rule = b, "B"
    latest = max((d for d in (known.latest, latest_t) if d is not None), default=None)
    return Arms(
        t=t,
        t0=t0,
        x=x,
        b=b,
        c=c,
        template_yes=yes,
        template_n=n,
        series_n=series_n,
        source_n=known.by_source.get(source, (0, 0))[1],
        t_rule=t_rule,
        x_rule=x_rule,
        latest_known=latest,
    )


def season_s(
    targets: Sequence[tuple[DQuestion, date]],
    loaded: fbdataset.Loaded,
    obs: Mapping[int, Mapping[date, float]],
) -> dict[tuple[str, str, date], float]:
    """M18's arm S on each Meteo-France (question, r), computed exactly as M18 computes it."""
    if not targets:
        return {}
    got = fbseason_eval.season_arms(
        targets,
        obs,
        History(loaded.questions),
        fbseason_eval.meteo_stations(loaded.questions),
    )
    return {k: v.s for k, v in got.items()}


# -- the pin -------------------------------------------------------------------------------


def _check_inputs(root: Path, loaded: fbdataset.Loaded) -> None:
    """The template keys must come from the very question sets the extract was cut from."""
    hashes = template_set_hashes(root)
    for s, prov in loaded.provenance.items():
        if hashes.get(s) != prov.get("questions_sha256"):
            raise TemplateError(f"{TEMPLATES} keys a different {s} question set than the extract")
    for path in sorted((root / HOLDOUT_DIR).glob("2026-*.json")):
        held = json.loads(path.read_text(encoding="utf-8"))["provenance"]["questions"]["sha256"]
        if hashes.get(path.stem) != held:
            raise TemplateError(f"{TEMPLATES} keys a different {path.stem} set than the hold-out")


def pin(root: Path) -> dict[str, Any]:
    """Every prospective instance's forecasts, from item 2's files alone (item 7)."""
    loaded, questions = pin_questions(root)
    _check_inputs(root, loaded)
    keys = load_templates(root)
    prospects = load_prospective(root)
    history = History(questions)
    templates = TemplateHistory(questions, keys)
    by_q = {(q.question_set, q.source, q.id): q for q in questions}
    meteo_targets: list[tuple[DQuestion, date]] = []
    for p in prospects:
        if keys.get((p.question_set, p.source, p.id)) != p.template:
            raise TemplateError(f"{p.key}: its template differs from {TEMPLATES}")
        q = by_q.get((p.question_set, p.source, p.id))
        if q is not None and q.freeze != p.freeze:
            raise TemplateError(f"{p.key}: its freeze instant differs from the extract's")
        if p.meteo:
            if q is None:
                raise TemplateError(f"{p.key}: a temperature instance the extract lacks")
            meteo_targets.append((q, p.resolution_date))
    obs = fbseason.ledger_observations(root / fbseason.LEDGER) if meteo_targets else {}
    s_values = season_s(meteo_targets, loaded, obs)
    rows: list[dict[str, Any]] = []
    for p in prospects:
        s = s_values.get((p.question_set, p.id, p.resolution_date)) if p.meteo else None
        a = arms(
            source=p.source,
            series=p.series,
            template=p.template,
            freeze=p.freeze,
            history=history,
            templates=templates,
            s=s,
        )
        rows.append(
            {
                "group": p.group,
                "question_set": p.question_set,
                "source": p.source,
                "id": p.id,
                "freeze_datetime": p.freeze.isoformat(),
                "resolution_date": p.resolution_date.isoformat(),
                "template": p.template,
                "gate": p.gate,
                "T": a.t,
                "T0": a.t0,
                "X": a.x,
                "B": a.b,
                "C": a.c,
                "template_yes": a.template_yes,
                "template_n": a.template_n,
                "series_n": a.series_n,
                "source_n": a.source_n,
                "t_rule": a.t_rule,
                "x_rule": a.x_rule,
                "latest_known": None if a.latest_known is None else a.latest_known.isoformat(),
            }
        )
    return {
        "registration": f"PLAN.md, m21-registration (committed in {REGISTRATION_COMMIT})",
        "rule": "T: (yes + 1) / (n + 2) over the template's known outcomes once n ≥ 20, else "
        "M15's C, else B; T0: T with 0.5 for a template with no known outcome; X: M18's S on "
        "Meteo-France, T where n ≥ 20, 0.5 for a template with no outcome in the pin's files, "
        "B otherwise; an outcome dated D is known at F only if D + 14 days ≤ F's day",
        "inputs": {
            str(f.relative_to(root)): sha256_bytes(f.read_bytes()) for f in input_files(root)
        },
        "instances": rows,
    }


def dumps(doc: Mapping[str, Any]) -> str:
    """Sorted keys; each instance on a line of its own (byte-stable)."""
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


def verify(root: Path, expected: str | None = None) -> dict[str, Any]:
    """The committed manifest, after both of item 7's checks; raises :class:`ManifestChanged`.

    ``expected`` is the hash the pin recorded (default :data:`MANIFEST_SHA256`).
    """
    path = root / MANIFEST
    if not path.exists():
        raise TemplateError(f"no manifest at {path}; it is committed with M21's pin")
    data = path.read_bytes()
    want = MANIFEST_SHA256 if expected is None else expected
    got = sha256_bytes(data)
    if got != want:
        raise ManifestChanged(
            f"{path} has SHA-256 {got}, but the pin recorded {want}: a manifest edited after "
            "the pin is refused (git checkout it, or read the pinned copy)"
        )
    if dumps(pin(root)).encode("utf-8") != data:
        raise ManifestChanged(
            f"{path} is not what the pin computes from its committed inputs: an input changed "
            "after the pin (compare the manifest's 'inputs' hashes with the files)"
        )
    doc: dict[str, Any] = json.loads(data)
    return doc


def write(root: Path) -> str:
    """Write the manifest once; refuses to replace one. Returns its SHA-256."""
    path = root / MANIFEST
    if path.exists():
        raise TemplateError(f"{path} exists: the pin is written once and never replaced")
    text = dumps(pin(root))
    path.write_text(text, encoding="utf-8")
    return sha256_bytes(text.encode("utf-8"))

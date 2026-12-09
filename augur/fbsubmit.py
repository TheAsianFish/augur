"""M26: three registered forecast sets for ForecastBench's tournament.

PLAN.md's ``m26-registration`` block in code. ForecastBench publishes a
question set at 00:00 UTC on each forecast due date and scores any forecast
set uploaded by 23:59:59 UTC that day. This module turns one question set
into the three registered files and checks each against the organiser's
format before anything is uploaded (the upload itself is the maintainer's,
RELEASE.md):

* :func:`load_question_set` reads a question set and refuses a resolution
  set, so no run can read an outcome of the set it forecasts (item 8);
* :func:`arm1` is the no-model arm: the set's own freeze value on market
  questions, M21's composite X on dataset questions (item 2);
* :func:`draw` makes the model draws arms 2 and 3 need, one per route and
  market question, inside the registered cutoff and the key's daily free
  allowance (items 3, 4 and 6), into a ledger of its own;
* :func:`forecast_set` composes arm 1, 2 or 3 from arm 1 and the draws that
  returned in time, falling back to arm 1's value (item 5);
* :func:`validate` checks a file against ForecastBench's data dictionary and
  the coverage of each half (item 7).

The ForecastBench format is the organiser's ("How to submit to
ForecastBench", github.com/forecastingresearch/forecastbench/wiki, read
2026-12-09).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import sqlite3
import statistics
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from augur import fbseason, fbtemplate
from augur.clock import Clock, ensure_utc, parse_iso
from augur.errors import AugurError
from augur.fbdataset import History
from augur.forecastbench import FBMarketQuestion
from augur.ledger import Ledger
from augur.replay import blend, mean_logodds

if TYPE_CHECKING:
    from augur.config import Settings
    from augur.llm.router import Router

MARKET_SOURCES: frozenset[str] = frozenset({"kalshi", "manifold", "metaculus", "polymarket"})
"""The organiser's market sources (item 1); every other source is a dataset source."""
ULTRA = "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free"
SUPER_VL = "openrouter:nvidia/nemotron-3.5-super-vl:free"
ROUTES: dict[int, tuple[str, ...]] = {1: (), 2: (ULTRA,), 3: (ULTRA, SUPER_VL)}
"""The draws each arm reads; arm 3 reuses arm 2's draw (item 4)."""
MODELS: dict[int, str] = {
    1: "augur arm 1: freeze value + template rates (no model)",
    2: "augur arm 2: nemotron-3-ultra, 1/3 blend with the freeze value",
    3: "ensemble (augur arm 3: nemotron-3-ultra + nemotron-3.5-super-vl, "
    "1/3 blend with the freeze value)",
}
"""The ``model`` field of each forecast set, as item 7 registers it."""
MODEL_ORGANIZATION: dict[int, str | None] = {1: None, 2: "NVIDIA", 3: None}
"""``None``: the submitting organization (no model, or an ensemble, per the wiki)."""
CUTOFF_HOUR = 20
"""No question starts after 20:00 UTC on the due date (item 6)."""
DRY_RUN_HOURS = 20
SHADOW_RESERVE = 300
"""Free requests kept for the shadow job when the run checks the allowance (item 6)."""
LEADERBOARD_SHARE = 0.95
"""The organiser's minimum share of each half for a place on the leaderboard."""
TOURNAMENT_PREFIX = "fbsubmit:"
DEFAULT_ORGANIZATION = "augur"
ORGANIZATION_ENV = "AUGUR_FB_ORGANIZATION"
TOP_KEYS = ("organization", "model", "model_organization", "question_set", "forecasts")
ROW_KEYS = ("id", "source", "forecast", "resolution_date", "reasoning")


class SubmitError(AugurError):
    """A question set, a ledger or a forecast set is not what M26 registered."""


# -- the question set ------------------------------------------------------------------------


@dataclass(frozen=True)
class FBItem:
    """One question of a set, as published (no outcome: a question set holds none)."""

    source: str
    id: str
    text: str
    freeze: datetime
    freeze_value: str
    resolution_dates: tuple[str, ...]
    raw: Mapping[str, Any]

    @property
    def market(self) -> bool:
        return self.source in MARKET_SOURCES

    @property
    def key(self) -> tuple[str, str]:
        return (self.source, self.id)


@dataclass(frozen=True)
class QuestionSet:
    name: str
    """``question_set`` as the file names it (``2026-12-06-llm.json``)."""
    due: date
    items: tuple[FBItem, ...]
    sha256: str

    @property
    def market(self) -> list[FBItem]:
        return [i for i in self.items if i.market]

    @property
    def dataset(self) -> list[FBItem]:
        return [i for i in self.items if not i.market]


def load_question_set(path: Path) -> QuestionSet:
    """A published question set; refuses a resolution set or anything carrying outcomes."""
    if "resolution" in path.name.lower():
        raise SubmitError(
            f"{path.name} looks like a resolution set; fbsubmit reads question sets only"
        )
    data = path.read_bytes()
    doc = json.loads(data)
    if not isinstance(doc, dict) or "questions" not in doc:
        raise SubmitError(f"{path} is not a ForecastBench question set (no 'questions')")
    if "resolutions" in doc:
        raise SubmitError(f"{path} carries resolutions; fbsubmit never reads an outcome")
    try:
        due = date.fromisoformat(str(doc["forecast_due_date"])[:10])
    except (KeyError, ValueError):
        raise SubmitError(f"{path} has no forecast_due_date") from None
    items: list[FBItem] = []
    seen: set[tuple[str, str]] = set()
    for raw in doc["questions"]:
        qid = raw.get("id")
        if not isinstance(qid, str):
            raise SubmitError(
                f"{path}: a question with id {qid!r}; combination questions (a list of ids) "
                "left the question sets on 2025-10-26, remove them first"
            )
        source = str(raw.get("source"))
        if any(k.startswith("resolved") for k in raw):
            raise SubmitError(f"{path}: {source}:{qid} carries an outcome")
        if (source, qid) in seen:
            raise SubmitError(f"{path}: {source}:{qid} is listed twice")
        seen.add((source, qid))
        dates = raw.get("resolution_dates")
        listed = tuple(str(d) for d in dates) if isinstance(dates, list) else ()
        if source not in MARKET_SOURCES and not listed:
            raise SubmitError(f"{path}: dataset question {source}:{qid} lists no resolution date")
        items.append(
            FBItem(
                source=source,
                id=qid,
                text=str(raw.get("question", "")),
                freeze=ensure_utc(parse_iso(str(raw["freeze_datetime"]))),
                freeze_value=str(raw.get("freeze_datetime_value", "")),
                resolution_dates=listed,
                raw=raw,
            )
        )
    if not isinstance(doc.get("question_set"), str) or not doc["question_set"].strip():
        raise SubmitError(f"{path} has no question_set name")
    return QuestionSet(
        name=str(doc["question_set"]),
        due=due,
        items=tuple(items),
        sha256=hashlib.sha256(data).hexdigest(),
    )


def template_key(source: str, qid: str, text: str) -> str:
    """M21's template key from the first line of the question text.

    The same rule as ``scripts/extract_dataset_questions.py`` (a standard-library
    script the package cannot import); a test holds the two equal.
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


# -- arm 1 -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Value:
    p: float
    why: str
    fallback: bool = False


def freeze_value(item: FBItem) -> Value:
    """A market question's arm-1 value: the freeze value unchanged, else 0.5 (item 2)."""
    try:
        p = float(item.freeze_value)
    except ValueError:
        p = math.nan
    if not (math.isfinite(p) and 0.0 <= p <= 1.0):
        return Value(0.5, f"freeze value {item.freeze_value!r} unreadable: 0.5", fallback=True)
    return Value(p, f"freeze value {item.freeze_value}")


def dataset_values(qs: QuestionSet, root: Path) -> dict[tuple[str, str], Value]:
    """M21's X on each dataset question, from the pin's inputs alone (item 2)."""
    if not qs.dataset:
        return {}
    _loaded, questions = fbtemplate.pin_questions(root)
    history = History(questions)
    templates = fbtemplate.TemplateHistory(questions, fbtemplate.load_templates(root))
    out: dict[tuple[str, str], Value] = {}
    for item in qs.dataset:
        template = template_key(item.source, item.id, item.text)
        a = fbtemplate.arms(
            source=item.source,
            series=f"{item.source}:{item.id}",
            template=template,
            freeze=item.freeze,
            history=history,
            templates=templates,
        )
        if item.source == "dbnomics" and item.id.startswith(fbseason.PREFIX):
            p, rule = a.b, "B (Meteo-France: no S for a new set)"
        else:
            p, rule = a.x, a.x_rule
        known = a.latest_known.isoformat() if a.latest_known else "none"
        out[item.key] = Value(
            p,
            f"X rule {rule}: template {template} {a.template_yes}/{a.template_n}, "
            f"series n {a.series_n}, source n {a.source_n}; outcomes known to {known}",
        )
    return out


def arm1(qs: QuestionSet, root: Path) -> dict[tuple[str, str], Value]:
    """Arm 1's value on every question of the set."""
    out = dataset_values(qs, root)
    for item in qs.market:
        out[item.key] = freeze_value(item)
    return out


# -- the forecast set --------------------------------------------------------------------------


def slug(organization: str) -> str:
    """The file-name form of an organization (``Anonymous 12`` → ``anonymous-12``)."""
    out = re.sub(r"[^a-z0-9]+", "-", organization.strip().lower()).strip("-")
    if not out:
        raise SubmitError(f"organization {organization!r} has no letters or digits")
    return out


def filename(due: date, organization: str, arm: int) -> str:
    """``<due>.<organization>.<N>.json``, N the arm (item 7)."""
    return f"{due.isoformat()}.{slug(organization)}.{arm}.json"


def short(route: str) -> str:
    return route.split("/")[-1].removesuffix(":free")


@dataclass
class Counts:
    market: int = 0
    dataset: int = 0
    rows: int = 0
    freeze_fallbacks: int = 0
    draw_fallbacks: int = 0
    one_draw: int = 0
    two_draws: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


def forecast_set(
    arm: int,
    qs: QuestionSet,
    base: Mapping[tuple[str, str], Value],
    draws: Mapping[str, Mapping[tuple[str, str], float]],
    organization: str,
) -> tuple[dict[str, Any], Counts]:
    """Arm ``arm``'s forecast set (items 2 to 5), in the question set's order."""
    if arm not in ROUTES:
        raise SubmitError(f"arm {arm}: the registered arms are 1, 2 and 3")
    counts = Counts()
    rows: list[dict[str, Any]] = []
    for item in qs.items:
        v = base[item.key]
        if not item.market:
            counts.dataset += 1
            for d in item.resolution_dates:
                rows.append(_row(item, v.p, d, v.why))
            continue
        counts.market += 1
        counts.freeze_fallbacks += v.fallback
        got = [draws.get(r, {}).get(item.key) for r in ROUTES[arm]]
        ms = [m for m in got if m is not None]
        if arm == 1:
            p, why = v.p, v.why
        elif not ms:
            counts.draw_fallbacks += 1
            p, why = v.p, f"no draw returned in time: arm 1's value ({v.why})"
        else:
            m = ms[0] if len(ms) == 1 else mean_logodds(ms)
            counts.one_draw += len(ms) == 1
            counts.two_draws += len(ms) == 2
            p = blend(m, v.p)
            named = ", ".join(
                f"{short(r)} {x:.3f}"
                for r, x in zip(ROUTES[arm], got, strict=True)
                if x is not None
            )
            why = f"1/3 model ({named}) + 2/3 {v.why}, in log-odds"
        rows.append(_row(item, p, None, why))
    counts.rows = len(rows)
    doc = {
        "organization": organization,
        "model": MODELS[arm],
        "model_organization": MODEL_ORGANIZATION[arm] or organization,
        "question_set": qs.name,
        "forecasts": rows,
    }
    return doc, counts


def _row(item: FBItem, p: float, resolution_date: str | None, why: str) -> dict[str, Any]:
    return {
        "id": item.id,
        "source": item.source,
        "forecast": p,
        "resolution_date": resolution_date,
        "reasoning": why,
    }


def dumps(doc: Mapping[str, Any]) -> str:
    """The file as uploaded: the wiki's key order, one forecast a line (byte-stable)."""
    head = [f" {json.dumps(k)}: {json.dumps(doc[k], ensure_ascii=False)}," for k in TOP_KEYS[:4]]
    rows = doc["forecasts"]
    body = [
        "  " + json.dumps(r, ensure_ascii=False) + ("," if n < len(rows) - 1 else "")
        for n, r in enumerate(rows)
    ]
    return "\n".join(["{", *head, ' "forecasts": [', *body, " ]", "}"]) + "\n"


# -- the validator ---------------------------------------------------------------------------


@dataclass
class Validation:
    errors: list[str] = field(default_factory=list)
    market_total: int = 0
    market_covered: int = 0
    dataset_total: int = 0
    dataset_covered: int = 0
    """Dataset questions with a forecast at every listed resolution date."""
    rows: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def market_share(self) -> float:
        return self.market_covered / self.market_total if self.market_total else 1.0

    @property
    def dataset_share(self) -> float:
        return self.dataset_covered / self.dataset_total if self.dataset_total else 1.0

    def line(self) -> str:
        verdict = "valid" if self.ok else f"INVALID ({len(self.errors)} error(s))"
        return (
            f"{verdict}: {self.rows} forecasts; market {self.market_covered}/"
            f"{self.market_total} ({self.market_share:.1%}), dataset {self.dataset_covered}/"
            f"{self.dataset_total} ({self.dataset_share:.1%}) at every listed date"
        )


def _is_probability(x: object) -> bool:
    return (
        isinstance(x, int | float)
        and not isinstance(x, bool)
        and math.isfinite(x)
        and 0.0 <= x <= 1.0
    )


def validate(
    doc: object, qs: QuestionSet, name: str | None = None, *, complete: bool = True
) -> Validation:
    """``doc`` against the wiki's data dictionary and ``qs``; ``name`` is the file's name.

    With ``complete`` (what M26 uploads) every market id and every dataset id
    at every listed date must have a forecast; without it, only the
    organiser's 95% of each half.
    """
    v = Validation(market_total=len(qs.market), dataset_total=len(qs.dataset))
    err = v.errors.append
    if not isinstance(doc, dict):
        err("the file is not a JSON object")
        return v
    if set(doc) != set(TOP_KEYS):
        err(f"top-level keys {sorted(doc)}; the wiki's are {list(TOP_KEYS)}")
    for k in TOP_KEYS[:3]:
        if not isinstance(doc.get(k), str) or not str(doc.get(k)).strip():
            err(f"{k!r} must be a non-empty string")
    if doc.get("question_set") != qs.name:
        err(f"question_set {doc.get('question_set')!r} is not {qs.name!r}")
    if name is not None:
        m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.([a-z0-9-]+)\.([1-3])\.json", name)
        if m is None:
            err(f"file name {name!r} is not <due date>.<organization>.<1-3>.json")
        else:
            if m.group(1) != qs.due.isoformat():
                err(f"file name {name!r} is not due {qs.due.isoformat()}")
            org = doc.get("organization")
            if isinstance(org, str) and org.strip() and m.group(2) != slug(org):
                err(f"file name {name!r} does not name organization {org!r}")
    rows = doc.get("forecasts")
    if not isinstance(rows, list):
        err("'forecasts' must be a list")
        return v
    by_key = {i.key: i for i in qs.items}
    got: dict[tuple[str, str], set[str | None]] = {}
    for n, row in enumerate(rows):
        where = f"forecast {n}"
        if not isinstance(row, dict):
            err(f"{where} is not an object")
            continue
        extra = set(row) - set(ROW_KEYS)
        missing = {"id", "source", "forecast", "resolution_date"} - set(row)
        if extra or missing:
            err(f"{where}: unknown keys {sorted(extra)}, missing keys {sorted(missing)}")
            continue
        key = (row["source"], row["id"])
        if not isinstance(row["id"], str) or not isinstance(row["source"], str):
            err(f"{where}: id and source must be strings")
            continue
        where = f"{row['source']}:{row['id']}"
        item = by_key.get(key)
        if item is None:
            err(f"{where} is not a question of {qs.name}")
            continue
        if not _is_probability(row["forecast"]):
            err(f"{where}: forecast {row['forecast']!r} is not a number in [0, 1]")
        if not (row.get("reasoning") is None or isinstance(row.get("reasoning"), str)):
            err(f"{where}: reasoning must be a string or null")
        d = row["resolution_date"]
        if item.market:
            if d is not None:
                err(f"{where}: a market question's resolution_date must be null, not {d!r}")
                continue
        elif d not in item.resolution_dates:
            err(f"{where}: resolution_date {d!r} is not one the question lists")
            continue
        dates = got.setdefault(key, set())
        if d in dates:
            err(f"{where}: two forecasts for resolution date {d!r}")
        dates.add(d)
        v.rows += 1
    for item in qs.items:
        have = got.get(item.key, set())
        if item.market:
            if have:
                v.market_covered += 1
            elif complete:
                err(f"{item.source}:{item.id}: no forecast for this market question")
            continue
        lacking = [d for d in item.resolution_dates if d not in have]
        if not lacking:
            v.dataset_covered += 1
        elif complete:
            err(f"{item.source}:{item.id}: no forecast at resolution date(s) {', '.join(lacking)}")
    for half, share in (("market", v.market_share), ("dataset", v.dataset_share)):
        if share < LEADERBOARD_SHARE:
            err(f"the {half} half is {share:.1%} covered, under the organiser's 95%")
    return v


# -- the draws (arms 2 and 3) ------------------------------------------------------------------


DUE_DAY_SUFFIX = ":due-day"


def tournament(qs: QuestionSet, route: str, dry_run: bool = False) -> str:
    """A route's draws on a set; a dry run's are kept apart from the real run's."""
    base = f"{TOURNAMENT_PREFIX}{qs.name}:{route}"
    return base if dry_run else base + DUE_DAY_SUFFIX


def check_own_ledger(path: Path) -> None:
    """Refuse a ledger holding any other experiment's rows, shadow ledgers included (item 8)."""
    if not path.exists():
        return
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        has_runs = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'runs'"
        ).fetchone()
        if not has_runs:
            return
        others = sorted(
            t
            for (t,) in conn.execute("SELECT DISTINCT tournament FROM runs")
            if not str(t).startswith(TOURNAMENT_PREFIX)
        )
    if others:
        raise SubmitError(
            f"{path} holds runs of {', '.join(others[:3])}: fbsubmit writes only to a ledger "
            "of its own (a shadow or backtest ledger is never written to); pass a new --ledger"
        )


def market_question(item: FBItem) -> FBMarketQuestion | None:
    """The question as the forecaster sees it, or ``None`` without a market close date."""
    raw = item.raw

    def text(k: str) -> str:
        t = "" if raw.get(k) is None else str(raw.get(k)).strip()
        return "" if t in ("N/A", "nan") else t

    def instant(k: str) -> datetime | None:
        t = text(k)
        if not t:
            return None
        try:
            return ensure_utc(parse_iso(t))
        except ValueError:
            # Polymarket's open dates are published as bare days ("2026-11-23").
            return datetime.combine(date.fromisoformat(t[:10]), time(0), tzinfo=UTC)

    close = instant("market_info_close_datetime")
    if close is None:
        return None
    fv = freeze_value(item)
    return FBMarketQuestion(
        fb_id=item.id,
        source=item.source,
        question=text("question"),
        resolution_criteria=text("resolution_criteria"),
        background=text("background"),
        source_intro=text("source_intro"),
        url=text("url") or "https://www.forecastbench.org",
        freeze_datetime=item.freeze,
        freeze_value=None if fv.fallback else fv.p,
        market_open=instant("market_info_open_datetime"),
        market_close=close,
    )


def attempted(ledger: Ledger, name: str) -> set[int]:
    """Questions a run of ``name`` already drew: never drawn a second time (item 6).

    A draw is a forecaster call the ledger recorded, failed or not. A question
    the run recorded but never sent to the model (the route was switched off
    after an earlier timeout, or the run stopped) was not drawn, so a re-run
    may still draw it.
    """
    rows = ledger.connection.execute(
        "SELECT DISTINCT c.question_id FROM llm_calls c JOIN runs r ON r.run_id = c.run_id "
        "WHERE r.tournament = ? AND c.role = 'forecaster'",
        (name,),
    )
    return {int(q) for (q,) in rows}


def cutoff_for(qs: QuestionSet, started: datetime, dry_run: bool) -> datetime:
    """Item 6: 20:00 UTC on the due date, or 20 hours after a dry run starts."""
    if dry_run:
        return started + timedelta(hours=DRY_RUN_HOURS)
    return datetime.combine(qs.due, time(CUTOFF_HOUR), tzinfo=UTC)


@dataclass
class DrawPlan:
    questions: list[FBMarketQuestion]
    unaskable: list[str]
    todo: dict[str, list[FBMarketQuestion]]

    @property
    def calls(self) -> int:
        return sum(len(v) for v in self.todo.values())


def plan(
    qs: QuestionSet,
    routes: Sequence[str],
    ledger: Ledger,
    sample: int | None,
    dry_run: bool = False,
) -> DrawPlan:
    from augur.backtest import sample as take

    asked: list[FBMarketQuestion] = []
    unaskable: list[str] = []
    for item in qs.market:
        q = market_question(item)
        if q is None:
            unaskable.append(f"{item.source}:{item.id}")
        else:
            asked.append(q)
    chosen = take(asked, sample) if sample is not None else asked
    todo = {}
    for r in routes:
        done = attempted(ledger, tournament(qs, r, dry_run))
        todo[r] = [q for q in chosen if q.question_id not in done]
    return DrawPlan(chosen, unaskable, todo)


async def draw(
    *,
    qs: QuestionSet,
    routes: Sequence[str],
    settings: Settings,
    ledger_path: Path,
    cutoff: datetime,
    clock: Clock,
    code_version: str,
    sample: int | None = None,
    remaining: Callable[[], Awaitable[int | None]] | None = None,
    out: Callable[[str], None] = print,
    router_for: Callable[[str], Router] | None = None,
    dry_run: bool = False,
) -> DrawPlan:
    """One draw per route on each market question not yet taken up, inside the cutoff.

    ``remaining`` returns (awaitable) the key's free requests left today, or
    ``None`` if unreadable; the run does not start unless they cover its
    planned calls plus :data:`SHADOW_RESERVE` (item 6). A replay provider
    (tests) skips the check; ``router_for`` (tests) builds each route's router.
    """
    from augur.backtest import PinnedClock, run_forecastbench
    from augur.llm.catalog import fetch_catalog, load_snapshot
    from augur.llm.factory import build_router, default_http_client

    check_own_ledger(ledger_path)
    with Ledger.open(ledger_path, clock) as ledger:
        p = plan(qs, routes, ledger, sample, dry_run)
        if p.unaskable:
            out(f"{len(p.unaskable)} market question(s) have no close date: arm 1's value")
        if p.calls == 0:
            out("every planned draw is already in the ledger; no call")
            return p
        if clock.now() >= cutoff:
            # Item 5: what returned in time stands, every other question takes arm 1's value.
            out(f"past the cutoff ({cutoff.isoformat()}): no draw starts after it (item 6)")
            return p
        if not settings.is_replay:
            left = await remaining() if remaining is not None else None
            if left is None:
                raise SubmitError(
                    "could not read the OpenRouter key's free requests left today; "
                    "the run does not start without it (item 6)"
                )
            if left < p.calls + SHADOW_RESERVE:
                raise SubmitError(
                    f"{left} free requests left today; the run needs {p.calls} plus "
                    f"{SHADOW_RESERVE} kept for the shadow job (item 6): run it tomorrow"
                )
        out(f"{p.calls} draw(s) planned over {len(routes)} route(s); cutoff {cutoff.isoformat()}")

        def stop() -> str | None:
            if clock.now() >= cutoff:
                return f"not started: past the cutoff {cutoff.isoformat()} (item 6)"
            return None

        async with default_http_client() as http:
            catalog = (
                None
                if router_for is not None
                else load_snapshot()
                if settings.is_replay
                else await fetch_catalog(http, clock.now())
            )

            async def one(route: str) -> None:
                todo = p.todo[route]
                if not todo:
                    return
                own = settings.model_copy(
                    update={
                        "forecast_models": route,
                        "research_models": route,
                        "member_models": None,
                        "forecasters": 1,
                    }
                )
                if router_for is not None:
                    router = router_for(route)
                elif catalog is not None:
                    router = build_router(own, http, catalog, clock)
                else:
                    raise SubmitError("internal: no catalog to build a router from")
                try:
                    left = (cutoff - clock.now()).total_seconds()
                    await asyncio.wait_for(
                        run_forecastbench(
                            questions=todo,
                            tournament=tournament(qs, route, dry_run),
                            settings=own,
                            router=router,
                            ledger=ledger,
                            clock=PinnedClock(todo[0].freeze_datetime),
                            code_version=code_version,
                            out=lambda line: out(f"{short(route)} {line}"),
                            extra_settings={
                                "m26": "PLAN.md, m26-registration",
                                "route": route,
                                "cutoff": cutoff.isoformat(),
                                "question_set_sha256": qs.sha256,
                                "sample": sample,
                            },
                            stop=stop,
                        ),
                        timeout=max(left, 0.0),
                    )
                except TimeoutError:
                    out(f"{short(route)}: cut off at {cutoff.isoformat()} (item 6)")
                finally:
                    await router.aclose()

            got = await asyncio.gather(*(one(r) for r in routes), return_exceptions=True)
            for g in got:
                if isinstance(g, BaseException):
                    raise g
    return p


def read_draws(
    ledger_path: Path, qs: QuestionSet, routes: Sequence[str], dry_run: bool = False
) -> dict[str, dict[tuple[str, str], float]]:
    """Each route's draws that returned in time, by (source, id).

    A draw counts only if recorded by its own run's cutoff and, for the real
    run, also by 20:00 UTC on the due date (item 6), whatever a run recorded.
    """
    out: dict[str, dict[tuple[str, str], float]] = {r: {} for r in routes}
    if not ledger_path.exists():
        return out
    due_cut = cutoff_for(qs, datetime.min.replace(tzinfo=UTC), False)
    with closing(sqlite3.connect(f"file:{ledger_path}?mode=ro", uri=True)) as conn:
        for r in routes:
            rows = conn.execute(
                "SELECT q.payload_json, f.probability, f.recorded_at, r.settings_json "
                "FROM forecasts f JOIN runs r ON r.run_id = f.run_id "
                "JOIN questions q ON q.run_id = f.run_id AND q.question_id = f.question_id "
                "WHERE r.tournament = ? AND f.kind = 'aggregate' ORDER BY f.recorded_at",
                (tournament(qs, r, dry_run),),
            )
            for payload, prob, recorded, settings_json in rows:
                cut = json.loads(settings_json).get("cutoff")
                if cut is None:
                    continue
                bound = parse_iso(str(cut)) if dry_run else min(parse_iso(str(cut)), due_cut)
                if parse_iso(str(recorded)) > bound:
                    continue
                pl = json.loads(payload)
                out[r].setdefault((str(pl["source"]), str(pl["fb_id"])), float(prob))
    return out


# -- the dry run's report (P99) ----------------------------------------------------------------


def dry_run_report(ledger_path: Path, qs: QuestionSet, routes: Sequence[str]) -> dict[str, Any]:
    """Minutes, calls, the share of draws returned in time and the projection, from the ledger.

    The denominator is the sample (a question cut off mid-draw counts as not
    returned); each draw is judged against its own run's cutoff; wall time is
    the sum of each run's span, so a pause between resumed runs is not counted.
    """
    if not ledger_path.exists():
        raise SubmitError(f"no dry-run ledger at {ledger_path}")
    askable = sum(market_question(i) is not None for i in qs.market)
    per: dict[str, Any] = {}
    spans: dict[str, float] = {}
    planned_total = returned_total = calls_total = 0
    sample: int | None = None
    with closing(sqlite3.connect(f"file:{ledger_path}?mode=ro", uri=True)) as conn:
        for r in routes:
            name = tournament(qs, r, dry_run=True)
            runs = conn.execute(
                "SELECT run_id, started_at, settings_json FROM runs WHERE tournament = ?",
                (name,),
            ).fetchall()
            if not runs:
                raise SubmitError(f"{ledger_path} has no run of {name}")
            cuts = {str(x[0]): parse_iso(str(json.loads(x[2])["cutoff"])) for x in runs}
            sample = json.loads(runs[0][2]).get("sample")
            planned = min(sample, askable) if sample is not None else askable
            agg = conn.execute(
                "SELECT f.run_id, f.recorded_at FROM forecasts f JOIN runs r "
                "ON r.run_id = f.run_id WHERE f.kind = 'aggregate' AND r.tournament = ?",
                (name,),
            ).fetchall()
            # A resumed run with another --sample must not lift the share above 1.
            in_time = min(planned, sum(parse_iso(str(a)) <= cuts[str(run)] for run, a in agg))
            calls = conn.execute(
                "SELECT c.latency_ms, c.error FROM llm_calls c JOIN runs r "
                "ON r.run_id = c.run_id WHERE r.tournament = ?",
                (name,),
            ).fetchall()
            done = conn.execute(
                "SELECT o.run_id, o.recorded_at, o.status FROM question_outcomes o JOIN runs r "
                "ON r.run_id = o.run_id WHERE r.tournament = ?",
                (name,),
            ).fetchall()
            status: dict[str, int] = {}
            for _run, _a, st in done:
                status[str(st)] = status.get(str(st), 0) + 1
            for run_id, started, _s in runs:
                ends = [parse_iso(str(a)) for run, a, _st in done if run == run_id]
                if ends:
                    span = (max(ends) - parse_iso(str(started))).total_seconds()
                    spans[str(run_id)] = max(span, 0.0)
            lat = [ms / 1000 for ms, _e in calls]
            per[r] = {
                "questions": planned,
                "returned_in_time": in_time,
                "outcomes": dict(sorted(status.items())),
                "calls": len(calls),
                "call_errors": sum(e is not None for _ms, e in calls),
                "latency_s": {
                    "median": round(statistics.median(lat), 1) if lat else None,
                    "max": round(max(lat), 1) if lat else None,
                },
            }
            planned_total += planned
            returned_total += in_time
            calls_total += len(calls)
    # The routes run side by side, so the wall time is the longest route's runs.
    by_route: dict[str, float] = {}
    with closing(sqlite3.connect(f"file:{ledger_path}?mode=ro", uri=True)) as conn:
        for run_id, t in conn.execute("SELECT run_id, tournament FROM runs"):
            if str(run_id) in spans:
                by_route[str(t)] = by_route.get(str(t), 0.0) + spans[str(run_id)]
    wall = max(by_route.values(), default=0.0) / 60
    n = max((v["questions"] for v in per.values()), default=0)
    share = returned_total / planned_total if planned_total else 0.0
    return {
        "question_set": qs.name,
        "question_set_sha256": qs.sha256,
        "sample": sample,
        "routes": per,
        "draws_planned": planned_total,
        "draws_returned_in_time": returned_total,
        "share_returned_in_time": round(share, 4),
        "calls": calls_total,
        "wall_minutes": round(wall, 1),
        "market_questions": askable,
        "projected_minutes_whole_set": round(wall * askable / n, 1) if n else None,
        "projection": "wall minutes × market questions with a close date / sampled questions: "
        "the routes run side by side, each one question at a time, as the real run does",
        "p99": {
            "rule": "at least 90% of the draws return inside the cutoff",
            "verdict": "held" if share >= 0.9 else "failed",
            "share": round(share, 4),
        },
    }


def dumps_report(doc: Mapping[str, Any]) -> str:
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"

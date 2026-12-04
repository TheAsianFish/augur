"""M24's offline reading: recorded values rebuilt into CDFs, scored, and counted by class."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from augur.anchor import Fetched, Match, load_registry
from augur.anchoreval import admitted_values, build, reach, record, slim_post
from augur.anchorfetch import Outcome
from augur.clock import FixedClock, to_iso
from augur.leakage import scan_ledger
from augur.ledger import Ledger
from augur.questions import Question, question_from_post
from augur.research.source import DateEvidence, Source

OPEN = datetime(2026, 11, 2, 0, 30, tzinfo=UTC)


def _post(pid: int, title: str, lo: float, hi: float) -> dict[str, Any]:
    return {
        "id": pid,
        "title": title,
        "question": {
            "id": pid + 1000,
            "type": "numeric",
            "title": title,
            "status": "resolved",
            "open_time": to_iso(OPEN),
            "scheduled_close_time": to_iso(OPEN + timedelta(hours=3)),
            "scaling": {
                "range_min": lo,
                "range_max": hi,
                "zero_point": None,
                "open_lower_bound": True,
                "open_upper_bound": True,
                "inbound_outcome_count": 200,
            },
        },
    }


def _questions() -> list[Question]:
    posts = [
        _post(
            1,
            "How many commercial ship crossings of the Strait of Hormuz on 12 November 2026?",
            0,
            40,
        ),
        _post(2, "What will Amazon report as its Q3 2026 net sales?", 100, 200),
    ]
    return [question_from_post(slim_post(p)) for p in posts]


class FakeFetcher:
    """A counter series in the past, dated by a capture the day before the open."""

    async def fetch(self, match: Match, as_of: datetime) -> Fetched:
        days = [date(2026, 3, 1) + timedelta(days=i) for i in range(240)]
        values = tuple((d, 10.0 + 3.0 * math.sin(i)) for i, d in enumerate(days))
        dated = as_of - timedelta(days=1)
        source = Source.build(
            searcher="anchor",
            query=match.key,
            url="https://web.archive.org/web/x/https://hormuz.now/api/daily.csv",
            title="captures",
            excerpt="\n".join(f"{d.isoformat()} {v:.10g}" for d, v in values),
            published_at=dated,
            retrieved_at=as_of,
            as_of=as_of,
            date_evidence=DateEvidence.ARCHIVE_CAPTURE,
            evidence_detail=f"captures=x dated={to_iso(dated)}",
        )
        return Fetched(values, source)

    async def outcome(self, match: Match, opened: datetime) -> Outcome:
        return Outcome(11.0, "capture after the target", OPEN + timedelta(days=20))


async def test_recorded_values_are_rebuilt_scored_and_counted(tmp_path: Path) -> None:
    registry = load_registry()
    path = tmp_path / "anchor.sqlite"
    questions = _questions()
    with Ledger.open(path, FixedClock(OPEN + timedelta(days=30))) as ledger:
        report, outcomes = await record(
            questions=questions,
            registry=registry,
            fetcher=FakeFetcher(),
            ledger=ledger,
            code_version="test",
            out=lambda _: None,
        )
    assert (report.recorded, report.unreached) == (1, 1)
    assert scan_ledger(path) == []
    assert set(admitted_values(path)) == {1}
    snap = build(registry=registry, questions=questions, ledger_path=path, outcomes=outcomes)
    assert (snap["reached"], snap["forecast"], snap["scored"]) == (1, 1, 1)
    row = next(r for r in snap["rows"] if r["post_id"] == 1)
    assert row["rule"] == "counter"
    assert row["in_band"] is True
    assert row["baseline"] > 0
    verdicts = {p["id"]: p["verdict"] for p in snap["predictions"]}
    assert verdicts["P86"] == verdicts["P87"] == "not yet readable"  # one scored, under 10
    assert snap["by_class"][-1]["class"] == "unlabelled"


async def test_a_resumed_recording_asks_only_what_it_lacks(tmp_path: Path) -> None:
    registry = load_registry()
    path = tmp_path / "anchor.sqlite"
    questions = _questions()

    class Counting(FakeFetcher):
        calls = 0

        async def fetch(self, match: Match, as_of: datetime) -> Fetched:
            Counting.calls += 1
            return await super().fetch(match, as_of)

    with Ledger.open(path, FixedClock(OPEN + timedelta(days=30))) as ledger:
        _, outcomes = await record(
            questions=questions,
            registry=registry,
            fetcher=Counting(),
            ledger=ledger,
            code_version="t",
            out=lambda _: None,
        )
        await record(
            questions=questions,
            registry=registry,
            fetcher=Counting(),
            ledger=ledger,
            code_version="t",
            out=lambda _: None,
            done=set(admitted_values(path)),
            previous=outcomes,
        )
    assert Counting.calls == 1


def test_reach_counts_a_rounds_titles_against_the_frozen_registry() -> None:
    snapshot = {
        "round": "minibench-2026-12-14",
        "questions": [
            {
                "post_id": 1,
                "type": "numeric",
                "title": "What will NVIDIA (NVDA) stock close at on December 18, 2026?",
            },
            {"post_id": 2, "type": "numeric", "title": "How many goals will a club score?"},
            {"post_id": 3, "type": "discrete", "title": "How many seats will a party win?"},
            {"post_id": 4, "type": "numeric", "title": "What will the population of a town be?"},
            {"post_id": 6, "type": "numeric", "title": "How many films will a studio release?"},
            {"post_id": 5, "type": "binary", "title": "Will NVDA close above 200 on 2026-12-18?"},
        ],
    }
    result = reach(snapshot, load_registry())
    assert result["questions"] == 5
    assert result["reached"] == 1
    assert result["by_rule"] == {"quoted": 1}
    assert result["share"] == 0.2
    assert result["P85"] == "held"
    # A quarter is inside 10% to 25% but not a smaller share than 22 of 97.
    four = {**snapshot, "questions": snapshot["questions"][:4]}
    assert reach(four, load_registry())["P85"] == "failed"


def test_reach_on_no_continuous_title_is_not_readable() -> None:
    result = reach({"round": "r", "questions": []}, load_registry())
    assert result["share"] is None
    assert result["P85"] == "not yet readable"

"""Manifold and Polymarket servers that answer with prices on both sides of T14 (M23)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from augur.clock import FixedClock
from augur.forecastbench import FBQuestion
from augur.ledger import Ledger
from augur.ratelimit import RateLimiter
from augur.replay import record_prices
from augur.research.markets import MarketsSearcher

from .forecastbench import FREEZE, QUESTION_SET

F = datetime.fromisoformat(FREEZE)
T14 = F + timedelta(days=14)
NOW = datetime(2026, 11, 19, tzinfo=UTC)
TOURNAMENT = f"forecastbench:{QUESTION_SET}"
TOKEN = "123456"


def _ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


class LateServer:
    """Manifold and Polymarket, both ignoring every time bound they are sent.

    Each answers with a price at the freeze (0.40), one an hour before T14
    (0.62) and one an hour after it (0.97, which must never be read).
    """

    def __init__(self) -> None:
        self.calls = 0
        self.points = (
            (F, 0.40),
            (T14 - timedelta(hours=1), 0.62),
            (T14 + timedelta(hours=1), 0.97),
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        path = request.url.path
        if path.endswith("/bets"):
            bets = [
                {"createdTime": _ms(t), "probAfter": p, "isCancelled": False}
                for t, p in self.points
            ]
            return httpx.Response(200, json=bets)
        if path.endswith("/markets"):
            market = {
                "conditionId": "b",
                "clobTokenIds": json.dumps([TOKEN, "999"]),
                "outcomes": json.dumps(["Yes", "No"]),
                "question": "Will event b happen?",
                "slug": "event-b",
            }
            return httpx.Response(200, json=[market])
        if path.endswith("/prices-history"):
            history = [{"t": int(t.timestamp()), "p": p} for t, p in self.points]
            return httpx.Response(200, json={"history": history})
        return httpx.Response(404, json={})


def searcher(server: LateServer, now: datetime = NOW) -> tuple[MarketsSearcher, httpx.AsyncClient]:
    http = httpx.AsyncClient(transport=httpx.MockTransport(server))
    limiter = RateLimiter(1000.0, burst=100)
    return MarketsSearcher(http, FixedClock(now), limiter=limiter), http


async def record(path: Path, questions: list[FBQuestion], now: datetime = NOW) -> LateServer:
    server = LateServer()
    s, http = searcher(server, now)
    async with http:
        with Ledger.open(path, FixedClock(now)) as ledger:
            await record_prices(
                questions=questions,
                tournament=TOURNAMENT,
                searcher=s,
                ledger=ledger,
                code_version="test",
                at_days=14,
                out=lambda _line: None,
            )
    return server

"""M22: whole shadow ticks with open questions in MiniBench and Fall FutureEval at once.

The poll (``scripts/poll.py``, unchanged) decides each tick's tournaments, the tick runs
``augur forecast --shadow-ledger`` and the template on them, and its export is published
before the next poll. Every MiniBench question is served before any FutureEval one, the
day's calls stay inside ``AUGUR_SHADOW_DAILY_CALLS``, nothing is posted, and a tick skips
what an earlier one holds.
"""

from __future__ import annotations

import io
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

from augur.baseline import questions_to_shadow, run_shadow
from augur.clock import FixedClock
from augur.config import Settings
from augur.export import export_jsonl
from augur.importer import import_exports
from augur.ledger import Ledger
from augur.llm.router import Router
from augur.runner import ForecastRun, RunReport
from augur.shadow import held_questions, questions_missing_template, templated_questions

from .conftest import T0
from .fakes.llm import ScriptedProvider
from .fakes.metaculus import FAKE_TOKEN, FakeMetaculus, binary_post
from .fakes.search import FixedSearcher
from .helpers import free_catalog
from .test_shadow import ROUTE, CountingTemplate, _client, _script

FUTUREEVAL = "33121"
MINIBENCH = "minibench"
PER_RUN = 4  # the shadow job's AUGUR_MAX_QUESTIONS_PER_RUN default


class Season:
    """A fake server with both projects open, a ledger branch and the poll's settings."""

    def __init__(self, tmp: Path, daily_calls: int = 1000) -> None:
        self.tmp = tmp
        self.server = FakeMetaculus(clock=FixedClock(T0))
        self.branch = tmp / "branch"
        self.shadow = tmp / "none.sqlite"
        self.ticks = 0
        self.poll = _script("poll")
        self.env = {
            "AUGUR_SCHEDULE": "all",
            "AUGUR_SHADOW": "true",
            "AUGUR_SHADOW_LEDGER": str(self.branch / "shadow"),
            "AUGUR_SHADOW_DAILY_CALLS": str(daily_calls),
            "AUGUR_MAX_QUESTIONS_PER_RUN": str(PER_RUN),
            "METACULUS_TOKEN": FAKE_TOKEN,
        }
        self.served: list[tuple[int, str, int]] = []  # (tick, tournament, question id)
        self.template_calls = 0
        self.minibench_open: dict[int, set[int]] = {}  # tick -> MiniBench questions open

    def open(self, tournament: str, *numbers: int) -> None:
        base = 500 if tournament == MINIBENCH else 600
        for n in numbers:
            post_id = base + 20 * n
            self.server.add_post(
                binary_post(post_id, post_id + 1, title=f"{tournament} {n}?"), tournament
            )

    def open_ids(self, tournament: str) -> set[int]:
        return {
            int(post["question"]["id"])
            for post_id, post in self.server.posts.items()
            if tournament in self.server.tournaments[post_id]
        }

    def polled(self) -> tuple[bool, list[str], list[str]]:
        def fetch(url: str, headers: Mapping[str, str]) -> Any:
            return self.server.handle(httpx.Request("GET", url, headers=dict(headers))).json()

        result: tuple[bool, list[str], list[str]] = self.poll.poll(
            self.env, fetch, sleep=lambda _s: None, now=T0
        )
        return result

    def used_today(self) -> int:
        """The calls the poll counts against the day: Augur's own, the template's estimate."""
        found = self.poll.read_shadow(str(self.branch / "shadow"), T0.strftime("%Y-%m-%d"))
        return int(found.calls_today + found.templates_today * self.poll.TEMPLATE_CALLS_DEFAULT)

    async def tick(self, http: httpx.AsyncClient) -> tuple[list[str], list[RunReport]]:
        """One scheduled shadow tick: the poll, then each tournament it named, as the
        workflow's shadow job runs them, then the template, then the push."""
        self.ticks += 1
        self.minibench_open[self.ticks] = self.open_ids(MINIBENCH)
        has_work, tournaments, _ = self.polled()
        if not has_work:
            return [], []
        clock = FixedClock(T0)
        workdir = self.tmp / f"tick{self.ticks}"
        workdir.mkdir(parents=True)
        path = workdir / "run.sqlite"
        ledger = Ledger.open(path, clock)
        provider = ScriptedProvider()
        reports = []
        for tournament in tournaments:
            run = ForecastRun(
                settings=Settings.model_validate(
                    {"provider": "replay", "model": "qwen2.5:7b", "ledger_path": path}
                ),
                clock=clock,
                ledger=ledger,
                router=Router.single(ROUTE, provider, free_catalog(ROUTE), clock),
                searchers=[FixedSearcher()],
                client=_client(http),
                out=io.StringIO(),
                probe_providers={"openrouter": provider},
            )
            report = await run.run(
                tournament,
                submit=False,
                samples=None,
                max_questions=PER_RUN,
                shadow=held_questions(self.shadow),
            )
            reports.append(report)
            for r in report.reports:
                if r.status == "forecast":
                    self.served.append((self.ticks, tournament, r.question.question_id))
        template = CountingTemplate()
        questions = questions_to_shadow(ledger) + questions_missing_template(
            self.shadow, clock.now(), also_templated=templated_questions(path)
        )
        await run_shadow(ledger, template, questions, clock)
        self.template_calls += len(template.calls)
        ledger.close()
        name = f"20261117T18{self.ticks:02d}00Z-{900 + self.ticks}-1"
        export_jsonl(path, self.branch / "shadow" / "2026-11-17" / f"{name}.jsonl")
        self.shadow = self.tmp / f"shadow-after-{self.ticks}.sqlite"
        import_exports([self.branch / "shadow"], self.shadow, clock)
        return tournaments, reports


async def test_a_season_of_ticks_serves_minibench_first_and_never_posts(tmp_path: Path) -> None:
    season = Season(tmp_path)
    season.open(MINIBENCH, 0, 1)
    season.open(FUTUREEVAL, 0, 1)
    async with season.server.client() as http:
        # Tick 1: MiniBench has work, so FutureEval is not polled at all.
        _, _, lines = season.polled()
        assert any("not polled, minibench comes first" in line for line in lines), lines
        assert (await season.tick(http))[0] == [MINIBENCH]
        # Tick 2: MiniBench is held; FutureEval gets the tick.
        assert (await season.tick(http))[0] == [FUTUREEVAL]
        # A question opens in each project between ticks: MiniBench's is served first.
        season.open(MINIBENCH, 2)
        season.open(FUTUREEVAL, 2)
        assert (await season.tick(http))[0] == [MINIBENCH]
        assert (await season.tick(http))[0] == [FUTUREEVAL]
        # Everything is held: the next poll finds no work, and no tick runs.
        has_work, _, lines = season.polled()
        assert not has_work, lines
        assert (await season.tick(http))[0] == []

    assert season.served == [
        (1, MINIBENCH, 501), (1, MINIBENCH, 521),
        (2, FUTUREEVAL, 601), (2, FUTUREEVAL, 621),
        (3, MINIBENCH, 541),
        (4, FUTUREEVAL, 641),
    ]  # fmt: skip
    # No FutureEval question was served while a MiniBench question was open and unheld.
    for tick, tournament, _ in season.served:
        if tournament == FUTUREEVAL:
            before = {q for t, name, q in season.served if name == MINIBENCH and t < tick}
            assert season.minibench_open[tick] <= before
    # Each question forecast once, and the template once, across the whole season.
    ids = [q for _, _, q in season.served]
    assert len(ids) == len(set(ids)) == 6
    assert season.template_calls == 6
    assert held_questions(season.shadow) == templated_questions(season.shadow) == set(ids)
    # Nothing was posted: no write reached the server.
    assert [r for r in season.server.requests if r.method != "GET"] == []
    assert season.server.forecasts == []
    assert season.server.comments == []
    assert season.used_today() <= int(season.env["AUGUR_SHADOW_DAILY_CALLS"])


async def test_futureeval_waits_when_a_run_would_pass_the_days_calls(tmp_path: Path) -> None:
    probe = Season(tmp_path / "probe")
    probe.open(MINIBENCH, 0, 1)
    async with probe.server.client() as http:
        await probe.tick(http)
    used = probe.used_today()
    found = probe.poll.read_shadow(str(probe.branch / "shadow"), T0.strftime("%Y-%m-%d"))
    per_question = found.augur_calls_per_question() + probe.poll.TEMPLATE_CALLS_DEFAULT
    # One call short of what a full FutureEval run would need on top of MiniBench's tick.
    allowance = int(used + PER_RUN * per_question) - 1

    season = Season(tmp_path / "tight", daily_calls=allowance)
    season.open(MINIBENCH, 0, 1)
    season.open(FUTUREEVAL, 0, 1)
    async with season.server.client() as http:
        assert (await season.tick(http))[0] == [MINIBENCH]
        assert season.used_today() == used
        has_work, tournaments, lines = season.polled()
        assert (has_work, tournaments) == (False, [])
        assert any(
            line.startswith(f"{FUTUREEVAL}: not polled, a run of {PER_RUN} would pass")
            for line in lines
        ), lines
        # MiniBench is never held back by the budget: a new question is still served.
        season.open(MINIBENCH, 2)
        assert (await season.tick(http))[0] == [MINIBENCH]
    assert [q for _, name, q in season.served if name == FUTUREEVAL] == []
    assert [q for _, _, q in season.served] == [501, 521, 541]
    assert season.server.forecasts == []

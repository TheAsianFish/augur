"""The tournament workflow's shadow job (M11) can never post.

Read as text (no YAML parser is a dependency): jobs are the two-space-indented
keys under ``jobs:``, and each job's block runs to the next one.
"""

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "tournament.yml"


def _code(text: str) -> str:
    """The workflow without comments, so prose cannot satisfy or break a check."""
    return "\n".join(
        line.split(" #", 1)[0] for line in text.splitlines() if not line.lstrip().startswith("#")
    )


def _jobs() -> dict[str, str]:
    text = _code(WORKFLOW.read_text(encoding="utf-8"))
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([A-Za-z0-9_-]+):\n", body, flags=re.M)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}


def test_the_shadow_job_never_passes_submit_or_reads_the_submit_switch() -> None:
    shadow = _jobs()["shadow"]
    assert "--submit" not in shadow
    assert "SUBMIT" not in shadow
    assert "AUGUR_SUBMIT" not in shadow
    assert shadow.count("--shadow-ledger shadow.sqlite") >= 3


def test_shadow_and_forecast_jobs_never_both_run() -> None:
    jobs = _jobs()
    assert "needs.poll.outputs.mode == 'forecast'" in jobs["forecast"]
    assert "vars.AUGUR_SHADOW != 'true'" in jobs["forecast"]
    assert "vars.AUGUR_SUBMIT == 'true'" in jobs["forecast"]
    assert "!inputs.shadow" in jobs["forecast"]
    assert "needs.poll.outputs.mode == 'shadow'" in jobs["shadow"]


def test_the_mode_is_decided_once_in_the_poll_job_and_read_by_every_later_job() -> None:
    jobs = _jobs()
    poll = jobs["poll"]
    steps = re.split(r"^      - ", poll, flags=re.M)
    names = [s.split("\n", 1)[0] for s in steps]
    mode = next(i for i, n in enumerate(names) if n == "name: Decide this run's mode")
    fetch = next(i for i, n in enumerate(names) if "shadow ledger" in n)
    polled = next(i for i, n in enumerate(names) if n.startswith("name: Poll"))
    assert mode < fetch < polled
    assert "python3 scripts/run_mode.py" in steps[mode]
    assert "if: steps.mode.outputs.mode == 'shadow'" in steps[fetch]
    assert "if: steps.mode.outputs.mode != 'off'" in steps[polled]
    assert "mode: ${{ steps.mode.outputs.mode }}" in poll
    assert "chain_minutes: ${{ steps.mode.outputs.chain_minutes }}" in poll
    # Only the mode step reads the switches that pick a job; no later job re-derives the mode.
    for name in ("shadow", "chain"):
        assert "vars.AUGUR_SHADOW " not in jobs[name]
        assert "vars.AUGUR_SCHEDULE" not in jobs[name]
    assert "vars.AUGUR_CHAIN_MINUTES" not in jobs["chain"]


def test_the_chain_follows_only_a_poll_that_set_its_minutes() -> None:
    chain = _jobs()["chain"]
    assert "needs.poll.outputs.chain_minutes != ''" in chain
    assert "MINUTES: ${{ needs.poll.outputs.chain_minutes }}" in chain
    assert "github.ref == 'refs/heads/main'" in chain
    assert "github.event.repository.private != true" in chain
    # The visibility is checked again from the API before the wait, then the dispatch.
    assert chain.index("--jq .private") < chain.index("sleep") < chain.index("gh workflow run")


def test_the_shadow_job_pushes_after_each_contestant_whatever_happened() -> None:
    shadow = _jobs()["shadow"]
    steps = re.split(r"^      - ", shadow, flags=re.M)
    names = [s.split("\n", 1)[0] for s in steps]
    forecast = next(i for i, n in enumerate(names) if n.startswith("name: Forecast"))
    template = next(i for i, n in enumerate(names) if n.startswith("name: Template"))
    reader = next(i for i, n in enumerate(names) if n.startswith("name: Newer free reader"))
    anchor = next(i for i, n in enumerate(names) if n.startswith("name: Numeric anchor"))
    pushes = [i for i, s in enumerate(steps) if "push_shadow.sh" in s]
    assert len(pushes) == 4
    assert forecast < pushes[0] < template < pushes[1] < reader < pushes[2] < anchor < pushes[3]
    for i in (*pushes, template, reader, anchor):
        assert "if: always()" in steps[i]
    # One name per tick, so each push replaces the one before instead of adding a file.
    assert all('"$SHADOW_NAME"' in steps[i] for i in pushes)
    for i in (forecast, template, reader, anchor):
        minutes = re.search(r"timeout-minutes: (\d+)", steps[i])
        assert minutes is not None
    total = sum(int(m) for m in re.findall(r"^        timeout-minutes: (\d+)", shadow, re.M))
    job = int(re.search(r"^    timeout-minutes: (\d+)", shadow, re.M).group(1))  # type: ignore[union-attr]
    assert total + 10 <= job, "every step fits the job with time to push"


def test_the_reader_runs_last_only_behind_its_variable_and_never_posts() -> None:
    shadow = _jobs()["shadow"]
    steps = re.split(r"^      - ", shadow, flags=re.M)
    reader = [s for s in steps if "augur reader" in s]
    assert len(reader) == 1
    step = reader[0]
    assert step.startswith("name: Newer free reader (reported arm, M16)")
    assert "if: always() && vars.AUGUR_SHADOW_READER == 'true'" in step
    assert "continue-on-error: true" in step
    assert "AUGUR_SHADOW_READER: 'true'" in step
    assert "AUGUR_SHADOW_DAILY_CALLS: ${{ vars.AUGUR_SHADOW_DAILY_CALLS }}" in step
    assert "--ledger run.sqlite --shadow-ledger shadow.sqlite" in step
    assert "--max-minutes 8" in step
    assert "--submit" not in step
    assert "METACULUS_TOKEN" not in step, "the reader reads the ledger, not Metaculus"
    reader_push = [s for s in steps if "push_shadow.sh" in s][-2]
    assert "vars.AUGUR_SHADOW_READER == 'true'" in reader_push


def test_the_anchor_runs_after_every_other_push_without_secrets_and_never_fails_the_job() -> None:
    """M24: the anchor's step follows every other row's push, so it can delay or remove
    none of them; it cannot fail the job, reads no secret and never posts."""
    shadow = _jobs()["shadow"]
    steps = re.split(r"^      - ", shadow, flags=re.M)
    names = [s.split("\n", 1)[0] for s in steps]
    anchor = [i for i, s in enumerate(steps) if "augur anchor" in s]
    assert len(anchor) == 1
    i = anchor[0]
    step = steps[i]
    assert names[i] == "name: Numeric anchor (reported row, M24)"
    assert "id: anchor" in step
    assert "if: always()" in step
    assert "continue-on-error: true" in step
    assert "timeout-minutes: 4" in step
    assert "--live --ledger run.sqlite --shadow-ledger shadow.sqlite" in step
    assert "--max-seconds 150" in step
    assert "--submit" not in step
    assert "secrets." not in step, "the anchor reads no secret"
    assert "env:" not in step, "the anchor is given no environment of its own"
    pushes = [j for j, s in enumerate(steps) if "push_shadow.sh" in s]
    assert all(j < i for j in pushes[:-1]), "every other row is pushed before the anchor runs"
    assert pushes[-1] == i + 1, "the anchor's own push follows it"
    others = [j for j, s in enumerate(steps) if "augur " in s and "augur anchor" not in s]
    assert all(j < i for j in others), "nothing runs after the anchor but its push and reports"
    fail = next(s for s in steps if s.startswith("name: Fail if a step failed"))
    assert "anchor" not in fail
    summary = next(s for s in steps if s.startswith("name: Summary"))
    assert "anchor ${{ steps.anchor.outcome }}" in summary


def test_the_shadow_job_installs_the_template_and_uses_the_free_route() -> None:
    shadow = _jobs()["shadow"]
    assert "--extra baseline" in shadow
    assert "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free" in shadow
    assert "AUGUR_MAX_COST_PER_RUN: '0.00'" in shadow


def test_the_poll_reads_the_shadow_ledger_only_in_shadow_mode() -> None:
    poll = _jobs()["poll"]
    assert "scripts/shadow_fetch.sh" in poll
    assert "AUGUR_SHADOW: ${{ steps.mode.outputs.mode == 'shadow' }}" in poll
    assert "AUGUR_SCHEDULE: ${{ steps.mode.outputs.schedule }}" in poll


def test_every_job_has_a_timeout() -> None:
    for name, body in _jobs().items():
        assert re.search(r"^    timeout-minutes: \d+", body, re.M), name


def test_a_chained_shadow_tick_takes_the_shadow_cap_not_the_dispatch_default() -> None:
    shadow = _jobs()["shadow"]
    line = next(x for x in shadow.splitlines() if "AUGUR_MAX_QUESTIONS_PER_RUN:" in x)
    assert "!inputs.chained && inputs.max_questions" in line
    assert "vars.AUGUR_SHADOW_MAX_QUESTIONS || '4'" in line

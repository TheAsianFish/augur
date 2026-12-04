"""``augur anchor``: M24's offline reading, its recording, and the shadow tick's row."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from augur import anchoreval
from augur.anchor import load_registry
from augur.clock import SystemClock
from augur.errors import MissingCredentialsError

if TYPE_CHECKING:
    from augur.config import Settings


def add_parser(sub: Any) -> None:
    an = sub.add_parser(
        "anchor",
        help="M24: the numeric anchor (last value plus the series' own same-horizon changes): "
        "reach and scores on the 97 in-sample titles, or a shadow tick's reference row",
        description=(
            "With no option, rebuild data/anchor/m24-anchor.json from the committed inputs (no "
            "network, no model call). --record fetches those inputs (needs METACULUS_TOKEN and the "
            "network). --live writes the anchor reference row on a shadow tick's ledger, last and "
            "under a time cap."
        ),
    )
    mode = an.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true", help="exit 1 if the committed file differs from a re-run"
    )
    mode.add_argument(
        "--record",
        action="store_true",
        help="fetch the 97 posts, every reached question's values as of its open and outcomes",
    )
    mode.add_argument(
        "--reach",
        type=Path,
        metavar="SNAPSHOT",
        help="P85: how many of a standings snapshot's numeric and discrete titles the frozen "
        "registry reaches (offline; `augur standings --round R --out F` writes the snapshot)",
    )
    from augur import anchorlive

    anchorlive.add_live_arguments(an)


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8")


def _resume(path: Path) -> tuple[set[int], dict[str, Any]]:
    """Questions the ledger already holds admitted values for, and the outcomes already read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    done = set(anchoreval.admitted_values(path)) if path.exists() else set()
    out = anchoreval.OUTCOMES_PATH
    previous = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    kept = {k: v for k, v in previous.items() if int(k) in done and v.get("value") is not None}
    return done, kept


async def _record(settings: Settings) -> int:
    from augur.anchorfetch import AnchorFetcher
    from augur.ledger import Ledger
    from augur.llm.factory import default_http_client
    from augur.metaculus import MetaculusClient
    from augur.runner import code_version

    if not settings.has_metaculus_token:
        raise MissingCredentialsError("augur anchor --record", ("METACULUS_TOKEN",))
    registry = load_registry()
    clock = SystemClock()
    async with default_http_client() as http:
        client = MetaculusClient.from_settings(settings, http)
        posts = [
            anchoreval.slim_post(await client.get_post(pid))
            for pid in anchoreval.in_sample_posts(registry)
        ]
        _write_json(anchoreval.QUESTIONS_PATH, {"posts": posts})
        questions = anchoreval.load_questions()
        path: Path = anchoreval.LEDGER_PATH
        done, previous = _resume(path)
        ledger = Ledger.open(path, clock)
        try:
            report, outcomes = await anchoreval.record(
                questions=questions,
                registry=registry,
                fetcher=AnchorFetcher(http, clock),
                ledger=ledger,
                code_version=code_version(),
                done=done,
                previous=previous,
            )
        finally:
            ledger.close()
    _write_json(anchoreval.OUTCOMES_PATH, outcomes)
    print(
        f"recorded {report.recorded}, failed {report.failed}, unreached {report.unreached}; "
        f"wrote {anchoreval.QUESTIONS_PATH}, {path} and {anchoreval.OUTCOMES_PATH}"
    )
    return 0


def _reach(path: Path) -> int:
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    result = anchoreval.reach(snapshot, load_registry())
    for row in result["rows"]:
        print(f"  {row['post_id']} {row['rule']:<9} {row['series']:<22} {row['title']}")
    rules = ", ".join(f"{k} {v}" for k, v in result["by_rule"].items()) or "none"
    share = "n/a" if result["share"] is None else f"{result['share']:.0%}"
    print(
        f"{result['round']}: the frozen registry reaches {result['reached']} of "
        f"{result['questions']} numeric and discrete titles ({share}; {rules})"
    )
    print(f"P85: {result['P85']} (10% to 25%, and a smaller share than 22 of 97)")
    return 0


async def main(args: argparse.Namespace, settings: Settings) -> int:
    if args.live:
        from augur import anchorlive

        return await anchorlive.live_main(args, settings)
    if args.record:
        return await _record(settings)
    if args.reach is not None:
        return _reach(args.reach)
    status, message = anchoreval.run(check=args.check)
    print(message)
    if status == 0:
        snapshot = json.loads(anchoreval.SNAPSHOT_PATH.read_text(encoding="utf-8"))
        for line in anchoreval.summary_lines(snapshot):
            print(line)
    return status

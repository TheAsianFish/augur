"""``augur fbsubmit``: M26's forecast sets for ForecastBench, and their checks."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from augur import fbsubmit
from augur.clock import SystemClock
from augur.fbsubmit import SubmitError

if TYPE_CHECKING:
    from augur.config import Settings


def add_parser(sub: Any) -> None:
    p = sub.add_parser(
        "fbsubmit",
        help="M26: write and check a forecast set for ForecastBench's tournament",
        description=(
            "PLAN.md's m26-registration. Arm 1 (no model: the freeze value on market questions, "
            "M21's composite X on dataset questions), arm 2 (one draw of nemotron-3-ultra "
            "blended one-third with the freeze value on market questions) or arm 3 (the "
            "log-odds mean of nemotron-3-ultra and nemotron-3.5-super-vl in the model's "
            "place), written as <due>.<organization>.<arm>.json and checked against the "
            "organiser's format. Never reads a resolution set; never uploads. --check "
            "recomputes the file (arms 2 and 3 from their ledger, no call) and compares it "
            "byte for byte. --seen writes M26's table of arm 1 on the resolved corpus sets."
        ),
    )
    p.add_argument("--question-set", type=Path, help="a published <due>-llm.json")
    p.add_argument("--arm", type=int, choices=(1, 2, 3))
    p.add_argument("--out", type=Path, help="directory for the forecast set")
    p.add_argument(
        "--organization",
        help=f"the organiser's name for the team (default ${fbsubmit.ORGANIZATION_ENV}, else "
        f"{fbsubmit.DEFAULT_ORGANIZATION!r}); anonymous entries use 'Anonymous N'",
    )
    p.add_argument("--ledger", type=Path, help="the draws' own ledger (arms 2 and 3)")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="cutoff 20 h after the start, a fixed --sample of market questions, and "
        "dry-run.json (minutes, calls, draws returned in time, the projection) in --out",
    )
    p.add_argument("--sample", type=int, help="with --dry-run: the first N market questions")
    p.add_argument("--check", action="store_true", help="recompute and compare; no call")
    p.add_argument(
        "--seen", action="store_true", help="arm 1 on the resolved corpus sets (seen data)"
    )


async def _remaining(settings: Settings) -> int | None:
    from augur.llm.endpoints import parse_route
    from augur.llm.factory import default_http_client
    from augur.llm.probe import openrouter_key_status

    route = parse_route(fbsubmit.ULTRA, settings.endpoints)
    key = settings.keys.get(route.endpoint.key_env) if route.endpoint.key_env else None
    async with default_http_client() as http:
        status = await openrouter_key_status(http, route.endpoint, key)
    daily = (status or {}).get("free_model_daily_requests")
    left = daily.get("remaining") if isinstance(daily, dict) else None
    return int(left) if isinstance(left, int | float) else None


def _compare(path: Path, text: str, check: bool) -> bool:
    if check:
        same = path.exists() and path.read_text(encoding="utf-8") == text
        print(f"{path} {'matches a fresh run' if same else 'differs from a fresh run'}")
        return same
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"wrote {path}")
    return True


async def main(args: argparse.Namespace, settings: Settings) -> int:
    root = Path.cwd()
    if args.seen:
        from augur import fbsubmit_eval

        return fbsubmit_eval.main(root, check=args.check)
    if args.question_set is None or args.arm is None or args.out is None:
        raise SubmitError("augur fbsubmit needs --question-set, --arm and --out (or --seen)")
    if args.dry_run != (args.sample is not None):
        raise SubmitError("--dry-run and --sample go together: a real run forecasts every question")
    if args.arm == 1 and (args.ledger or args.dry_run):
        raise SubmitError("arm 1 calls no model: no --ledger or --dry-run")
    if args.arm > 1 and args.ledger is None:
        raise SubmitError(f"arm {args.arm} needs --ledger, the draws' own ledger")
    qs = fbsubmit.load_question_set(args.question_set)
    organization = (
        args.organization
        or os.environ.get(fbsubmit.ORGANIZATION_ENV, "").strip()
        or fbsubmit.DEFAULT_ORGANIZATION
    )
    routes = fbsubmit.ROUTES[args.arm]
    base = fbsubmit.arm1(qs, root)
    print(
        f"{qs.name}: {len(qs.market)} market and {len(qs.dataset)} dataset questions "
        f"(sha256 {qs.sha256[:12]})"
    )
    if routes and not args.check:
        from augur.runner import code_version

        clock = SystemClock()
        cutoff = fbsubmit.cutoff_for(qs, clock.now(), args.dry_run)

        async def remaining() -> int | None:
            return await _remaining(settings)

        await fbsubmit.draw(
            qs=qs,
            routes=routes,
            settings=settings,
            ledger_path=args.ledger,
            cutoff=cutoff,
            clock=clock,
            code_version=code_version(),
            sample=args.sample,
            remaining=remaining,
            dry_run=args.dry_run,
        )
    draws = fbsubmit.read_draws(args.ledger, qs, routes, args.dry_run) if routes else {}
    doc, counts = fbsubmit.forecast_set(args.arm, qs, base, draws, organization)
    name = fbsubmit.filename(qs.due, organization, args.arm)
    text = fbsubmit.dumps(doc)
    v = fbsubmit.validate(json.loads(text), qs, name)
    print(f"arm {args.arm}: {json.dumps(counts.as_dict(), sort_keys=True)}")
    print(f"{name}: {v.line()}")
    for e in v.errors[:10]:
        print(f"  {e}")
    if len(v.errors) > 10:
        print(f"  ... and {len(v.errors) - 10} more")
    if not v.ok:
        if not args.check:
            print("not written: the organiser would refuse or impute it")
        return 1
    ok = _compare(args.out / name, text, args.check)
    if args.dry_run:
        report: dict[str, Any] = fbsubmit.dry_run_report(args.ledger, qs, routes)
        print(
            f"dry run: {report['draws_returned_in_time']}/{report['draws_planned']} draws in "
            f"time, {report['calls']} calls, {report['wall_minutes']} min; projected "
            f"{report['projected_minutes_whole_set']} min for {report['market_questions']}; "
            f"P99 {report['p99']['verdict']}"
        )
        ok = (
            _compare(
                args.out / f"dry-run-arm{args.arm}.json", fbsubmit.dumps_report(report), args.check
            )
            and ok
        )
    return 0 if ok else 1

#!/usr/bin/env python3
"""Save the Tournament workflow's public runs list, paged, for ``augur shadowread`` (M20).

Standard library only, no token: the repository is public, so GitHub's REST API
answers anonymously (60 requests an hour). It pages
``actions/workflows/tournament.yml/runs`` until a page ends before ``--since``,
keeps the fields ``augur shadowread`` and ``scripts/chain_spacing.py`` read, and,
for at most ``--max-jobs`` runs that failed or were cancelled, the job and step conclusions from
``actions/runs/ID/jobs``, so a failing ``shadow`` job is diagnosed from its public
steps. Logs need a token and are never fetched.

    python3 scripts/fetch_runs.py --since 2026-11-27T17:46:24Z --out runs.json
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

API = "https://api.github.com/repos"
RUN_FIELDS = (
    "id",
    "name",
    "event",
    "head_branch",
    "head_sha",
    "run_attempt",
    "run_started_at",
    "created_at",
    "updated_at",
    "status",
    "conclusion",
)


def get_json(url: str) -> Any:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "augur-shadowread"}
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 (https constant)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"fetch_runs: GET {url} answered {exc.code}; try again later") from None


def _trim_run(run: dict[str, Any]) -> dict[str, Any]:
    return {k: run.get(k) for k in RUN_FIELDS}


def _trim_jobs(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "name": job.get("name"),
            "conclusion": job.get("conclusion"),
            "started_at": job.get("started_at"),
            "completed_at": job.get("completed_at"),
            "steps": [
                {
                    "number": s.get("number"),
                    "name": s.get("name"),
                    "conclusion": s.get("conclusion"),
                }
                for s in job.get("steps") or []
            ],
        }
        for job in body.get("jobs") or []
    ]


def fetch(repo: str, since: str, max_jobs: int, get: Any = get_json) -> dict[str, Any]:
    runs: list[dict[str, Any]] = []
    page = 1
    while True:
        url = f"{API}/{repo}/actions/workflows/tournament.yml/runs?per_page=100&page={page}"
        batch = get(url).get("workflow_runs") or []
        runs.extend(_trim_run(r) for r in batch)
        if not batch or min(str(r.get("created_at")) for r in batch) < since:
            break
        page += 1
    kept = sorted(
        (r for r in runs if str(r.get("created_at")) >= since), key=lambda r: str(r["created_at"])
    )
    jobs: dict[str, list[dict[str, Any]]] = {}
    # A job past its ``timeout-minutes`` is reported as cancelled, so cancelled runs are
    # fetched too; one the concurrency group replaced before it started has no jobs.
    diagnosed = ("failure", "timed_out", "cancelled")
    for run in [r for r in kept if r.get("conclusion") in diagnosed][-max_jobs:]:
        jobs[str(run["id"])] = _trim_jobs(get(f"{API}/{repo}/actions/runs/{run['id']}/jobs"))
    return {
        "fetched_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repository": repo,
        "since": since,
        "workflow_runs": kept,
        "jobs": jobs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default="TheAsianFish/augur")
    parser.add_argument("--since", required=True, help="ISO 8601 UTC, e.g. 2026-11-27T17:46:24Z")
    parser.add_argument("--max-jobs", type=int, default=20)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    body = fetch(args.repo, args.since, args.max_jobs)
    args.out.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(body['workflow_runs'])} run(s) since {args.since}; {len(body['jobs'])} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

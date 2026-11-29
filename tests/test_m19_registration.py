"""M19's registration: RESULTS.md carries PLAN.md's registered text byte for byte."""

from __future__ import annotations

import re
from pathlib import Path

from augur.report import render_m19_registration

REPO = Path(__file__).resolve().parents[1]


def test_registration_is_planned_text_verbatim() -> None:
    plan = (REPO / "PLAN.md").read_text(encoding="utf-8")
    start, end = "<!-- m19-registration:begin -->\n", "<!-- m19-registration:end -->"
    want = plan.split(start, 1)[1].split(end, 1)[0]
    assert render_m19_registration(REPO) == want
    results = (REPO / "RESULTS.md").read_text(encoding="utf-8")
    m = re.search(
        r"<!-- augur:begin m19-registration -->\n(.*?)<!-- augur:end m19-registration -->",
        results,
        re.S,
    )
    assert m is not None
    assert m.group(1) == want


def test_registration_names_the_fixed_numbers() -> None:
    body = render_m19_registration(REPO)
    for needle in ("10%, 25%, 50%, 75%", "seed 20261119", "500", "1.5 times", "1.645"):
        assert needle in body
    assert re.findall(r"\*\*(P\d+)\.\*\*", body) == ["P67", "P68", "P69"]

"""Every registration block in PLAN.md, the floor rule included, is pinned byte for byte.

A prediction and its decision rule are committed before the run that tests
them and never edited after (CONTRIBUTING.md, "Pre-stated predictions"). Each
block's SHA-256 is pinned here when it is registered, so an edit to any of
them fails the build instead of relying on review.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

PINNED = {
    "floor-rule": "b672cd5d3de82cbed290174227e1c2e6688d9c22b41a0bf9d227e43613b30586",
    "q6-preregistration": "0e88d6dc9b6621a12bb0c71961f3cb0481870ef161dc03d9d18779f2be2953ba",
    "m12-registration": "26a8cf525d20c3aae51cabbf886d0c502ce713361b70ae5c16dd4f89b4815133",
    "m13-registration": "aee768608137e8122384cc7f1bf780b7844930440c614ecde31266a22712b975",
    "m14-registration": "4c9dfa838e0674eb86af21a8cba4f63c223ff9ec2a1c846026ce69401dce5455",
    "m15-registration": "1750b6fe836290f9f124e7774cbe20c17f84cbf30c7a76c3d6c994e14806891b",
    "m16-registration": "52c234caa1ad11c2ec80290bfeae47d5c4100eb9a43ee6198549d7fd8ed29fd8",
    "m18-registration": "fa6519e4446b7645999093d4325058ed5dabe9cf1049b7c75c52474fb4376291",
    "m19-registration": "2177690f91e73968518fb70b62d607e1a20ba0752ab6c548ca9512dcb29c6d91",
    "m20-registration": "76566f5ae41b92c78f2c237db49baae71284bd6743d7aa6b2b942d752688a1a9",
    "m21-registration": "ff811b93e2fbe9aef79bdbc4320acb8183bd3c8e5ceb9575b8e42e426f4d0c36",
    "m22-registration": "4a243e5722d3aaa9243820366700bdd243abf1cc358ea718ac7556e8202eb6a2",
    "m23-registration": "383f52f3f08d0c60bd816beeb83197b0e7be2a5ab988b037e26df8688c566d1a",
    "m24-registration": "01002bcd04e5c0566d104b9a09224e81b16b4167f66cb626b35bb81d5e5acaa8",
    "m25-registration": "8f0de6ae076ee5b30fd9c6680bc39ce18f315d6e294f208adca18096bd17ca3c",
    "m26-registration": "f06a85a6baeb25677fe38cf06d8e89882e9ab849637c1821c8d1a76b8cb3786b",
    "m27-registration": "2a9de3626db9b2b7f1fbe8bd14b1d7880f4d052f4dca84f23c2b44b1113bac5f",
}


def _blocks() -> dict[str, str]:
    plan = (REPO / "PLAN.md").read_text(encoding="utf-8")
    return {
        m.group(1): m.group(2)
        for m in re.finditer(r"<!-- ([a-z0-9-]+):begin -->\n(.*?)<!-- \1:end -->", plan, re.S)
    }


def test_every_block_is_pinned() -> None:
    assert set(_blocks()) == set(PINNED)


@pytest.mark.parametrize("name", sorted(PINNED))
def test_the_block_is_byte_identical_to_its_registration(name: str) -> None:
    body = _blocks()[name]
    assert hashlib.sha256(body.encode("utf-8")).hexdigest() == PINNED[name]

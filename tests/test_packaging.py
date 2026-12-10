"""The package metadata agrees with the code, and the wheel's data files exist."""

import tomllib
from pathlib import Path

import augur

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_the_package_version_is_the_one_the_code_reports() -> None:
    assert PYPROJECT["project"]["version"] == augur.__version__


def test_every_file_forced_into_the_wheel_exists_and_is_in_the_sdist() -> None:
    hatch = PYPROJECT["tool"]["hatch"]["build"]["targets"]
    forced: dict[str, str] = hatch["wheel"]["force-include"]
    sdist = hatch["sdist"]["include"]
    for source, target in forced.items():
        assert (ROOT / source).exists(), source
        assert target.startswith("augur/"), target
        # The wheel is built from the sdist, so the source must travel with it.
        assert any(source.startswith(entry.strip("/")) for entry in sdist), source


def test_the_image_build_copies_every_file_forced_into_the_wheel() -> None:
    # The Dockerfile builds the wheel from what it copies, so a forced file it
    # does not copy fails `make docker` (it did, once the anchor registry was bundled).
    forced: dict[str, str] = PYPROJECT["tool"]["hatch"]["build"]["targets"]["wheel"][
        "force-include"
    ]
    copied = [
        line.split()[1]
        for line in (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
        if line.startswith("COPY ") and not line.startswith("COPY --from")
    ]
    kept = [
        line[1:]
        for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.startswith("!")
    ]
    for source in forced:
        assert any(source == entry or source.startswith(entry + "/") for entry in copied), source
        assert any(source == entry or source.startswith(entry + "/") for entry in kept), source


def test_the_sdist_leaves_out_the_ledgers_and_runs() -> None:
    include = PYPROJECT["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    assert "/data" not in include
    assert not any(
        entry.startswith(("/data/ledgers", "/data/runs", "/.github")) for entry in include
    )

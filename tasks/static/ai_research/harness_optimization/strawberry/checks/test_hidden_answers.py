"""Keep the private answer keys out of loose code and the runtime IDs unguessable."""

from __future__ import annotations

import json
import tarfile
from pathlib import Path

import pytest
from sessions.visits import opaque
from verifier.run import run_salt

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "tests/private"


def test_check_files_ship_only_inside_the_archive() -> None:
    """Find one packed check file per private visit and none beside the data.

    A visit's check file states its expected calls and facts. The grading code
    is shown to reviewers and, in an adversarial review, to an attacker; a key
    left as a `.py` file goes with it. The same must hold for the built bundle.
    """
    people = json.loads((PRIVATE / "panel.json").read_text())
    expected = sorted(
        f"{person['directory']}/sessions/{visit['key']}/assertions.py"
        for person in people
        for visit in person["visits"]
    )
    with tarfile.open(PRIVATE / "visit_checks.tar") as archive:
        members = archive.getmembers()
    assert sorted(m.name for m in members) == expected and len(expected) == 100
    assert all(m.isreg() and m.uid == 0 and m.mtime == 0 for m in members)
    assert not list((PRIVATE / "trajectories").rglob("*.py"))
    bundle = ROOT / "dist/swe-m2_ai-research_harnesopt-strawberry/tests"
    if bundle.exists():
        assert not list(bundle.rglob("assertions.py"))
    recipe = (ROOT / "tests/Dockerfile").read_text()
    assert "tar -xf /tmp/visit_checks.tar -C /tests/private/trajectories" in recipe


def test_runtime_ids_depend_on_a_private_run_salt(tmp_path: Path) -> None:
    """Change every ID with the salt, and keep the salt for a resumed run.

    Args:
        tmp_path: Two separate run directories.
    """
    first, second = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    salt = run_salt(first)
    assert len(salt) == 32 and run_salt(first) == salt
    assert run_salt(second) != salt
    assert (first / "ids.salt").stat().st_mode & 0o077 == 0
    name = "some_person/visit-3"
    assert opaque(name, salt) == opaque(name, salt)
    assert opaque(name, salt) != opaque(name, run_salt(second))
    assert len(opaque(name, salt)) == 24
    with pytest.raises(ValueError):
        opaque(name, "")

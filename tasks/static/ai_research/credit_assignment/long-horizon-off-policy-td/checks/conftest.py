"""Make the task's ``common/`` folder importable so checks can load credit_lab."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "common"))

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def pytest_ignore_collect(collection_path: Path, config) -> bool | None:
    """Skip the fixtures' own unit tests when running the checks.

    The contract check runs pytest on a fixture's folder, which also loads this
    file; those runs name a path inside ``fixtures/`` and must collect normally.
    """
    if not collection_path.resolve().is_relative_to(FIXTURES):
        return None
    targets = [Path(a.split("::")[0]).resolve() for a in config.args]
    return True if not any(t.is_relative_to(FIXTURES) for t in targets) else None

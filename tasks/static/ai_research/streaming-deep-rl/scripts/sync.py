"""Copy the public runner into the verifier's build context.

The verifier must evaluate with its own copy, so it is part of
``tests/``. Run this after changing ``environment/app``; ``--check`` exits
non-zero when the copy has drifted.

Usage: ``python scripts/sync.py [--check]``
"""

from __future__ import annotations

import filecmp
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
SOURCE = TASK / "environment" / "app"
TARGET = TASK / "tests" / "trusted"
PACKAGES = ("runner",)


def differences() -> list[str]:
    """List files that differ between the public packages and the verifier's copies."""
    found: list[str] = []
    for package in PACKAGES:
        names = {
            p.name for root in (SOURCE, TARGET) for p in (root / package).glob("*.py")
        }
        for name in sorted(names):
            a, b = SOURCE / package / name, TARGET / package / name
            if not (a.is_file() and b.is_file() and filecmp.cmp(a, b, shallow=False)):
                found.append(f"{package}/{name}")
    return found


def main(argv: list[str]) -> int:
    """Copy the packages, or report drift with ``--check``."""
    if "--check" in argv:
        drift = differences()
        for name in drift:
            print(f"differs: {name}")
        return 1 if drift else 0
    for package in PACKAGES:
        shutil.rmtree(TARGET / package, ignore_errors=True)
        shutil.copytree(
            SOURCE / package,
            TARGET / package,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

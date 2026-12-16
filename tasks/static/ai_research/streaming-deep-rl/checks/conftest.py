"""Make the verifier's modules importable by the author-side checks."""

import sys
from pathlib import Path

TESTS = str(Path(__file__).resolve().parents[1] / "tests")
sys.path.insert(0, TESTS)

import verifier  # noqa: F401

# ``tests/`` also holds the staged copy of the framework (``tests/usrl``), which
# would shadow the installed ``usrl`` as a namespace package; ``verifier`` finds
# its own modules without the entry.
sys.path.remove(TESTS)

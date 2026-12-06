"""Shared fixtures for the td_learner tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Make the package and credit_lab importable when pytest is run from anywhere.
ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT),):
    if p not in sys.path:
        sys.path.insert(0, p)


@pytest.fixture(scope="session")
def small_instance():
    from credit_lab import envs
    return envs.key_door(20, 2, 0.0, 0.95, 0.3, "one_hot")


@pytest.fixture(scope="session")
def counterexample():
    from credit_lab import envs
    return envs.baird(6, 0.99)

"""Shared paths and builders for the task's local development checks.

These checks need PyTorch, which the repository's root environment does not
install. Run them from an environment that has the packages in
environment/pyproject.toml, with common/ on the import path of both this
process and the worker (a .pth file in site-packages does both).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT / "common", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

pytest.importorskip("torch")

from plasticity_retention_runtime import Dataset


@pytest.fixture(scope="session")
def patterns() -> Dataset:
    """Return a small learnable dataset of noisy 12x12 patterns in ten classes."""
    rng = np.random.default_rng(0)
    prototypes = rng.integers(0, 255, size=(10, 1, 12, 12))

    def draw(count: int) -> tuple[np.ndarray, np.ndarray]:
        labels = rng.integers(0, 10, size=count)
        noisy = prototypes[labels] + rng.normal(0, 40, size=(count, 1, 12, 12))
        return np.clip(noisy, 0, 255).astype(np.uint8), labels.astype(np.int64)

    train_x, train_y = draw(3000)
    test_x, test_y = draw(600)
    return Dataset("patterns", train_x, train_y, test_x, test_y, 10)

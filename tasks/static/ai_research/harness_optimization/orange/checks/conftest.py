"""Make author-side verifier modules importable without packaging candidate code."""

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from verifier.contracts import VerificationContext

TASK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK_ROOT / "scripts"))

sys.path.insert(0, str(TASK_ROOT / "tests"))
sys.path.insert(0, str(TASK_ROOT / "common/chroma-service"))
sys.path.insert(0, str(TASK_ROOT / "environment/resources"))
sys.path.insert(0, str(TASK_ROOT / "environment/broker"))


@pytest.fixture
def context(tmp_path: Path, chroma_endpoint: dict[str, str]) -> "VerificationContext":
    """Share the conforming application fixture across author regression modules.

    Args:
        tmp_path: Isolated workspace for this test.
        chroma_endpoint: Fresh protected database endpoint.

    Returns:
        The same controlled context used by the verifier integration suite.
    """
    from test_verifier import context as context_fixture

    return context_fixture.__wrapped__(tmp_path, chroma_endpoint)


@pytest.fixture
def chroma_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[dict[str, str]]:
    """Provide a fresh protected HTTP database to tests that exercise storage.

    Args:
        tmp_path: Test-specific data directory, removed by pytest.
        monkeypatch: Restores endpoint environment variables after the test.

    Yields:
        Connection settings for the service, never production credentials.
    """
    from chroma_support import chroma_service

    with chroma_service(tmp_path / "chroma-service") as endpoint:
        for key, value in endpoint.items():
            monkeypatch.setenv(key, value)
        yield endpoint

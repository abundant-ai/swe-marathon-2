"""Fixture: every unit test is skipped, so none passes."""
import pytest


@pytest.mark.skip(reason="fixture")
def test_never_runs() -> None:
    raise AssertionError

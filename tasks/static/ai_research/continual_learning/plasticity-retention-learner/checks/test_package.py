"""The debugging bundle states its own time and the full bundle is unchanged."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from package import debug_brief, debug_config


def test_debug_brief_states_thirty_minutes_everywhere() -> None:
    """Every statement of the time changes and no 12-hour mention is left."""
    brief = debug_brief((ROOT / "instruction.md").read_text(), 30)
    assert "within **30 minutes**" in brief and "30-minute mark" in brief
    assert "12 hours" not in brief and "12-hour" not in brief


def test_debug_config_sets_the_agent_limit() -> None:
    """The agent limit becomes 1,800 seconds and the verifier limit stays."""
    config = debug_config((ROOT / "task.toml").read_text(), 30)
    assert "timeout_sec = 1800" in config and "timeout_sec = 28800" in config


def test_changed_wording_is_reported() -> None:
    """A brief without the expected time phrase is refused, not passed through."""
    with pytest.raises(ValueError, match="Expected exactly one"):
        debug_brief("Finish in twelve hours.", 30)

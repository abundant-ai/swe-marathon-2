"""Backend protocol for CUA explorers."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from runtime.schema import Criterion, SessionEvidence
from runtime.target import AppTarget


@runtime_checkable
class CuaExplorer(Protocol):
    """Stage-1 explorer that drives the UI for one session of criteria and records evidence."""

    name: str
    model: str
    system_prompt_sha256: str

    async def explore_session(
        self,
        target: AppTarget,
        session_id: str,
        criteria: list[Criterion],
        *,
        max_turns: int,
        artifacts_dir: Path,
        rubric_description: str = "",
        instruction_override: str | None = None,
    ) -> SessionEvidence: ...

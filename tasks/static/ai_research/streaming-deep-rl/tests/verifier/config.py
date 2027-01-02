"""Load and validate the private evaluation settings."""

from __future__ import annotations

import json
import os
from pathlib import Path

from verifier.contracts import Config, EvaluationError, TaskPlan


def family_of(name: str) -> str:
    """Return ``"discrete"`` or ``"continuous"`` for a task of the public pool."""
    from runner.tasks import make_task

    return make_task(name).action_spec.kind


def load_config(path: Path) -> Config:
    """Read ``private/eval.json`` and check that every task has a usable scale.

    Args:
        path: Location of the private settings file.

    Returns:
        The parsed settings.

    Raises:
        EvaluationError: The file is missing or malformed, or a task's ceiling
            is not above its floor.
    """
    try:
        raw = json.loads(path.read_text())
        tasks = tuple(
            TaskPlan(
                name=item["name"],
                family=item["family"],
                steps=int(item["steps"]),
                floor=float(item["floor"]),
                ceiling=float(item["ceiling"]),
                random=float(item["random"]),
                runs=int(item["runs"]) if item.get("runs") else None,
            )
            for item in raw["tasks"]
        )
        compatibility = raw["compatibility"]
        tasks += tuple(
            TaskPlan(
                name,
                family_of(name),
                int(compatibility["steps"]),
                0.0,
                1.0,
                0.0,
                scored=False,
            )
            for name in compatibility["tasks"]
        )
        config = Config(
            tasks=tasks,
            development=tuple(compatibility.get("development", compatibility["tasks"])),
            full_steps=int(compatibility["full_steps"]),
            seeds_per_task=int(raw["seeds_per_task"]),
            permute=bool(raw["presentation"].get("permute", True)),
            max_extra=int(raw["presentation"]["max_extra"]),
            scale_decades=float(raw["presentation"]["scale_decades"]),
            max_delay=int(raw["presentation"].get("max_delay", 0)),
            max_blank=float(raw["presentation"].get("max_blank", 0.0)),
            copy_cosine=float(raw["limits"]["copy_cosine"]),
            copy_share=float(raw["limits"]["copy_share"]),
            checkpoints=int(raw["limits"]["checkpoints"]),
            report_discount=float(raw["report_discount"]),
            jobs=int(raw.get("jobs") or os.cpu_count() or 1),
            export_timeout_sec=int(raw.get("export_timeout_sec", 900)),
            run_timeout_sec=int(raw["run_timeout_sec"]),
            salt=str(raw["salt"]) if raw.get("salt") else None,
        )
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise EvaluationError(f"cannot load evaluation settings: {error}") from error
    if not any(task.scored for task in config.tasks):
        raise EvaluationError("evaluation settings list no tasks")
    for task in config.tasks:
        if task.family not in ("continuous", "discrete"):
            raise EvaluationError(f"{task.name}: unknown family {task.family!r}")
        if not task.ceiling > task.floor:
            raise EvaluationError(
                f"{task.name}: ceiling {task.ceiling} is not above floor {task.floor}"
            )
    return config

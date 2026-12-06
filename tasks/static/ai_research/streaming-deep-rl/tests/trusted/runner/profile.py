"""The task pool and run lengths of this edition of the task."""

from __future__ import annotations

MUJOCO = ("InvertedPendulum", "InvertedDoublePendulum", "Hopper", "HalfCheetah", "Walker2d", "Ant")
MINATAR: tuple[str, ...] = ()
DEVELOPMENT = ("InvertedPendulum", "InvertedDoublePendulum", "Hopper")
MUJOCO_STEPS = 200_000
MINATAR_STEPS = 200_000

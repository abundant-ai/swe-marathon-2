"""The task pool and run lengths of this edition of the task."""

from __future__ import annotations

MUJOCO = (
    "InvertedPendulum",
    "InvertedDoublePendulum",
    "Hopper",
    "HalfCheetah",
    "Walker2d",
    "Ant",
    "Humanoid",
)
MINATAR: tuple[str, ...] = (
    "Breakout",
    "SpaceInvaders",
    "Asterix",
    "Freeway",
    "Seaquest",
)
DEVELOPMENT = (
    "InvertedPendulum",
    "InvertedDoublePendulum",
    "Hopper",
    "Breakout",
    "SpaceInvaders",
)
MUJOCO_STEPS = 200_000
MINATAR_STEPS = 200_000

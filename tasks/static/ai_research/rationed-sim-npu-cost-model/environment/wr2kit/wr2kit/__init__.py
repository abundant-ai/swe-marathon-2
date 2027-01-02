"""wr2kit: kernel IR, schedules, legality, the SBUF allocator and the lowering for the WR-2 NPU.

It does not estimate time: cycle counts come only from the simulator service (`simjob`).
"""

from .kernel import KernelError, lookup_row, normalise_kernel, placement, tensors
from .plan import Plan, iterate, lower, traffic, transfers
from .schedule import (
    REASONS,
    ScheduleError,
    canonical_text,
    kernel_streams,
    neighbours,
    normalise_schedule,
)


def check(kernel: dict, schedule: dict) -> tuple[dict, dict, Plan]:
    """Normalise a kernel and a schedule and lower them; raises KernelError or ScheduleError."""
    k = normalise_kernel(kernel)
    s = normalise_schedule(k, schedule)
    return k, s, lower(k, s)


__all__ = [
    "REASONS",
    "KernelError",
    "Plan",
    "ScheduleError",
    "canonical_text",
    "check",
    "iterate",
    "kernel_streams",
    "lookup_row",
    "lower",
    "neighbours",
    "normalise_kernel",
    "normalise_schedule",
    "placement",
    "tensors",
    "traffic",
    "transfers",
]

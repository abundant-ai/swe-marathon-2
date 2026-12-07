"""A task shape that is not in the public library, used for one hard-variant instance.

``cued_lever``: the first ``cue_steps`` observations show one of ``levers``
cues; the rest of a pre-phase of ``prephase`` steps shows a blank symbol and
pays Gaussian distractor rewards whatever the agent does. Then a lever room:
pulling lever ``j`` (semantic action ``j``) records it, any other action pulls
nothing. A waiting phase of ``delay`` steps with distractor rewards follows,
and its last step pays 1 if the pulled lever matches the cue.

It shares the public interface and stays within the public ranges (2 to 8
options, delays up to 2,000, distractor sigma up to 2) but differs from every
public family: a multi-way decision with an action-free pre-phase, a cue that
may be shown for several steps, and no movement.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from delay_lab.families.base import ExactQuantities, Family, State, StepResult, Twin

BLANK, LEVER, WAITING = range(3)  # cue k is symbol 3 + k; credit-twin symbols follow


@dataclass(frozen=True)
class CuedLever(Family):
    """Cue, blank pre-phase, lever room, delayed payoff.

    Attributes:
        levers: Number of levers and cues, 2 to 8.
        prephase: Steps before the lever room, at least ``cue_steps``.
        delay: Waiting steps after the pull, 1 or more; the payoff comes on the last.
        sigma: Standard deviation of the distractor rewards.
        cue_steps: How many first steps show the cue, 1 or more.
        twin_kind: ``none``, ``memory`` (the payoff is paid on the pull), or
            ``credit`` (the cue and the pulled lever are shown after they happen).
    """

    levers: int
    prephase: int
    delay: int
    sigma: float = 0.0
    cue_steps: int = 1
    twin_kind: Twin = "none"
    name = "cued_lever"

    def __post_init__(self) -> None:
        if not 2 <= self.levers <= 8 or self.delay < 1 or not 1 <= self.cue_steps <= self.prephase:
            raise ValueError("cued_lever needs 2-8 levers, delay >= 1, and 1 <= cue_steps <= prephase")

    @property
    def params(self) -> dict[str, Any]:
        return {"levers": self.levers, "prephase": self.prephase, "delay": self.delay, "sigma": self.sigma,
                "cue_steps": self.cue_steps, "twin_kind": self.twin_kind}

    @property
    def num_semantic_actions(self) -> int:
        return self.levers

    @property
    def wait_action(self) -> int:
        return self.levers

    @property
    def num_symbols(self) -> int:
        k = self.levers
        return 3 + k + 3 * k * (k + 1)

    @property
    def length(self) -> int:
        return self.prephase + 1 + self.delay

    def initial(self) -> tuple[np.ndarray, State]:
        k = self.levers
        state = {"t": np.zeros(k, np.int64), "cue": np.arange(k, dtype=np.int64), "pulled": np.full(k, -1, np.int64)}
        return np.full(k, 1.0 / k), state

    def step(self, state: State, actions: np.ndarray) -> StepResult:
        t, cue, pulled = state["t"], state["cue"], state["pulled"]
        at_lever = t == self.prephase
        new_pulled = np.where(at_lever, np.where(actions < self.levers, actions, -1), pulled)
        hit = (new_pulled == cue).astype(np.float64)
        last = t == self.length - 1
        mean = np.where(at_lever & (self.twin_kind == "memory"), hit, 0.0)
        mean = mean + np.where(last & (self.twin_kind != "memory"), hit, 0.0)
        std = np.where(at_lever, 0.0, self.sigma)
        return StepResult({"t": t + 1, "cue": cue, "pulled": new_pulled}, mean, std, last)

    def symbols(self, state: State) -> np.ndarray:
        t, cue, pulled = state["t"], state["cue"], state["pulled"]
        k = self.levers
        base = np.where(t < self.cue_steps, 3 + cue,
                        np.where(t < self.prephase, BLANK, np.where(t == self.prephase, LEVER, WAITING)))
        if self.twin_kind != "credit":
            return base.astype(np.int64)
        phase = np.where(t < self.prephase, 0, np.where(t == self.prephase, 1, 2))
        shown = 3 + k + (phase * k + cue) * (k + 1) + (pulled + 1)
        return np.where(t < self.cue_steps, base, shown).astype(np.int64)

    def decision(self, state: State) -> np.ndarray:
        return state["t"] == self.prephase

    def decision_options(self) -> tuple[int, ...]:
        return tuple(range(self.levers))

    def correct_option(self, state: State) -> np.ndarray:
        return state["cue"].copy()

    def cue(self, state: State) -> np.ndarray:
        return state["cue"].copy()

    def exact(self) -> ExactQuantities:
        credit_twin, memory_twin = self.twin_kind == "credit", self.twin_kind == "memory"
        if credit_twin:
            memory = policy_memory = 1
        else:
            # The decision needs the cue: at the lever room it was last shown prephase - cue_steps + 1 steps ago.
            policy_memory = self.prephase - self.cue_steps + 2
            # Without a twin the payoff's value needs the cue until the last waiting step.
            memory = policy_memory if memory_twin else self.length - self.cue_steps + 1
        credit = 1 if memory_twin else self.delay + 1
        return ExactQuantities(1.0, 1.0 / self.levers, memory, policy_memory, credit, 1.0, self.length,
                               self.length)

    def twin(self, kind: Twin) -> Family:
        return replace(self, twin_kind=kind)


HELDOUT_FAMILIES: dict[str, type[Family]] = {"cued_lever": CuedLever}

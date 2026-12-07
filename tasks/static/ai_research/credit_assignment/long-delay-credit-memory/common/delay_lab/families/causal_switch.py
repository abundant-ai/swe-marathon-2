"""Causal switch: one of several early switches changes a payoff that arrives after a delay.

Step 0 is the switch room; switch ``j`` is semantic action ``j``. Only the
instance's causal switch changes the payoff. A delay of ``D`` steps follows,
with ``D`` fixed or drawn uniformly per episode from ``[delay_min,
delay_max]``. Every delay step pays a Gaussian reward with mean 0 and standard
deviation ``sigma``, whatever the action. If the causal switch was pressed,
the payoff of 1 is paid on the last step, or split into ``payments`` equal
parts paid on the last step and on earlier steps spaced ``gap`` apart, where
``gap = max(1, delay_min // (4 * payments))``. Observations during the delay
do not show which switch was pressed.

Semantic actions: 0 .. switches-1 press a switch; ``switches`` waits.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from delay_lab.families.base import ExactQuantities, Family, State, StepResult, Twin

SWITCH_ROOM, WAITING = range(2)


@dataclass(frozen=True)
class CausalSwitch(Family):
    """Delayed payoff from one of several early switches.

    Attributes:
        switches: Number of switches K, 2 to 8.
        delay_min: Shortest delay, 1 or more.
        delay_max: Longest delay; equal to ``delay_min`` for a fixed delay.
        sigma: Standard deviation of each delay-step reward.
        payments: Number of equal payments the payoff is split into.
        causal: Index of the switch that matters.
        twin_kind: ``none``, ``memory`` (the payoff is paid on pressing the causal
            switch), or ``credit`` (the pressed switch is shown during the delay).
    """

    switches: int
    delay_min: int
    delay_max: int
    sigma: float = 0.0
    payments: int = 1
    causal: int = 0
    twin_kind: Twin = "none"
    name = "causal_switch"

    def __post_init__(self) -> None:
        if not 2 <= self.switches <= 8 or not 0 <= self.causal < self.switches:
            raise ValueError("causal_switch needs 2 to 8 switches and a valid causal index")
        if self.delay_min < 1 or self.delay_max < self.delay_min or self.payments < 1 or self.sigma < 0:
            raise ValueError("causal_switch needs 1 <= delay_min <= delay_max, payments >= 1, sigma >= 0")
        if (self.payments - 1) * self.gap >= self.delay_min:
            raise ValueError("too many payments for the shortest delay")

    @property
    def params(self) -> dict[str, Any]:
        return {"switches": self.switches, "delay_min": self.delay_min, "delay_max": self.delay_max,
                "sigma": self.sigma, "payments": self.payments, "causal": self.causal, "twin_kind": self.twin_kind}

    @property
    def gap(self) -> int:
        """Steps between successive payments."""
        return max(1, self.delay_min // (4 * self.payments))

    @property
    def num_semantic_actions(self) -> int:
        return self.switches

    @property
    def wait_action(self) -> int:
        return self.switches

    @property
    def num_symbols(self) -> int:
        return 3 + self.switches

    def initial(self) -> tuple[np.ndarray, State]:
        delays = np.arange(self.delay_min, self.delay_max + 1, dtype=np.int64)
        n = len(delays)
        state = {"t": np.zeros(n, np.int64), "delay": delays, "pressed": np.full(n, -1, np.int64)}
        return np.full(n, 1.0 / n), state

    def step(self, state: State, actions: np.ndarray) -> StepResult:
        t, delay, pressed = state["t"], state["delay"], state["pressed"]
        at_room = t == 0
        new_pressed = np.where(at_room, np.where(actions < self.switches, actions, -1), pressed)
        hit = new_pressed == self.causal
        memory_twin = self.twin_kind == "memory"
        to_end = delay - t  # steps left after this one, on delay steps
        payment = (~at_room) & (to_end >= 0) & (to_end % self.gap == 0) & (to_end // self.gap < self.payments)
        mean = np.where(at_room & hit & memory_twin, 1.0, 0.0)
        mean = mean + np.where(payment & hit & (not memory_twin), 1.0 / self.payments, 0.0)
        std = np.where(at_room, 0.0, self.sigma)
        return StepResult({"t": t + 1, "delay": delay, "pressed": new_pressed}, mean, std, t >= delay)

    def symbols(self, state: State) -> np.ndarray:
        t = state["t"]
        if self.twin_kind == "credit":
            waiting = 2 + np.where(state["pressed"] < 0, self.switches, state["pressed"])
        else:
            waiting = np.full_like(t, WAITING)
        return np.where(t == 0, SWITCH_ROOM, waiting).astype(np.int64)

    def decision(self, state: State) -> np.ndarray:
        return state["t"] == 0

    def decision_options(self) -> tuple[int, ...]:
        return tuple(range(self.switches))

    def correct_option(self, state: State) -> np.ndarray:
        return np.full(len(state["t"]), self.causal, np.int64)

    def cue(self, state: State) -> np.ndarray:
        return np.full(len(state["t"]), -1, np.int64)

    def exact(self) -> ExactQuantities:
        if self.twin_kind == "memory":
            memory = 1
        elif self.twin_kind == "credit":
            # With split payments the value depends on how many are left, so the window must count steps.
            memory = self.delay_max if self.payments > 1 else 1
        else:
            memory = self.delay_max + 1
        first_payment = self.delay_min - (self.payments - 1) * self.gap
        credit = 1 if self.twin_kind == "memory" else first_payment + 1
        return ExactQuantities(1.0, 1.0 / self.switches, memory, 1, credit, 1.0, 1 + self.delay_max,
                               1 + self.delay_max)

    def twin(self, kind: Twin) -> Family:
        return replace(self, twin_kind=kind)

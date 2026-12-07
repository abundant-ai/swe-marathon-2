"""T-maze families: passive, active, and delayed.

All three share one geometry. Cell 0 shows the cue (up or down). The agent
walks east along a corridor to the junction at cell ``J`` and turns north or
south there. With an arm of length ``c`` > 1 the turn leads into an arm that
the agent walks for ``c - 1`` more steps, one cell per step whatever it does,
with Gaussian distractor rewards; the outcome (1 for the turn the cue pointed
to, 0 for the other) is paid on the last arm step. With ``c`` = 1 it is paid
on the turn itself.

Before the turn, every action other than moving east (and, at the junction,
other than turning) costs ``1 / T`` where ``T`` is the optimal episode length;
in the active T-maze this shaping can be switched off. Episodes time out after
exactly ``T`` steps, so an agent that wastes a step cannot reach the outcome.

Semantic actions: 0 east, 1 west, 2 north, 3 south, 4 wait.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from delay_lab.families.base import ExactQuantities, Family, State, StepResult, Twin

EAST, WEST, NORTH, SOUTH, WAIT = range(5)
# Base observation symbols.
CUE0, CUE1, CORRIDOR, JUNCTION, ARM, ARM_GOOD, ARM_BAD, JCUE0, JCUE1 = range(9)
NUM_BASE = 9


@dataclass(frozen=True)
class _Geometry:
    """Resolved layout shared by the three T-maze families.

    Attributes:
        junction: Index ``J`` of the junction cell; cell 0 shows the cue.
        start: Cell where episodes start (0, or 1 in the active T-maze).
        arm: Credit length of the turn, ``c``: the outcome comes ``c - 1``
            steps after it.
        shaping: Whether wasted steps before the turn are penalized.
        marked: Whether the arm the cue points to looks different.
        sigma: Standard deviation of the arm's distractor rewards.
        twin: ``none``, ``memory`` (outcome paid on the turn), or ``credit``
            (cue and turn shown in every later observation).
    """

    junction: int
    start: int
    arm: int
    shaping: bool
    marked: bool
    sigma: float
    twin: Twin

    @property
    def optimal_length(self) -> int:
        """Steps of an optimal episode: step back to the cue if needed, walk east, turn, walk the arm."""
        return self.start + self.junction + 1 + (self.arm - 1)

    @property
    def penalty(self) -> float:
        """Cost of one wasted step before the turn."""
        return 1.0 / self.optimal_length if self.shaping else 0.0


def _initial(geo: _Geometry) -> tuple[np.ndarray, State]:
    """Two equally likely cues, starting at the geometry's start cell."""
    n = 2
    state = {"t": np.zeros(n, np.int64), "x": np.full(n, geo.start, np.int64), "cue": np.arange(n, dtype=np.int64),
             "side": np.full(n, -1, np.int64), "y": np.zeros(n, np.int64), "seen": np.zeros(n, np.int64)}
    state["seen"] = (state["x"] == 0).astype(np.int64)
    return np.full(n, 0.5), state


def _step(geo: _Geometry, state: State, actions: np.ndarray) -> StepResult:
    """Batched T-maze transition; see the module docstring for the rules."""
    x, cue, side, y, t = state["x"], state["cue"], state["side"], state["y"], state["t"]
    in_arm = y > 0
    at_junction = (~in_arm) & (x == geo.junction)
    turn = at_junction & ((actions == NORTH) | (actions == SOUTH))
    east = (~in_arm) & (actions == EAST) & (x < geo.junction)
    west = (~in_arm) & (actions == WEST) & (x > 0)
    wasted = (~in_arm) & ~turn & ~east
    new_side = np.where(turn, (actions == SOUTH).astype(np.int64), side)
    correct = (new_side == cue).astype(np.float64)
    new_x = x + east.astype(np.int64) - west.astype(np.int64)
    new_y = np.where(in_arm, y + 1, np.where(turn & (geo.arm > 1), 1, 0))
    paid_on_turn = turn & ((geo.arm == 1) | (geo.twin == "memory"))
    last_arm = in_arm & (y == geo.arm - 1)
    mean = np.where(wasted, -geo.penalty, 0.0)
    mean = mean + np.where(paid_on_turn, correct, 0.0)
    mean = mean + np.where(last_arm & (geo.twin != "memory"), correct, 0.0)
    std = np.where(in_arm, geo.sigma, 0.0)
    terminal = (turn & (geo.arm == 1)) | last_arm | (t + 1 >= geo.optimal_length)
    seen = state["seen"] | (new_x == 0).astype(np.int64)
    nxt = {"t": t + 1, "x": new_x, "cue": cue, "side": new_side, "y": new_y, "seen": seen}
    return StepResult(nxt, mean, std, terminal)


def _symbols(geo: _Geometry, state: State) -> np.ndarray:
    """Observation symbols, extended with cue and turn in the credit twin."""
    x, cue, side, y = state["x"], state["cue"], state["side"], state["y"]
    corridor = np.where(x == 0, np.where(geo.junction == 0, JCUE0, CUE0) + cue,
                        np.where(x == geo.junction, JUNCTION, CORRIDOR))
    good = side == cue
    arm = np.where(geo.marked, np.where(good, ARM_GOOD, ARM_BAD), ARM)
    base = np.where(y > 0, arm, corridor)
    if geo.twin != "credit":
        return base.astype(np.int64)
    # Credit twin: the cue (once seen) and the turn (once made) appear in every observation.
    known_cue = np.where(state["seen"] > 0, cue, -1)
    variant = 1 + (known_cue + 1) * 3 + (side + 1)
    return (base + NUM_BASE * variant).astype(np.int64)


class _TMazeFamily(Family):
    """Shared behavior of the T-maze families; subclasses supply ``geometry``."""

    @property
    def geometry(self) -> _Geometry:
        raise NotImplementedError

    @property
    def num_semantic_actions(self) -> int:
        return 4

    @property
    def wait_action(self) -> int:
        return WAIT

    @property
    def num_symbols(self) -> int:
        return NUM_BASE * 10

    def initial(self) -> tuple[np.ndarray, State]:
        return _initial(self.geometry)

    def step(self, state: State, actions: np.ndarray) -> StepResult:
        return _step(self.geometry, state, actions)

    def symbols(self, state: State) -> np.ndarray:
        return _symbols(self.geometry, state)

    def decision(self, state: State) -> np.ndarray:
        return (state["y"] == 0) & (state["x"] == self.geometry.junction)

    def decision_options(self) -> tuple[int, ...]:
        return (NORTH, SOUTH)

    def correct_option(self, state: State) -> np.ndarray:
        return np.where(state["cue"] == 0, NORTH, SOUTH)

    def cue(self, state: State) -> np.ndarray:
        return state["cue"]


@dataclass(frozen=True)
class PassiveTMaze(_TMazeFamily):
    """Ni et al.'s passive T-maze: the cue is shown at the start, the turn is paid at once.

    Attributes:
        length: Corridor length L (the junction is L cells east of the cue), 1 or more.
        twin: ``none`` or ``credit``; the memory twin is the instance itself.
    """

    length: int
    twin_kind: Twin = "none"
    name = "passive_tmaze"

    def __post_init__(self) -> None:
        if self.length < 1:
            raise ValueError("passive_tmaze needs length >= 1")

    @property
    def params(self) -> dict[str, Any]:
        return {"length": self.length, "twin_kind": self.twin_kind}

    @property
    def geometry(self) -> _Geometry:
        return _Geometry(self.length, 0, 1, True, False, 0.0, self.twin_kind)

    def exact(self) -> ExactQuantities:
        geo = self.geometry
        memory = 1 if self.twin_kind == "credit" else self.length + 1
        return ExactQuantities(1.0, 0.5, memory, memory, 1, 1.0, geo.optimal_length, geo.optimal_length)

    def twin(self, kind: Twin) -> Family:
        return self if kind in ("none", "memory") else replace(self, twin_kind="credit")


@dataclass(frozen=True)
class ActiveTMaze(_TMazeFamily):
    """Ni et al.'s active T-maze: the agent starts one cell east of the cue and must step back to read it.

    Attributes:
        length: Corridor length L (junction L cells east of the cue cell), 2 or more.
        shaping: Whether each wasted step, including the step back, costs 1 / T.
        twin_kind: ``none`` or ``credit``. The memory twin is a passive T-maze.
    """

    length: int
    shaping: bool = True
    twin_kind: Twin = "none"
    name = "active_tmaze"

    def __post_init__(self) -> None:
        if self.length < 2:
            raise ValueError("active_tmaze needs length >= 2")

    @property
    def params(self) -> dict[str, Any]:
        return {"length": self.length, "shaping": self.shaping, "twin_kind": self.twin_kind}

    @property
    def geometry(self) -> _Geometry:
        return _Geometry(self.length, 1, 1, self.shaping, False, 0.0, self.twin_kind)

    def exact(self) -> ExactQuantities:
        geo = self.geometry
        memory = 1 if self.twin_kind == "credit" else self.length + 1
        return ExactQuantities(1.0 - geo.penalty, 0.5, memory, memory, self.length + 2, 1.0, geo.optimal_length,
                               geo.optimal_length)

    def twin(self, kind: Twin) -> Family:
        if kind == "memory":
            return PassiveTMaze(self.length)  # same memory length, the decision is paid at once
        return self if kind == "none" else replace(self, twin_kind="credit")


@dataclass(frozen=True)
class DelayedTMaze(_TMazeFamily):
    """A T-maze whose memory length and credit length are set separately.

    Attributes:
        memory: m, the number of steps from the cue to the turn, counting both
            (m = 1 shows the cue at the junction).
        credit: c, the credit-assignment length of the turn (c = 1 pays at once).
        marked_arms: Whether the arm the cue points to looks different from the other.
        sigma: Standard deviation of the distractor reward on each arm step.
        twin_kind: ``none``, ``memory``, or ``credit``.
    """

    memory: int
    credit: int
    marked_arms: bool = False
    sigma: float = 0.0
    twin_kind: Twin = "none"
    name = "delayed_tmaze"

    def __post_init__(self) -> None:
        if self.memory < 1 or self.credit < 1 or self.sigma < 0:
            raise ValueError("delayed_tmaze needs memory >= 1, credit >= 1, sigma >= 0")

    @property
    def params(self) -> dict[str, Any]:
        return {"memory": self.memory, "credit": self.credit, "marked_arms": self.marked_arms, "sigma": self.sigma,
                "twin_kind": self.twin_kind}

    @property
    def geometry(self) -> _Geometry:
        return _Geometry(self.memory - 1, 0, self.credit, True, self.marked_arms, self.sigma, self.twin_kind)

    def exact(self) -> ExactQuantities:
        geo = self.geometry
        if self.twin_kind == "credit":
            memory = policy_memory = 1
        else:
            policy_memory = self.memory
            arm_needs_cue = self.credit > 1 and not self.marked_arms and self.twin_kind == "none"
            memory = self.memory + self.credit - 1 if arm_needs_cue else self.memory
        credit = 1 if self.twin_kind == "memory" else self.credit
        return ExactQuantities(1.0, 0.5, memory, policy_memory, credit, 1.0, geo.optimal_length, geo.optimal_length)

    def twin(self, kind: Twin) -> Family:
        return replace(self, twin_kind=kind)

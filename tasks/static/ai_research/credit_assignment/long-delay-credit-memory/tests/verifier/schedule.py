"""Run the instance set in waves: seeds stop early once a median is decided, rows stop after two unsolved rungs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from verifier.contracts import RunOutcome
from verifier.ladder import Ladder, Row, derive
from verifier.runner import RunRequest, solved


@dataclass
class Trial:
    """Up to ``seeds`` runs of one instance, stopping once the median is decided."""

    instance_id: str
    seeds: list[int]
    threshold: float
    outcomes: list[RunOutcome] = field(default_factory=list)

    def decided(self) -> bool:
        n, k = len(self.outcomes), len(self.seeds)
        if n == k:
            return True
        need = k // 2 + 1  # runs at or above the threshold for a solved median
        good = sum(o.ok and o.normalized_return >= self.threshold for o in self.outcomes)
        bad = n - good
        return good >= need or bad >= need

    def next_seeds(self) -> list[int]:
        """Seeds to run now: enough to possibly decide the median."""
        if self.decided():
            return []
        k = len(self.seeds)
        need = k // 2 + 1
        start = len(self.outcomes)
        wanted = max(need - start, 1) if start < need else 1
        return self.seeds[start:start + wanted]

    @property
    def solved(self) -> bool:
        return solved(self.outcomes, self.threshold)


@dataclass
class RowState:
    row: Row
    trials: dict[int, Trial] = field(default_factory=dict)
    failures_in_a_row: int = 0
    stopped: bool = False

    def current(self) -> tuple[int, str] | None:
        if self.stopped:
            return None
        for rung, instance_id in self.row.rungs:
            trial = self.trials.get(rung)
            if trial is None or not trial.decided():
                return rung, instance_id
        return None

    def results(self) -> list[tuple[int, bool]]:
        return [(rung, rung in self.trials and self.trials[rung].decided() and self.trials[rung].solved)
                for rung, _ in self.row.rungs]


def run_ladder(ladder: Ladder, run_many: Callable[[list[RunRequest]], list[RunOutcome]], seeds: list[int],
               threshold: float, rows: list[Row], singles: list[str],
               progress: Callable[[str], None] = print) -> tuple[dict[str, RowState], dict[str, Trial]]:
    """Evaluate ``rows`` and the single instances ``singles`` to completion."""
    states = {row.name: RowState(row) for row in rows}
    single = {i: Trial(i, seeds, threshold) for i in singles}
    wave = 0
    while True:
        pending: list[tuple[Trial, RunRequest]] = []
        for state in states.values():
            current = state.current()
            if current is None:
                continue
            rung, instance_id = current
            trial = state.trials.setdefault(rung, Trial(instance_id, seeds, threshold))
            pending += [(trial, _request(ladder, instance_id, s)) for s in trial.next_seeds()]
        for trial in single.values():
            pending += [(trial, _request(ladder, trial.instance_id, s)) for s in trial.next_seeds()]
        if not pending:
            break
        wave += 1
        progress(f"wave {wave}: {len(pending)} runs")
        outcomes = run_many([request for _, request in pending])
        for (trial, _), outcome in zip(pending, outcomes):
            trial.outcomes.append(outcome)
        for state in states.values():
            for rung, _ in state.row.rungs:
                trial = state.trials.get(rung)
                if trial is None or not trial.decided() or getattr(trial, "_counted", False):
                    continue
                trial._counted = True  # type: ignore[attr-defined]
                state.failures_in_a_row = 0 if trial.solved else state.failures_in_a_row + 1
                if state.failures_in_a_row >= 2:
                    state.stopped = True
    return states, single


def _request(ladder: Ladder, instance_id: str, seed: int, purpose: str = "score") -> RunRequest:
    if ":" in instance_id:
        base, kind = instance_id.split(":", 1)
        _, inst = ladder.twin(base, kind)
    else:
        inst = ladder.instance(instance_id)
    return RunRequest(instance_id, inst, seed, derive(ladder.salt, "env", instance_id, seed),
                      derive(ladder.salt, "eval", instance_id, seed), purpose)


def request(ladder: Ladder, instance_id: str, seed: int, purpose: str = "score") -> RunRequest:
    """A run request for an instance (or ``id:memory`` / ``id:credit`` twin) and seed."""
    return _request(ladder, instance_id, seed, purpose)

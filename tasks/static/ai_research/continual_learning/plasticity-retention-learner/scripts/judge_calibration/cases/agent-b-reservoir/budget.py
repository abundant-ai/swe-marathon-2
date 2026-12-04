"""Spending the stream's time allowance on gradient steps.

Only ``observe`` is timed, and the tiny network is far cheaper per batch than
the allowance implies, so the learner takes several gradient steps per
mini-batch.  How many is decided here: the allowance is spread over an
assumed number of batches, the measured cost of one step turns that into a
step count, and a hard guard drops back to a single step if the stream turns
out to be far longer than assumed.
"""

from __future__ import annotations

from dataclasses import dataclass

from plasticity_retention_learner.config import LearnerConfig


@dataclass
class StepBudget:
    """Chooses how many gradient steps each observe() call may take.

    Attributes:
        limit_seconds: The stream's whole observe allowance.
        target_seconds: The part of it the learner is willing to spend.
        assumed_batches: Prior on the length of the stream in batches.
        elapsed: Seconds spent in observe() so far.
        batches: Mini-batches observed so far.
        step_seconds: Running average cost of one gradient step.
    """

    limit_seconds: float
    target_seconds: float
    assumed_batches: int
    elapsed: float = 0.0
    batches: int = 0
    step_seconds: float = 0.0

    @classmethod
    def from_config(cls, config: LearnerConfig, limit_seconds: float) -> "StepBudget":
        """Create a budget from a learner configuration and a time limit."""
        return cls(
            limit_seconds=float(limit_seconds),
            target_seconds=float(config.time_fraction) * float(limit_seconds),
            assumed_batches=int(config.assumed_batches),
        )

    def steps_for(self, config: LearnerConfig, fallback: int) -> int:
        """Return how many steps the next observe() call may take.

        Args:
            config: The learner's hyper-parameters.
            fallback: Step count used before any step has been timed.

        Returns:
            A step count between one and ``config.steps_per_batch_max``.
        """
        ceiling = max(1, config.steps_per_batch_max)
        if not config.adaptive:
            return max(1, min(ceiling, fallback))
        if self.step_seconds <= 0.0:
            return max(1, min(ceiling, fallback))
        if self.elapsed >= 0.85 * self.limit_seconds:
            return 1
        remaining = self.target_seconds - self.elapsed
        remaining_batches = max(1, self.assumed_batches - self.batches)
        if remaining <= 0.0:
            return 1
        budget = remaining / remaining_batches
        return max(1, min(ceiling, int(budget / self.step_seconds)))

    def report(self, seconds: float, steps: int, smoothed: float = 0.1) -> None:
        """Fold one observe() call into the running averages.

        Args:
            seconds: Wall-clock seconds the call took.
            steps: Gradient steps the call took.
            smoothed: Weight of the newest measurement.
        """
        self.batches += 1
        self.elapsed += seconds
        if steps > 0:
            observed = seconds / steps
            if self.step_seconds <= 0.0:
                self.step_seconds = observed
            else:
                self.step_seconds = (
                    1.0 - smoothed
                ) * self.step_seconds + smoothed * observed

    def state_dict(self) -> dict:
        """Return the budget's state for a checkpoint."""
        return {
            "elapsed": float(self.elapsed),
            "batches": int(self.batches),
            "step_seconds": float(self.step_seconds),
        }

    def load_state_dict(self, saved: dict) -> None:
        """Restore the budget from a checkpoint entry.

        Args:
            saved: A dict written by :meth:`state_dict`.
        """
        self.elapsed = float(saved["elapsed"])
        self.batches = int(saved["batches"])
        self.step_seconds = float(saved["step_seconds"])

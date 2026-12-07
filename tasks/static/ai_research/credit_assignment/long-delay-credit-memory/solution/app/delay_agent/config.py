"""The agent's single configuration, used for every instance."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentConfig:
    """Fixed settings of the event-memory planner.

    Attributes:
        max_events: Number of events per episode the memory records; later
            symbol changes are treated as ordinary steps.
        optimism_visits: At an event state, an action tried fewer times than
            this is taken before any other.
        explore_fraction: Fraction of the episode budget spent in the
            exploration phase.
        event_epsilon: Probability of a uniformly random action at an event
            state during the exploration phase.
        run_epsilon: Probability, drawn per episode and per symbol, that a
            copy repeats one random action at every ordinary step showing that
            symbol, during the exploration phase.
        z_thresholds: How many standard errors a group's mean must differ
            from its prediction before it replaces it, for the symbol mean, the action effect,
            the elapsed-steps effect, each memory level, the memory x steps
            interaction, the memory x action interaction, and the finest cell
            (see ``rewards``).
        min_cell_count: Fewest samples a cell needs to replace its parent.
        prior_weight: Pseudo-samples of the parent's variance mixed into a
            cell's variance.
        rebuild_episodes: Finished-episode counts at which the model is
            rebuilt; after the last one, it is rebuilt every
            ``rebuild_every`` episodes and once at the end.
        rebuild_every: Rebuild period after the scheduled counts.
        tie_tolerance: Relative tolerance under which two action values tie.
    """

    max_events: int = 8
    optimism_visits: int = 3
    explore_fraction: float = 0.6
    event_epsilon: float = 0.5
    run_epsilon: float = 0.25
    z_thresholds: tuple[float, ...] = (4.5, 4.5, 5.0, 4.5, 5.5, 4.5, 5.5)
    min_cell_count: int = 3
    prior_weight: float = 2.0
    rebuild_episodes: tuple[int, ...] = (64, 128, 256, 384, 512, 768, 1024)
    rebuild_every: int = 256
    tie_tolerance: float = 1e-6


CONFIG = AgentConfig()

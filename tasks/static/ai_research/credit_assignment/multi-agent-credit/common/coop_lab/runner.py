"""Run a learner on an instance and measure it against the exact quantities.

Typical use in an experiment::

    from coop_lab.instances import public_instance
    from coop_lab.runner import make_probes, run_evaluation

    inst = public_instance("relay-short")
    probes = make_probes(inst, seed=0)
    curve = run_evaluation(my_factory(inst.spec, "evaluation"), inst, steps=50_000,
                           checkpoints=(10_000, 50_000), probes=probes, seed=1)

Errors follow the package README: relative credit error
Σ (ĉ − c)² / Σ c² over the probe steps, separately for Shapley and
counterfactual credit, and relative value error ‖V̂ − V^π‖ / ‖V^π‖. Probe
steps are short windows cut from behavior episodes, so they follow d_μ; the
last joint action of each window is replaced, agent by agent with
probability ``probe_fraction``, by a uniformly random action.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from coop_lab import exact
from coop_lab.instances import Materialized
from coop_lab.policies import epsilon_soft, uniform_policy
from coop_lab.sampling import Trajectory, sample_trajectories, to_episode
from coop_lab.types import Episode, TeamLearner

BATCH_SIZE = 32


@dataclass(frozen=True)
class ProbeSet:
    """Windows for measuring credit and value error, with their exact values.

    Attributes:
        episodes: The windows as episodes (evaluation mode, target included).
        rows: ``(n, 2)`` (window, row) of every probe step.
        truth: Exact values and credit at every probe step, in ``rows`` order.
    """

    episodes: tuple[Episode, ...]
    rows: np.ndarray
    truth: exact.StepTruth


def cut_windows(trajectories: Sequence[Trajectory], count: int, length: int, num_actions: int,
                probe_fraction: float, rng: np.random.Generator) -> list[Trajectory]:
    """Cut ``count`` windows of at most ``length`` transitions and replace each one's last action.

    Windows start at uniformly random steps of uniformly random trajectories.
    The replaced action does not change the window's states or rewards; a
    credit row depends only on the window up to its own action.
    """
    out = []
    for _ in range(count):
        traj = trajectories[rng.integers(len(trajectories))]
        T = len(traj.actions)
        size = min(length, T)
        start = int(rng.integers(T - size + 1))
        actions = traj.actions[start:start + size].copy()
        swap = rng.random(actions.shape[1]) < probe_fraction
        actions[-1, swap] = rng.integers(num_actions, size=int(swap.sum()))
        discounts = traj.discounts[start:start + size].copy()
        out.append(Trajectory(states=traj.states[start:start + size + 1].copy(), actions=actions,
                              rewards=traj.rewards[start:start + size].copy(), discounts=discounts))
    return out


def make_probes(inst: Materialized, seed: int, windows: int = 256, length: int = 8, probe_fraction: float = 0.5,
                target_values: np.ndarray | None = None) -> ProbeSet:
    """Build probe windows from fresh behavior episodes and compute their exact credit.

    Args:
        inst: The instance (evaluation mode: its target and behavior tables are used).
        seed: Seed of the episodes, windows, and probe actions.
        windows: Number of windows.
        length: Transitions per window.
        probe_fraction: Per-agent probability of replacing the last action.
        target_values: V^π of the target, if already computed.

    Returns:
        The probe set.
    """
    rng = np.random.default_rng(seed)
    game = inst.game
    trajectories: list[Trajectory] = []
    while sum(len(t.actions) for t in trajectories) < 4 * windows:
        trajectories += sample_trajectories(game, inst.behavior, BATCH_SIZE, rng)
    cut = cut_windows(trajectories, windows, length, game.num_actions, probe_fraction, rng)
    episodes = tuple(to_episode(t, game, inst.features, inst.behavior, inst.target, inst.instance.delivery)
                     for t in cut)
    rows = np.array([(w, r) for w, t in enumerate(cut) for r in range(len(t.actions))], dtype=np.int64)
    states = np.array([cut[w].states[r] for w, r in rows])
    actions = np.array([cut[w].actions[r] for w, r in rows])
    probs = exact.policy_probs(game, inst.target)
    V = exact.evaluate_policy(game, probs) if target_values is None else target_values
    return ProbeSet(episodes, rows, exact.step_truth(game, V, probs, states, actions))


def measure(learner: TeamLearner, probes: ProbeSet) -> dict[str, float]:
    """Relative Shapley, counterfactual, and value errors of a learner on the probes."""
    shapley, counterfactual, values = [], [], []
    for episode in probes.episodes:
        shapley.append(np.asarray(learner.credit(episode, "shapley"), dtype=np.float64))
        counterfactual.append(np.asarray(learner.credit(episode, "counterfactual"), dtype=np.float64))
        values.append(np.asarray(learner.values(episode), dtype=np.float64)[:-1])
    def gather(parts: list[np.ndarray]) -> np.ndarray:
        return np.concatenate([p.reshape(len(e.actions), -1) for p, e in zip(parts, probes.episodes, strict=True)])
    try:
        return {"shapley_error": exact.relative_credit_error(gather(shapley), probes.truth.shapley),
                "counterfactual_error": exact.relative_credit_error(gather(counterfactual),
                                                                     probes.truth.counterfactual),
                "value_error": exact.relative_value_error(gather(values).ravel(), probes.truth.values)}
    except ValueError:
        return {"shapley_error": float("inf"), "counterfactual_error": float("inf"), "value_error": float("inf")}


def run_evaluation(learner: TeamLearner, inst: Materialized, steps: int, checkpoints: Sequence[int],
                   probes: ProbeSet, seed: int) -> list[dict[str, float]]:
    """Train on behavior batches and measure at each checkpoint.

    Batches of 32 episodes are generated until at least ``steps`` transitions
    have been used; a checkpoint is measured after the first batch that
    reaches it.

    Returns:
        One record per checkpoint: ``steps`` used so far and the three errors.
    """
    rng = np.random.default_rng(seed)
    game, out, used = inst.game, [], 0
    pending = sorted(checkpoints)
    while pending:
        batch = sample_trajectories(game, inst.behavior, BATCH_SIZE, rng)
        learner.update([to_episode(t, game, inst.features, inst.behavior, inst.target, inst.instance.delivery)
                        for t in batch])
        used += sum(len(t.actions) for t in batch)
        while pending and used >= pending[0]:
            out.append({"steps": used, **measure(learner, probes)})
            pending.pop(0)
        if used >= steps and not pending:
            break
    return out


def policy_table(policy: Callable[[np.ndarray], np.ndarray], inst: Materialized) -> np.ndarray:
    """A decentralized policy as an ``(N, O, A)`` table, one ``policy`` call per observation id."""
    obs = inst.features.observations  # (N, O, d_o)
    rows = [np.asarray(policy(obs[:, o, :]), dtype=np.float64) for o in range(obs.shape[1])]
    return np.stack(rows, axis=1)


def team_return(inst: Materialized, table: np.ndarray) -> float:
    """Exact expected discounted team return of a decentralized policy table."""
    V = exact.evaluate_policy(inst.game, exact.policy_probs(inst.game, table))
    return exact.start_value(inst.game, V)


def run_control(learner: TeamLearner, inst: Materialized, steps: int, checkpoints: Sequence[int], seed: int,
                optimal: float | None = None) -> list[dict[str, float]]:
    """Train in control mode and report the exact team return at each checkpoint.

    Behavior is the ε-soft version of the learner's current policy, with the
    instance's per-agent ε. ``normalized`` is 0 for the uniform policy and 1
    for the optimal team return (computed when not given).
    """
    rng = np.random.default_rng(seed)
    game = inst.game
    best = exact.start_value(game, exact.optimal_values(game)) if optimal is None else optimal
    uniform = team_return(inst, uniform_policy(game))
    out, used, pending = [], 0, sorted(checkpoints)
    while pending:
        behavior = epsilon_soft(policy_table(learner.policy, inst), inst.epsilon)
        batch = sample_trajectories(game, behavior, BATCH_SIZE, rng)
        learner.update([to_episode(t, game, inst.features, behavior, None, inst.instance.delivery) for t in batch])
        used += sum(len(t.actions) for t in batch)
        while pending and used >= pending[0]:
            value = team_return(inst, policy_table(learner.policy, inst))
            out.append({"steps": used, "return": value, "optimal": best,
                        "normalized": (value - uniform) / max(best - uniform, 1e-12)})
            pending.pop(0)
    return out

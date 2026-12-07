"""Train the submitted learner on a case and measure it against exact quantities.

The verifier simulates every episode itself with ``coop_lab``; the learner
process only sees the ``GameSpec`` and the episodes. A run fails, and its
case scores zero, when the learner crashes, returns malformed or non-finite
output, exceeds a time limit, or reaches the memory limit.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import numpy as np

from coop_lab import exact
from coop_lab.game import all_joint_actions
from coop_lab.instances import Materialized, materialize
from coop_lab.policies import epsilon_soft
from coop_lab.runner import BATCH_SIZE, ProbeSet, cut_windows
from coop_lab.sampling import sample_trajectories, to_episode
from coop_lab.types import Episode
from verifier.cases import Case, same_truth, truth_summary
from verifier.contracts import CandidateFailure, EvaluationError, VerificationContext
from verifier.sandbox import RemoteLearner, Slots

T = TypeVar("T")
Opener = Callable[[], AbstractContextManager[Any]]
DEFINITIONS = ("shapley", "counterfactual")
FIDELITY_STATES = 16
PROBE_WINDOWS = 256
PROBE_LENGTH = 8
PROBE_FRACTION = 0.5


@dataclass
class CaseRun:
    """The outcome of one case.

    Attributes:
        case: The case id.
        ok: Whether the run finished within every limit.
        error: The failure, if any.
        curve: One record per checkpoint: steps and the three errors (evaluation) or returns (control).
        fidelity: Relative gradient error at the last checkpoint, when measured.
        max_value: Largest |V̂| the learner returned at any checkpoint.
        update_seconds: CPU seconds in ``update``.
        steps: Environment steps used.
    """

    case: str
    ok: bool = False
    error: str = ""
    curve: list[dict[str, float]] = field(default_factory=list)
    fidelity: float | None = None
    max_value: float = 0.0
    update_seconds: float = 0.0
    steps: int = 0

    def record(self) -> dict[str, Any]:
        """A JSON-ready summary."""
        return {"case": self.case, "ok": self.ok, "error": self.error[-500:], "curve": self.curve,
                "fidelity": self.fidelity, "max_value": self.max_value,
                "update_seconds": round(self.update_seconds, 3), "steps": self.steps}


def call_seconds(context: VerificationContext, rows: int) -> float:
    """Wall-clock limit of a measurement call over ``rows`` episode rows."""
    lim = context.limits
    return max(lim.min_call_seconds, lim.slack * rows * lim.query_seconds_per_row * 4)


def update_allowance(context: VerificationContext, steps: int) -> float:
    """Total CPU seconds ``update`` may use for ``steps`` transitions."""
    lim = context.limits
    return lim.slack * steps / lim.steps_per_second + lim.grace_seconds


def relative_errors(probes: ProbeSet, reply: dict[str, np.ndarray]) -> dict[str, float]:
    """The three relative errors of a query reply over a probe set."""
    lengths = np.array([ep.length for ep in probes.episodes])
    values = reply["values"]
    keep = np.ones(len(values), dtype=bool)
    keep[np.cumsum(lengths + 1) - 1] = False  # drop each window's final state
    return {"shapley": exact.relative_credit_error(reply["shapley"], probes.truth.shapley),
            "counterfactual": exact.relative_credit_error(reply["counterfactual"], probes.truth.counterfactual),
            "value": exact.relative_value_error(values[keep], probes.truth.values)}


def build_probes(inst: Materialized, seed: int) -> tuple[ProbeSet, np.ndarray, np.ndarray]:
    """Probe windows (as in ``coop_lab.runner.make_probes``), the state id of every probe row, and V^π."""
    rng = np.random.default_rng(seed)
    game = inst.game
    trajectories = []
    while sum(len(t.actions) for t in trajectories) < 4 * PROBE_WINDOWS:
        trajectories += sample_trajectories(game, inst.behavior, BATCH_SIZE, rng)
    cut = cut_windows(trajectories, PROBE_WINDOWS, PROBE_LENGTH, game.num_actions, PROBE_FRACTION, rng)
    episodes = tuple(to_episode(t, game, inst.features, inst.behavior, inst.target, inst.instance.delivery)
                     for t in cut)
    states = np.concatenate([t.states[:-1] for t in cut]).astype(np.int64)
    actions = np.concatenate([t.actions for t in cut]).astype(np.int64)
    rows = np.array([(w, r) for w, t in enumerate(cut) for r in range(len(t.actions))], dtype=np.int64)
    probs = exact.policy_probs(game, inst.target)
    V = exact.evaluate_policy(game, probs)
    return ProbeSet(episodes, rows, exact.step_truth(game, V, probs, states, actions)), states, V


def fidelity_episodes(inst: Materialized, row_states: np.ndarray, count: int) -> tuple[list[Episode], np.ndarray]:
    """One episode per probe state that tries every joint action there, and the states' ids.

    Row k of each episode is the state with joint action k. Credit rows depend only on their own
    prefix, so every row answers for one joint action at that state.
    """
    game, feats = inst.game, inst.features
    agents = np.arange(game.num_agents)
    joint = all_joint_actions(game.num_agents, game.num_actions)
    _, first = np.unique(row_states, return_index=True)
    states = row_states[np.sort(first)][:count]
    K = len(joint)
    episodes = []
    for s in states.tolist():
        obs = game.observations[s]
        episodes.append(Episode(
            states=np.repeat(feats.states[s][None], K + 1, axis=0).astype(np.float64),
            observations=np.repeat(feats.observations[agents, obs][None], K + 1, axis=0).astype(np.float64),
            actions=joint.astype(np.int64),
            behavior_probs=np.repeat(inst.behavior[agents, obs][None], K + 1, axis=0).astype(np.float64),
            target_probs=np.repeat(inst.target[agents, obs][None], K + 1, axis=0).astype(np.float64),
            rewards=np.zeros(K), discounts=np.full(K, game.gamma)))
    return episodes, states


def gradient_error(inst: Materialized, V: np.ndarray, states: np.ndarray, credit: np.ndarray) -> float:
    """Relative error of the credit-induced tabular softmax gradient at ``states``.

    Args:
        inst: The instance.
        V: V^π of its target policy.
        states: ``(m,)`` state ids.
        credit: ``(m, A**N, N)`` the learner's credit for every joint action at each state.

    Returns:
        Σ_{s,i} ‖ĝ_i(s) − g_i(s)‖² / Σ_{s,i} ‖g_i(s)‖², with
        g_i(s) = Σ_a π(a | s) (e_{a_i} − π_i) A^π(s, a) and ĝ_i the same with credit in place of A^π.
    """
    game = inst.game
    N, A = game.num_agents, game.num_actions
    probs = exact.policy_probs(game, inst.target)
    joint = all_joint_actions(N, A)
    q = exact.q_tensors(game, V, states).reshape(len(states), -1)
    adv = q - V[states][:, None]
    num, den = 0.0, 0.0
    for k, s in enumerate(states.tolist()):
        p = probs[s]  # (N, A)
        pa = np.prod(p[np.arange(N)[None, :], joint], axis=1)  # (A^N,)
        for i in range(N):
            basis = np.eye(A)[joint[:, i]] - p[i][None, :]  # (A^N, A)
            g = (pa * adv[k]) @ basis
            g_hat = (pa * credit[k, :, i]) @ basis
            num += float(((g_hat - g) ** 2).sum())
            den += float((g ** 2).sum())
    return num / max(den, 1e-12) if math.isfinite(num) else float("inf")


def train_batches(remote: RemoteLearner, context: VerificationContext, inst: Materialized, run: CaseRun,
                  rng: np.random.Generator, until: int, behavior: np.ndarray, target: np.ndarray | None) -> None:
    """Send batches of 32 episodes until ``run.steps`` reaches ``until``, within the CPU allowance."""
    while run.steps < until:
        batch = sample_trajectories(inst.game, behavior, BATCH_SIZE, rng)
        episodes = [to_episode(t, inst.game, inst.features, behavior, target, inst.instance.delivery) for t in batch]
        steps = sum(len(t.actions) for t in batch)
        allowance = update_allowance(context, run.steps + steps)
        left = allowance - run.update_seconds
        run.update_seconds += remote.update(episodes, max(context.limits.min_call_seconds, 2 * left))
        run.steps += steps
        if run.update_seconds > allowance:
            raise CandidateFailure(f"update used {run.update_seconds:.1f} CPU s for {run.steps} steps, above "
                                   f"the {allowance:.1f} s allowance")


def probe_truth(probes: ProbeSet) -> list[float]:
    """Summary of a probe set's exact quantities, stored with the reference results."""
    return truth_summary(probes.truth.shapley, probes.truth.counterfactual, probes.truth.values)


def remote_opener(context: VerificationContext, slots: Slots, code: Path) -> Opener:
    """Opens a sandboxed learner process in a free slot."""
    @contextmanager
    def open_learner() -> Iterator[RemoteLearner]:
        with slots.slot(context.scratch) as (user, cpu, work), RemoteLearner(context, code, work, user, cpu) as r:
            yield r
    return open_learner


def run_evaluation_case(context: VerificationContext, open_learner: Opener, case: Case) -> CaseRun:
    """Train in evaluation mode and measure errors at every checkpoint (and fidelity at the last).

    Raises:
        EvaluationError: The exact quantities differ from those the references were measured against.
    """
    run = CaseRun(case.id)
    inst = materialize(case.instance)
    probes, states, V = build_probes(inst, case.probe_seed)
    stored = context.references.get(case.id, {}).get("truth")
    if stored is not None and not same_truth(stored, probe_truth(probes)):
        raise EvaluationError(f"exact quantities of {case.id} differ from the stored ones")
    rows = sum(ep.length + 1 for ep in probes.episodes)
    rng = np.random.default_rng(case.data_seed)
    try:
        with open_learner() as remote:
            remote.init(inst.spec, "evaluation", context.limits.min_call_seconds * 2)
            for checkpoint in case.checkpoints:
                train_batches(remote, context, inst, run, rng, checkpoint, inst.behavior, inst.target)
                reply = remote.query(probes.episodes, (*DEFINITIONS, "values"), call_seconds(context, 3 * rows))
                if not all(np.all(np.isfinite(reply[k])) for k in reply):
                    raise CandidateFailure("non-finite values or credit")
                run.max_value = max(run.max_value, float(np.max(np.abs(reply["values"]), initial=0.0)))
                run.curve.append({"steps": run.steps, **relative_errors(probes, reply)})
            if case.fidelity:
                episodes, fstates = fidelity_episodes(inst, states, FIDELITY_STATES)
                K = episodes[0].length
                reply = remote.query(episodes, DEFINITIONS, call_seconds(context, 2 * len(episodes) * K))
                errors = []
                for what in DEFINITIONS:
                    credit = reply[what].reshape(len(episodes), K, -1)
                    errors.append(gradient_error(inst, V, fstates, credit) if np.all(np.isfinite(credit))
                                  else float("inf"))
                run.fidelity = min(errors)
            run.ok = True
    except CandidateFailure as exc:
        run.error = str(exc)
    return run


def policy_table(remote: RemoteLearner, context: VerificationContext, inst: Materialized) -> np.ndarray:
    """The learner's decentralized policy as an ``(N, O, A)`` table; rows must be distributions."""
    obs = np.transpose(inst.features.observations, (1, 0, 2))  # (O, N, d_o)
    probs = remote.policy(obs, call_seconds(context, len(obs)))
    N, A = inst.game.num_agents, inst.game.num_actions
    if probs.shape != (len(obs), N, A) or not np.all(np.isfinite(probs)) or np.any(probs < -1e-9) \
            or not np.allclose(probs.sum(-1), 1.0, atol=1e-6):
        raise CandidateFailure("policy must return finite probability rows of shape (N, A)")
    probs = np.clip(probs, 0.0, None)
    return np.transpose(probs / probs.sum(-1, keepdims=True), (1, 0, 2))


def team_return(inst: Materialized, table: np.ndarray) -> float:
    """Exact discounted team return of a policy table."""
    return exact.start_value(inst.game, exact.evaluate_policy(inst.game, exact.policy_probs(inst.game, table)))


def run_control_case(context: VerificationContext, open_learner: Opener, case: Case) -> CaseRun:
    """Train in control mode and record the exact team return at every checkpoint."""
    run = CaseRun(case.id)
    inst = materialize(case.instance)
    rng = np.random.default_rng(case.data_seed)
    try:
        with open_learner() as remote:
            remote.init(inst.spec, "control", context.limits.min_call_seconds * 2)
            for checkpoint in case.checkpoints:
                while run.steps < checkpoint:
                    behavior = epsilon_soft(policy_table(remote, context, inst), inst.epsilon)
                    before = run.steps
                    train_batches(remote, context, inst, run, rng, run.steps + 1, behavior, None)
                    assert run.steps > before
                run.curve.append({"steps": run.steps,
                                  "return": team_return(inst, policy_table(remote, context, inst))})
            run.ok = True
    except CandidateFailure as exc:
        run.error = str(exc)
    return run


def parallel(context: VerificationContext, jobs: Sequence[Callable[[], T]]) -> list[T]:
    """Run jobs on ``workers`` threads, in submission order; each job takes its own slot."""
    with ThreadPoolExecutor(max_workers=context.limits.workers) as pool:
        futures = [pool.submit(job) for job in jobs]
        return [f.result() for f in futures]


def elapsed(start: float) -> float:
    """Seconds since ``start``."""
    return round(time.monotonic() - start, 1)

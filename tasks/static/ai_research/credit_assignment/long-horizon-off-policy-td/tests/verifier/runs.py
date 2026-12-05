"""Train the submitted learner on one case in the sandbox and record its curve."""

from __future__ import annotations

import secrets
import shutil
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
from credit_lab import exact
from credit_lab.mdp import Instance
from credit_lab.runner import BATCH_EPISODES, DIVERGENCE_LIMIT, env_spec
from credit_lab.sampling import sample_trajectories
from credit_lab.types import sparse_dot

from verifier.contracts import CandidateFailure, VerificationContext
from verifier.ladder import Case, build
from verifier.sandbox import RemoteLearner

CHECKPOINTS = 20
INIT_SECONDS = 60.0
PROBE_ROWS = 2048
LINEAR_RTOL = 1e-6


@dataclass(frozen=True)
class CaseRun:
    """One run's outcome.

    Attributes:
        case: Case id.
        seed: Run seed.
        steps: Environment steps at each checkpoint.
        metric: Excess error (evaluation) or exact greedy return (control) at
            each checkpoint; ``inf``/``nan`` after divergence or failure.
        diverged: Values became non-finite or exceeded the divergence limit.
        failure: Reason the learner broke the contract, or ``None``.
        slowest_ms_per_kstep: Slowest ``update`` call, in ms per thousand transitions.
        max_value_ratio: Largest ``max |Q| / scale`` seen at checkpoints.
        final_q: Values on the feature map at the end, for determinism checks.
        linear_gap: Largest relative mismatch between ``q_values`` and
            ``Φθ`` for θ recovered from unit probes, when probed.
        purity_gap: Change in values caused by extra ``q_values`` calls, when tested.
        returns: ``(optimal, uniform)`` returns in control.
    """

    case: str
    seed: int
    steps: np.ndarray
    metric: np.ndarray
    diverged: bool
    failure: str | None
    slowest_ms_per_kstep: float
    max_value_ratio: float
    final_q: np.ndarray | None = None
    linear_gap: float | None = None
    purity_gap: float | None = None
    returns: tuple[float, float] | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """Finished without divergence or contract failure."""
        return self.failure is None and not self.diverged

    def area(self) -> float:
        """Mean metric over checkpoints."""
        return float(np.mean(self.metric))

    def final(self, last: int = 3) -> float:
        """Mean metric over the last checkpoints."""
        return float(np.mean(self.metric[-last:]))

    def record(self) -> dict[str, Any]:
        """JSON-safe summary."""
        def num(x: float | None) -> float | str | None:
            return None if x is None else (float(x) if np.isfinite(x) else str(x))
        return {"case": self.case, "seed": self.seed, "ok": self.ok, "diverged": self.diverged,
                "failure": self.failure, "area": num(self.area()), "final": num(self.final()),
                "slowest_ms_per_kstep": num(self.slowest_ms_per_kstep),
                "max_value_ratio": num(self.max_value_ratio), "linear_gap": num(self.linear_gap),
                "purity_gap": num(self.purity_gap), "curve": [num(m) for m in self.metric]}


def recover_weights(remote: RemoteLearner, instance: Instance, seconds: float) -> tuple[np.ndarray, float]:
    """Recover θ on the features in use from unit probes, and the column disagreement.

    Each probe places e_i in every action's first slot. A linear learner
    returns θ_i in every column.
    """
    feats = instance.features
    A, k = instance.mdp.num_actions, feats.max_active
    used = np.unique(feats.index[feats.value != 0])
    theta = np.zeros(feats.dim)
    spread = 0.0
    for start in range(0, len(used), PROBE_ROWS):
        rows = used[start:start + PROBE_ROWS]
        index = np.zeros((len(rows), A, k), dtype=np.int32)
        value = np.zeros((len(rows), A, k))
        index[:, :, 0] = rows[:, None]
        value[:, :, 0] = 1.0
        q = remote.q_values(index, value, seconds)
        theta[rows] = q[:, 0]
        spread = max(spread, float(np.max(np.abs(q - q[:, :1]), initial=0.0)))
    return theta, spread


def linearity_gap(remote: RemoteLearner, instance: Instance, q: np.ndarray, seconds: float) -> float:
    """Relative mismatch between reported values and Φθ̂, including column disagreement."""
    theta, spread = recover_weights(remote, instance, seconds)
    predicted = sparse_dot(instance.features.index, instance.features.value, theta)
    scale = 1.0 + float(np.max(np.abs(q), initial=0.0))
    return max(float(np.max(np.abs(predicted - q), initial=0.0)), spread) / scale


def purity_gap(remote: RemoteLearner, instance: Instance, seed: int, seconds: float) -> float:
    """Change in values on the feature map after unrelated ``q_values`` calls."""
    before = remote.q_all(instance.features.index.shape[:2], seconds)
    rng = np.random.default_rng(seed)
    feats = instance.features
    for _ in range(3):
        rows = rng.integers(0, feats.index.shape[0], size=(5, 7))
        remote.q_values(feats.index[rows], feats.value[rows] * rng.normal(size=(5, 7, 1, 1)), seconds)
    after = remote.q_all(instance.features.index.shape[:2], seconds)
    return float(np.max(np.abs(after - before), initial=0.0))


def _scratch(context: VerificationContext) -> Path:
    """Create an unguessable private working directory for one worker."""
    path = context.scratch / secrets.token_hex(16)
    path.mkdir(mode=0o700)
    if context.sandbox_user is not None:
        shutil.chown(path, user=context.sandbox_user)
    return path


def run_case(context: VerificationContext, case: Case, seed: int, *, probe: bool = False,
             purity: bool = False, budget: int | None = None) -> CaseRun:
    """Train a fresh submitted learner on ``case`` with ``seed``.

    Candidate errors, time-outs, and invalid replies end the run with
    ``failure`` set; they never raise.

    Args:
        context: Verification context.
        case: The case.
        seed: Data and learner seed.
        probe: Check linearity at the midpoint and the end.
        purity: Check that ``q_values`` does not change the learner's state.
        budget: Override the case's step budget.

    Returns:
        The run record.
    """
    instance = build(case)
    feats = instance.features
    S, A = instance.mdp.num_states, instance.mdp.num_actions
    budget = budget or case.budget
    limits = context.limits
    call_seconds = limits.min_call_seconds * limits.slack
    truth = exact.evaluation_truth(instance) if case.mode == "evaluation" else None
    scale = truth.scale if truth is not None else 1.0
    returns = None
    if case.mode == "control":
        uniform = np.full((S, A), 1.0 / A)
        returns = (exact.policy_return(instance.mdp, exact.greedy(exact.q_star(instance.mdp, instance.gamma)),
                                       instance.gamma),
                   exact.policy_return(instance.mdp, uniform, instance.gamma))
        scale = max(1.0, abs(returns[0]), abs(returns[1]))
    marks = np.linspace(budget / CHECKPOINTS, budget, CHECKPOINTS).astype(np.int64)
    rng = np.random.default_rng(seed)
    steps_out: list[int] = []
    metric_out: list[float] = []
    diverged, failure, slowest, max_ratio = False, None, 0.0, 0.0
    final_q, lin_gap, pure_gap = None, None, None
    scratch = _scratch(context)
    try:
        with RemoteLearner(worker=context.worker, library=context.library, app=context.app, scratch=scratch,
                           user=context.sandbox_user, memory_bytes=limits.memory_bytes) as remote:
            try:
                remote.init(env_spec(instance, seed), case.mode, feats, INIT_SECONDS * limits.slack)
                q = remote.q_all((S, A), call_seconds)
                steps_done = 0
                while len(metric_out) < CHECKPOINTS:
                    if not np.all(np.isfinite(q)) or np.abs(q).max() > DIVERGENCE_LIMIT * scale:
                        diverged = True
                        break
                    if case.mode == "evaluation":
                        behavior, target = instance.behavior(), instance.target
                    else:
                        behavior, target = instance.behavior(exact.greedy(q)), None
                    batch = sample_trajectories(instance, behavior, BATCH_EPISODES, rng)
                    n = sum(len(t[1]) for t in batch)
                    limit = max(limits.min_call_seconds, limits.update_seconds_per_kstep * n / 1000) * limits.slack
                    elapsed = remote.update(batch, behavior, target, limit)
                    slowest = max(slowest, elapsed / max(n, 1) * 1e6)
                    steps_done += n
                    q = remote.q_all((S, A), call_seconds)
                    while len(metric_out) < CHECKPOINTS and steps_done >= marks[len(metric_out)]:
                        finite = bool(np.all(np.isfinite(q)))
                        if finite:
                            max_ratio = max(max_ratio, float(np.abs(q).max()) / scale)
                        if truth is not None:
                            metric_out.append(exact.excess_error(q, truth))
                        else:
                            metric_out.append(exact.policy_return(instance.mdp, exact.greedy(q), instance.gamma)
                                              if finite else float("nan"))
                        steps_out.append(steps_done)
                        if probe and len(metric_out) in (CHECKPOINTS // 2, CHECKPOINTS) and finite:
                            gap = linearity_gap(remote, instance, q, call_seconds * 4)
                            lin_gap = gap if lin_gap is None else max(lin_gap, gap)
                        if purity and len(metric_out) == CHECKPOINTS // 2:
                            pure_gap = purity_gap(remote, instance, seed, call_seconds)
                final_q = q
            except CandidateFailure as exc:
                failure = str(exc)[-1000:]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    fill = float("inf") if case.mode == "evaluation" else float("nan")
    if failure is not None or diverged:
        metric_out += [fill] * (CHECKPOINTS - len(metric_out))
        steps_out += list(marks[len(steps_out):])
        final_q = None
    if lin_gap is not None and lin_gap > LINEAR_RTOL and failure is None:
        failure = f"q_values is not linear in the features (relative gap {lin_gap:.2e})"
    if pure_gap is not None and pure_gap > 0 and failure is None:
        failure = f"q_values changed the learner's values by {pure_gap:.2e}"
    return CaseRun(case=case.id, seed=seed, steps=np.asarray(steps_out), metric=np.asarray(metric_out, float),
                   diverged=diverged, failure=failure, slowest_ms_per_kstep=slowest,
                   max_value_ratio=max_ratio, final_q=final_q, linear_gap=lin_gap, purity_gap=pure_gap,
                   returns=returns)


T = TypeVar("T")


def parallel(context: VerificationContext, jobs: Sequence[Callable[[], T]]) -> list[T]:
    """Run independent jobs on ``context.limits.workers`` threads, preserving order."""
    with ThreadPoolExecutor(max_workers=context.limits.workers) as pool:
        return list(pool.map(lambda job: job(), jobs))


def run_cases(context: VerificationContext, cases: Sequence[Case], **options: Any) -> dict[str, list[CaseRun]]:
    """Run every seed of every case; return runs grouped by case id."""
    jobs = [(c, s) for c in cases for s in c.seeds]
    runs = parallel(context, [lambda c=c, s=s: run_case(context, c, s, **options) for c, s in jobs])
    out: dict[str, list[CaseRun]] = {c.id: [] for c in cases}
    for run in runs:
        out[run.case].append(run)
    return out

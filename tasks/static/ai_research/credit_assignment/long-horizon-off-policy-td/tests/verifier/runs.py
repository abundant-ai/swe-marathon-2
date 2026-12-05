"""Train the submitted learner on one case in the sandbox and record its curve."""

from __future__ import annotations

import os
import pwd
import queue
import secrets
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
from credit_lab import envs, exact
from credit_lab.mdp import Instance
from credit_lab.runner import BATCH_EPISODES, divergent, env_spec, value_scale
from credit_lab.sampling import sample_trajectories
from credit_lab.types import sparse_dot

from verifier.contracts import CandidateFailure, VerificationContext
from verifier.ladder import Case, build
from verifier.sandbox import THREAD_ENV, RemoteLearner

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
        checkpoint_q: Values on the feature map at every checkpoint, when kept.
        linear_gap: Largest relative mismatch between ``q_values`` and
            ``Φθ`` for θ recovered from unit probes, on the feature map and on
            random feature combinations, when probed.
        purity_gap: Change in values caused by extra ``q_values`` calls, when tested.
        returns: ``(optimal, uniform)`` returns in control.
        peak_rss: Peak resident memory of the learner process, in bytes.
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
    checkpoint_q: tuple[np.ndarray, ...] = ()
    linear_gap: float | None = None
    purity_gap: float | None = None
    returns: tuple[float, float] | None = None
    peak_rss: int = 0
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
                "purity_gap": num(self.purity_gap), "peak_rss_bytes": self.peak_rss,
                "curve": [num(m) for m in self.metric]}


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


def linearity_gap(remote: RemoteLearner, instance: Instance, q: np.ndarray, seed: int, seconds: float) -> float:
    """Relative mismatch between reported values and Φθ̂, including column disagreement.

    Compares the feature map's values and a batch of random combinations of
    the features in use (random active slots, signs, and scales) with the
    linear prediction from the recovered weights. Non-finite gaps count as
    infinite.
    """
    theta, spread = recover_weights(remote, instance, seconds)
    feats = instance.features
    predicted = sparse_dot(feats.index, feats.value, theta)
    rng = np.random.default_rng(seed)
    used = np.unique(feats.index[feats.value != 0])
    rows, (A, k) = 64, (instance.mdp.num_actions, feats.max_active)
    index = rng.choice(used, size=(rows, A, k)).astype(np.int32) if used.size else np.zeros((rows, A, k), np.int32)
    value = rng.normal(size=(rows, A, k)) * (rng.random((rows, A, k)) < 0.5)
    mixed = remote.q_values(index, value, seconds)
    scale = 1.0 + float(np.max(np.abs(q), initial=0.0)) + float(np.max(np.abs(mixed), initial=0.0))
    gap = max(float(np.max(np.abs(predicted - q), initial=0.0)),
              float(np.max(np.abs(sparse_dot(index, value, theta) - mixed), initial=0.0)), spread) / scale
    return gap if np.isfinite(gap) else float("inf")


def purity_gap(remote: RemoteLearner, instance: Instance, seed: int, seconds: float) -> float:
    """Change in values on the feature map after unrelated ``q_values`` calls; ``inf`` if not finite."""
    before = remote.q_all(instance.features.index.shape[:2], seconds)
    rng = np.random.default_rng(seed)
    feats = instance.features
    for _ in range(3):
        rows = rng.integers(0, feats.index.shape[0], size=(5, 7))
        remote.q_values(feats.index[rows], feats.value[rows] * rng.normal(size=(5, 7, 1, 1)), seconds)
    after = remote.q_all(instance.features.index.shape[:2], seconds)
    gap = float(np.max(np.abs(after - before), initial=0.0))
    return gap if np.isfinite(gap) else float("inf")


_CPU_LOCK = threading.Lock()
_CPUS: queue.Queue[int] | None = None


@contextmanager
def _core() -> Iterator[int]:
    """Hold one core of this machine for a learner process, so parallel runs never share one."""
    global _CPUS
    with _CPU_LOCK:
        if _CPUS is None:
            _CPUS = queue.Queue()
            for cpu in sorted(os.sched_getaffinity(0)):
                _CPUS.put(cpu)
    cpu = _CPUS.get()
    try:
        yield cpu
    finally:
        _CPUS.put(cpu)


def _scratch(context: VerificationContext) -> Path:
    """Create an unguessable private working directory for one worker."""
    path = context.scratch / secrets.token_hex(16)
    path.mkdir(mode=0o700)
    if context.sandbox_user is not None:
        shutil.chown(path, user=context.sandbox_user)
    return path


def remote_learner(context: VerificationContext, scratch: Path, cpu: int) -> RemoteLearner:
    """Start a sandboxed learner process with the context's limits."""
    return RemoteLearner(worker=context.worker, library=context.library, app=context.app, scratch=scratch,
                         user=context.sandbox_user, memory_bytes=context.limits.memory_bytes,
                         rss_bytes=context.limits.rss_bytes, python=context.learner_python, cpu=cpu)


def run_case(context: VerificationContext, case: Case, seed: int, *, probe: bool = False,
             purity: bool = False, keep_checkpoints: bool = False, budget: int | None = None) -> CaseRun:
    """Train a fresh submitted learner on ``case`` with ``seed``.

    Candidate errors, time-outs, and invalid replies end the run with
    ``failure`` set; they never raise. Divergence follows
    ``credit_lab.runner.divergent``: non-finite values at any time, or
    values above the limit after an update, including the last one.

    Args:
        context: Verification context.
        case: The case.
        seed: Data and learner seed.
        probe: Check linearity at the midpoint and the end.
        purity: Make extra ``q_values`` calls at the midpoint and check that
            they leave the values unchanged.
        keep_checkpoints: Keep the values at every checkpoint.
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
    returns = None
    if case.mode == "control":
        uniform = np.full((S, A), 1.0 / A)
        returns = (exact.policy_return(instance.mdp, exact.greedy(exact.q_star(instance.mdp, instance.gamma)),
                                       instance.gamma),
                   exact.policy_return(instance.mdp, uniform, instance.gamma))
    scale = value_scale(truth, returns)
    marks = np.linspace(budget / CHECKPOINTS, budget, CHECKPOINTS).astype(np.int64)
    rng = np.random.default_rng(seed)
    steps_out: list[int] = []
    metric_out: list[float] = []
    kept: list[np.ndarray] = []
    diverged, failure, slowest, max_ratio, peak = False, None, 0.0, 0.0, 0
    final_q, lin_gap, pure_gap = None, None, None
    scratch = _scratch(context)
    try:
        with _core() as cpu, remote_learner(context, scratch, cpu) as remote:
            try:
                remote.init(env_spec(instance, seed), case.mode, feats, INIT_SECONDS * limits.slack)
                q = remote.q_all((S, A), call_seconds)
                diverged = divergent(q, scale, updated=False)
                steps_done = 0
                while not diverged and len(metric_out) < CHECKPOINTS:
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
                    if divergent(q, scale):
                        diverged = True
                        break
                    max_ratio = max(max_ratio, float(np.abs(q).max(initial=0.0)) / scale)
                    while len(metric_out) < CHECKPOINTS and steps_done >= marks[len(metric_out)]:
                        if truth is not None:
                            metric_out.append(exact.excess_error(q, truth))
                        else:
                            metric_out.append(exact.policy_return(instance.mdp, exact.greedy(q), instance.gamma))
                        steps_out.append(steps_done)
                        if keep_checkpoints:
                            kept.append(q.copy())
                        if probe and len(metric_out) in (CHECKPOINTS // 2, CHECKPOINTS):
                            gap = linearity_gap(remote, instance, q, seed + len(metric_out), call_seconds * 4)
                            lin_gap = gap if lin_gap is None else max(lin_gap, gap)
                        if purity and len(metric_out) == CHECKPOINTS // 2:
                            pure_gap = purity_gap(remote, instance, seed, call_seconds)
                final_q = q
            except CandidateFailure as exc:
                failure = str(exc)[-1000:]
            peak = remote.peak_rss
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
                   max_value_ratio=max_ratio, final_q=final_q, checkpoint_q=tuple(kept), linear_gap=lin_gap,
                   purity_gap=pure_gap, returns=returns, peak_rss=peak)


BENCHMARK_BATCHES = 3


def benchmark_instance(salt: int) -> Instance:
    """The published benchmark shape: 8 actions, 64 active features, 1,000-step episodes."""
    from verifier.ladder import salted_seed
    instance = envs.sparse_random(num_states=2000, num_actions=8, feature="random", random_dim=64,
                                  horizon=1000, epsilon=0.3, gamma=0.99, seed=salted_seed(salt, "benchmark"))
    instance.validate()
    return instance


def run_benchmark(context: VerificationContext) -> dict[str, Any]:
    """Time ``update`` on the published benchmark, one learner on one core, nothing else running.

    Every batch's time inside ``learner.update`` must stay below
    ``benchmark_seconds`` times ``benchmark_slack``.
    """
    from verifier.ladder import salted_seed
    instance = benchmark_instance(context.salt)
    limits = context.limits
    allowed = limits.benchmark_seconds * limits.benchmark_slack
    seed = salted_seed(context.salt, "benchmark-run")
    rng = np.random.default_rng(seed)
    times: list[float] = []
    failure, peak = None, 0
    scratch = _scratch(context)
    try:
        with _core() as cpu, remote_learner(context, scratch, cpu) as remote:
            try:
                remote.init(env_spec(instance, seed), "evaluation", instance.features, INIT_SECONDS * limits.slack)
                for _ in range(BENCHMARK_BATCHES):
                    batch = sample_trajectories(instance, instance.behavior(), BATCH_EPISODES, rng)
                    if any(len(t[1]) != 1000 for t in batch):
                        raise RuntimeError("benchmark episodes are not 1,000 steps long")
                    times.append(remote.update(batch, instance.behavior(), instance.target,
                                               max(allowed, limits.min_call_seconds) * limits.slack))
            except CandidateFailure as exc:
                failure = str(exc)[-1000:]
            peak = remote.peak_rss
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    slowest = max(times, default=0.0)
    if failure is None and slowest > allowed:
        failure = (f"update took {slowest:.2f}s on a batch of 16 episodes of 1,000 steps with A = 8 and k = 64; "
                   f"the limit is {limits.benchmark_seconds:g}s")
    return {"failure": failure, "seconds": slowest, "batches": times, "peak_rss": peak}


def run_unit_tests(context: VerificationContext) -> dict[str, Any]:
    """Run the submitted unit tests under the learner's sandbox; at least one must run and all must pass.

    Runs ``python -m pytest`` on ``td_learner`` with ``credit_lab`` and the
    workspace on the path, as the sandbox user, on one core, with the
    learner's memory cap and the configured time limit.
    """
    package = context.app / "td_learner"
    python = str(context.learner_python or Path(sys.executable))
    scratch = _scratch(context)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(scratch), "TMPDIR": str(scratch), "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": f"{context.library}:{context.app}", **THREAD_ENV}
    identity: dict[str, Any] = {}
    if context.sandbox_user is not None:
        entry = pwd.getpwnam(context.sandbox_user)
        identity = {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": []}
    prefix = ["prlimit", f"--as={context.limits.memory_bytes}", "--core=0", "--"] if shutil.which("prlimit") else []
    failure, output, code = None, "", None
    try:
        with _core() as cpu:
            pin = ["taskset", "-c", str(cpu)] if shutil.which("taskset") else []
            cmd = prefix + pin + [python, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir",
                                  str(scratch), str(package)]
            process = subprocess.Popen(cmd, cwd=scratch, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, process_group=0, **identity)
            try:
                raw, _ = process.communicate(timeout=context.limits.unit_test_seconds)
                code = process.returncode
            except subprocess.TimeoutExpired:
                raw = b""
                failure = f"unit tests did not finish within {context.limits.unit_test_seconds:g}s"
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                process.wait()
            output = raw.decode("utf-8", "replace")[-4000:]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if failure is None and code == 5:
        failure = "no unit tests were collected from td_learner"
    elif failure is None and code != 0:
        last = output.strip().splitlines()[-1] if output.strip() else ""
        failure = f"unit tests failed (exit {code}): {last}"[:500]
    return {"failure": failure, "exit_code": code, "output_tail": output}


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

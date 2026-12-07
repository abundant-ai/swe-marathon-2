"""Learner runs of the submitted rules on graded cells, in parallel worker processes.

The closed-form operators are evaluated by the trusted ``rulelab.symbolic``
interpreter in the verifier's own processes. The learned rule is called
through one sandboxed worker per parallel lane (see ``sandbox.py``).
"""

from __future__ import annotations

import multiprocessing as mp
import os
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from rulelab import exact, learner
from rulelab.symbolic import Rule

from verifier.cases import Cell
from verifier.contracts import CandidateFailure, EvaluationError, VerificationContext
from verifier.sandbox import LearnedRule, RemoteRules


@dataclass
class RunOutcome:
    """One run of one rule on one cell and seed.

    Attributes:
        cell: Cell id.
        seed: Sampler seed.
        area: Area under the relative-error curve; inf if the run failed.
        final_error: Relative error at the end; inf if failed.
        normalized_return: Control only: (J - J_uniform) / (J* - J_uniform) of the final greedy policy.
        failure: Reason the run failed, or None.
        probes: Learned-rule batches kept for fidelity: dicts of step-input arrays plus ``G`` and ``w``.
        used_operator: Whether a learned-rule call evaluated a submitted operator.
        seconds: Wall time.
    """

    cell: str
    seed: int
    area: float = float("inf")
    final_error: float = float("inf")
    normalized_return: float = float("nan")
    failure: str | None = None
    probes: list[dict[str, np.ndarray]] = field(default_factory=list)
    used_operator: bool = False
    seconds: float = 0.0


_STATE: dict[str, Any] = {}


def _init(lanes: Any, failures: Any) -> None:
    """Pool initializer: take a lane (sandbox user and core) for this process."""
    _STATE["lane"] = lanes.get()
    _STATE["failures"] = failures
    _STATE["cache"] = {}


def _instance(cell: Cell) -> tuple[Any, exact.Truth]:
    cache = _STATE.setdefault("cache", {})
    if cell.id not in cache:
        inst = cell.instance()
        cache.clear()  # keep one instance at a time; tasks arrive grouped by cell
        cache[cell.id] = (inst, exact.truth(inst, cell.mode))
    return cache[cell.id]


def _learned() -> LearnedRule:
    """This lane's learned rule, starting and loading a worker when needed."""
    context: VerificationContext = _STATE["context"]
    remote = _STATE.get("remote")
    if remote is None or not remote.alive:
        users = context.sandbox_users
        lane = _STATE.get("lane", 0)
        user = users[lane % len(users)] if users else None
        cpu = lane % (os.cpu_count() or 1)
        remote = RemoteRules(context, user, cpu)
        _STATE["remote"] = remote
        loaded = remote.load()
        if "error" in loaded.learned:
            raise CandidateFailure(f"make_learned_rule failed: {loaded.learned['error'][-500:]}")
    return LearnedRule(remote)


def _probe_indices(k: int) -> bool:
    return k > 0 and (k & (k - 1)) == 0  # batches 1, 2, 4, 8, ...


def _run(task: tuple[str, str | None, Cell, int, bool]) -> RunOutcome:
    """Run one task in a pool process. ``EvaluationError`` propagates; rule failures are recorded."""
    kind, rule_json, cell, seed, want_probes = task
    out = RunOutcome(cell.id, seed)
    start = time.monotonic()
    context: VerificationContext = _STATE["context"]
    failures = _STATE.get("failures")
    if kind == "learned" and failures is not None and failures.value >= context.limits.max_failed_runs:
        out.failure = "not attempted after repeated failures of the learned rule"
        return out
    inst, truth = _instance(cell)
    kept: list[dict[str, np.ndarray]] = []

    def observe(k: int, steps: Any, G: np.ndarray, w: np.ndarray) -> None:
        if want_probes and _probe_indices(k):
            kept.append({**steps.to_arrays(), "G": G.copy(), "w": w.copy()})
            del kept[: -context.scoring.probes_per_cell]

    try:
        rule = _learned() if kind == "learned" else Rule.from_json(rule_json or "")
        result = learner.run(inst, rule, cell.mode, cell.budget, seed, reference=truth, observer=observe)
        if not np.isfinite(result.area):
            raise learner.RuleOutputError("the learning curve is not finite")
        out.area, out.final_error = result.area, float(result.error[-1])
        if cell.mode == "control":
            out.normalized_return = learner.normalized_return(result.greedy_return, truth)
        out.probes = kept
        out.used_operator = bool(getattr(rule, "used_operator", False))
    except (CandidateFailure, learner.RuleOutputError, FloatingPointError) as exc:
        out.failure = str(exc)[-1000:]
        if kind == "learned" and failures is not None:
            with failures.get_lock():
                failures.value += 1
            remote = _STATE.pop("remote", None)
            if remote is not None:
                remote.close()
    out.seconds = time.monotonic() - start
    return out


def stop_sandbox_users(context: VerificationContext) -> None:
    """Kill every process of the sandbox users (rule workers left by finished pool processes).

    Workers whose parent exits also stop by themselves when their request pipe closes.
    """
    import subprocess
    for user in context.sandbox_users:
        subprocess.run(["pkill", "-KILL", "-u", user], check=False, capture_output=True)


def execute(context: VerificationContext, kind: str, rule_json: str | None, cells: list[Cell],
            probe_cells: frozenset[str] = frozenset()) -> list[RunOutcome]:
    """Run one rule on every (cell, seed) in parallel.

    Args:
        context: Evaluation context.
        kind: ``learned`` for the sandboxed learned rule, anything else for a symbolic rule.
        rule_json: ``Rule.to_json()`` of the symbolic rule.
        cells: Cells to run, each with its seeds.
        probe_cells: Cell ids whose first seed keeps fidelity probes.

    Returns:
        Outcomes in task order.

    Raises:
        EvaluationError: Infrastructure failure.
    """
    tasks = [(kind, rule_json, c, s, c.id in probe_cells and i == 0) for c in cells for i, s in enumerate(c.seeds)]
    if not tasks:
        return []
    workers = max(1, min(context.limits.workers, len(tasks)))
    _STATE["context"] = context
    ctx = mp.get_context("fork")
    lanes = ctx.Queue()
    for i in range(workers):
        lanes.put(i)
    failures = ctx.Value("i", 0)
    try:
        with ctx.Pool(workers, initializer=_init, initargs=(lanes, failures)) as pool:
            results = pool.map(_run, tasks, chunksize=1)
    except EvaluationError:
        raise
    except Exception as exc:  # noqa: BLE001 - a crash of the verifier's own processes
        raise EvaluationError(f"learner runs failed: {type(exc).__name__}: {exc}") from exc
    finally:
        stop_sandbox_users(context)
    return results

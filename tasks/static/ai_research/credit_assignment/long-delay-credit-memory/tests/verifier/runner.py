"""Train the submitted agent on one instance inside a slot, then evaluate its policy."""

from __future__ import annotations

import math
import os
import queue
import shutil
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from delay_lab.envs import InstanceEnv
from delay_lab.evaluation import evaluate
from delay_lab.instance import Instance
from delay_lab.types import BudgetExhausted
from verifier.config import Limits
from verifier.contracts import RunOutcome
from verifier.protocol import ProtocolError
from verifier.sandbox import Slot, Worker, resolve_user


class WorkerFailed(RuntimeError):
    """The worker crashed, was killed, or returned an error."""


class PolicyProxy:
    """The trained policy, living in the worker; implements ``reset`` and ``step`` for ``evaluate``."""

    def __init__(self, worker: Worker, timeout: float) -> None:
        self.worker, self.timeout = worker, timeout
        self.step_seconds: list[tuple[int, float]] = []

    def reset(self, num_envs: int) -> None:
        header, _ = self.worker.request({"cmd": "reset", "n": num_envs}, timeout=self.timeout)
        if not header.get("ok"):
            raise WorkerFailed(header.get("error", "policy reset failed"))

    def step(self, observations: np.ndarray, prev_actions: np.ndarray,
             prev_rewards: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        header, arrays = self.worker.request(
            {"cmd": "step"}, {"obs": observations, "prev_actions": prev_actions, "prev_rewards": prev_rewards},
            timeout=self.timeout)
        if not header.get("ok"):
            raise WorkerFailed(header.get("error", "policy step failed"))
        self.step_seconds.append((len(observations), float(header.get("seconds", math.nan))))
        return arrays.get("actions"), arrays.get("values")


@dataclass
class RunRequest:
    """One training run to perform."""

    instance_id: str
    instance: Instance
    seed: int
    env_seed: int
    eval_seed: int
    purpose: str = "score"


class Runner:
    """Runs requests on a pool of slots.

    Args:
        limits: Per-run limits.
        slots: Slots to run on; one run per slot at a time.
        python: The agent runtime's interpreter.
        worker_script: Path to ``worker.py``.
        library: Directory holding the reduced ``delay_lab`` for the worker.
        app: The submission's copy (holding ``delay_agent``), readable by the slot users.
        scratch: Root for per-run working directories.
    """

    def __init__(self, limits: Limits, slots: list[Slot], python: str, worker_script: Path, library: Path,
                 app: Path, scratch: Path) -> None:
        # Absolute paths: workers start in their own working directory. abspath keeps a venv's symlink.
        self.limits, self.python, self.worker_script = limits, os.path.abspath(python), Path(worker_script).absolute()
        self.library, self.app, self.scratch = Path(library).absolute(), Path(app).absolute(), Path(scratch).absolute()
        self.free: queue.Queue[Slot] = queue.Queue()
        for slot in slots:
            self.free.put(slot)
        self.slots = slots
        self._counter = 0
        self._lock = threading.Lock()

    def _workdir(self, slot: Slot) -> Path:
        with self._lock:
            self._counter += 1
            path = self.scratch / f"run-{self._counter:04d}"
        path.mkdir(mode=0o700, parents=True)
        if slot.user and os.geteuid() == 0:
            os.chown(path, *resolve_user(slot.user))
        return path

    def start(self, slot: Slot) -> tuple[Worker, Path]:
        workdir = self._workdir(slot)
        worker = Worker(self.python, self.worker_script, [self.app, self.library], workdir, slot,
                        self.limits.rss_bytes)
        return worker, workdir

    def run(self, request: RunRequest) -> RunOutcome:
        """Train and evaluate once; never raises for agent faults."""
        slot = self.free.get()
        try:
            return self._run(request, slot)
        finally:
            self.free.put(slot)

    def run_many(self, requests: list[RunRequest]) -> list[RunOutcome]:
        """Run requests concurrently, one per free slot, in order of the list."""
        if not requests:
            return []
        with ThreadPoolExecutor(max_workers=len(self.slots)) as pool:
            return list(pool.map(self.run, requests))

    def _run(self, request: RunRequest, slot: Slot) -> RunOutcome:
        inst, limits = request.instance, self.limits
        outcome = RunOutcome(request.instance_id, request.seed, "crash")
        worker, workdir = self.start(slot)
        started = time.monotonic()
        try:
            limit = limits.run_seconds(inst.max_episode_steps)
            worker.set_deadline(limit)
            env = InstanceEnv(inst, limits.num_envs, seed=request.env_seed, episode_budget=limits.episode_budget)
            spec = inst.spec(limits.num_envs, limits.episode_budget)
            worker.send({"cmd": "train", "seed": request.seed,
                         "spec": {"num_actions": spec.num_actions, "obs_dim": spec.obs_dim,
                                  "max_episode_steps": spec.max_episode_steps, "num_envs": spec.num_envs,
                                  "episode_budget": spec.episode_budget}})
            budget_hits = 0
            while True:
                header, arrays = worker.receive(timeout=limit + 30)
                op = header.get("op")
                if op == "reset":
                    worker.send({}, {"obs": env.reset()})
                elif op == "step":
                    try:
                        obs, rewards, dones = env.step(arrays.get("actions"))
                        worker.send({}, {"obs": obs, "rewards": rewards, "dones": dones})
                    except BudgetExhausted as exc:
                        budget_hits += 1
                        worker.send({"error": "budget", "message": str(exc)})
                    except (ValueError, TypeError) as exc:
                        worker.send({"error": f"invalid actions: {exc}"})
                elif op == "trained":
                    if not header.get("ok"):
                        raise WorkerFailed(header.get("error", "train returned no policy"))
                    break
                else:
                    raise WorkerFailed(header.get("error", f"unexpected frame {op!r}") + "\n"
                                       + str(header.get("trace", ""))[-1500:])
            train_seconds = time.monotonic() - started
            outcome.metrics.update(train_seconds=train_seconds, worker_train_seconds=header.get("seconds"),
                                   episodes_used=env.episodes_finished, budget_signals=budget_hits,
                                   time_limit=limit, max_episode_steps=inst.max_episode_steps)
            worker.clear_deadline()
            per_call = 20 * limits.step_seconds * limits.step_slack + 1.0
            eval_steps = math.ceil(limits.eval_episodes / limits.eval_envs) * inst.max_episode_steps
            worker.set_deadline(eval_steps * per_call + 120)
            proxy = PolicyProxy(worker, timeout=per_call + 60)
            result = evaluate(proxy, inst, episodes=limits.eval_episodes, num_envs=limits.eval_envs,
                              seed=request.eval_seed)
            full = [s for n, s in proxy.step_seconds if n == limits.eval_envs]
            outcome.status = "ok"
            outcome.normalized_return = float(result.normalized_return)
            outcome.metrics.update(
                mean_return=result.mean_return, stderr=result.stderr, normalized_stderr=result.normalized_stderr,
                sampled_mean_return=float(np.mean(result.sampled_returns)),
                decision_accuracy=result.decision_accuracy, decision_reached=result.decision_reached,
                accuracy_by_cue={str(k): v for k, v in result.accuracy_by_cue.items()},
                value_gap=result.value_gap, exact_gap=result.exact_gap,
                step_median=statistics.median(full) if full else math.nan,
                step_p90=float(np.percentile(full, 90)) if full else math.nan)
            outcome.returns = result.returns  # type: ignore[attr-defined]
        except (ProtocolError, WorkerFailed, ValueError, TypeError) as exc:
            killed = worker.usage.killed
            outcome.status = {"timeout": "timeout", "memory": "memory"}.get(killed, "crash")
            if isinstance(exc, ValueError) and not killed and "policy" in str(exc):
                outcome.status = "invalid"
            outcome.detail = f"{type(exc).__name__}: {exc}\n--- stderr ---\n{worker.stderr_tail()}"
        finally:
            worker.close()
            outcome.metrics.update(peak_rss=worker.usage.peak_rss, cpu_seconds=worker.usage.cpu_seconds,
                                   wall_seconds=time.monotonic() - started, slot=slot.index)
            shutil.rmtree(workdir, ignore_errors=True)
        return outcome


def solved(outcomes: list[RunOutcome], threshold: float) -> bool:
    """Median normalized return over seeds at or above the threshold (failed runs count as 0)."""
    values = [o.normalized_return if o.ok and math.isfinite(o.normalized_return) else 0.0 for o in outcomes]
    return bool(values) and statistics.median(values) >= threshold


def summarize(outcomes: list[RunOutcome]) -> dict[str, Any]:
    values = [o.normalized_return if o.ok and math.isfinite(o.normalized_return) else 0.0 for o in outcomes]
    return {"median": statistics.median(values) if values else 0.0, "values": values,
            "statuses": [o.status for o in outcomes]}

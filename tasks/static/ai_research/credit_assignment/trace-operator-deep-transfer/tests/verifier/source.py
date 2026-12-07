"""Exports of the submitted operator, cached by shape, and the shapes each part uses."""

from __future__ import annotations

import json
import os

from verifier.contracts import VerificationContext
from verifier.exported import Bundle
from verifier.sandbox import Exporter

TABULAR_SHAPE = {"windows": 8, "length": 256, "float": "float64"}
DEEP_SHAPE = {"windows": 16, "length": 100, "float": "float32"}
BENCHMARK = {"windows": 32, "length": 1000, "spec": {"num_actions": 8, "obs_shape": [64], "feature_dim": 64,
                                                     "gamma": 0.99}}


def platform() -> str:
    """The ``jax.export`` platform name of the backend trusted jobs run on (``cpu``, ``cuda``, ``rocm``)."""
    import jax

    backend = jax.default_backend()
    if backend != "gpu":
        return backend
    version = jax.devices()[0].client.platform_version.lower()
    return "rocm" if "rocm" in version else "cuda"


class OperatorSource:
    """Serialized operator programs, requested from the sandbox once per distinct shape."""

    def __init__(self, context: VerificationContext) -> None:
        limits = context.limits
        self.exporter = Exporter(worker=context.worker, library=context.library, app=context.app,
                                 scratch=context.scratch, user=context.sandbox_users[0] if context.sandbox_users else None,
                                 python=context.runtime_python, memory_bytes=limits.sandbox_memory_bytes,
                                 import_seconds=limits.import_seconds, export_seconds=limits.export_seconds)
        self.cache: dict[str, Bundle] = {}
        self.platform = platform()

    def bundle(self, spec: dict, seeds: int, windows: int, length: int, float_type: str) -> Bundle:
        """Programs for one spec and shape (raises ``CandidateFailure`` if tracing fails)."""
        meta = {"spec": {"num_actions": int(spec["num_actions"]), "obs_shape": [int(x) for x in spec["obs_shape"]],
                         "feature_dim": int(spec["feature_dim"]), "gamma": float(spec["gamma"])},
                "seeds": int(seeds), "windows": int(windows), "length": int(length), "float": float_type,
                "platform": self.platform}
        key = json.dumps(meta, sort_keys=True)
        if key not in self.cache:
            aux, blobs = self.exporter.export(meta)
            self.cache[key] = Bundle(tuple(aux), blobs, meta)
        return self.cache[key]

    def close(self) -> None:
        """Stop the sandbox worker."""
        self.exporter.close()


def cpus(limit: int) -> list[int]:
    """Cores available to trusted jobs, at most ``limit``."""
    return sorted(os.sched_getaffinity(0))[:limit]


def spec_of_tabular(instance_params: dict) -> dict:
    """The tabular ``EnvSpec`` of a stored case, as a dict."""
    from verifier.work import tabular_instance

    spec = tabular_instance(instance_params).spec
    return {"num_actions": spec.num_actions, "obs_shape": list(spec.obs_shape), "feature_dim": spec.feature_dim,
            "gamma": spec.gamma}


def spec_of_deep(instance_params: dict) -> dict:
    """The deep ``EnvSpec`` of a stored instance, as a dict."""
    from verifier.work import deep_env

    env = deep_env(instance_params)
    return {"num_actions": env.num_actions, "obs_shape": list(env.obs_shape), "feature_dim": 128, "gamma": 0.99}


def spec_of_safety(case: dict) -> dict:
    """The ``EnvSpec`` a safety case presents: tabular for plain cases, deep-like for disguised ones."""
    from verifier import safety

    mdp = safety.build(case["kind"], int(case["seed"]), case["params"])
    S, A = mdp.target.shape
    if case["tier"] == "plain":
        return {"num_actions": A, "obs_shape": [S], "feature_dim": S, "gamma": mdp.gamma}
    return {"num_actions": A, "obs_shape": [10, 10, int(case["params"]["channels"])], "feature_dim": 128,
            "gamma": mdp.gamma}


def job_paths(context: VerificationContext) -> list[str]:
    """Import paths of trusted job processes: the trusted library, then the verifier package's parent."""
    from pathlib import Path

    return [str(context.library), str(Path(__file__).resolve().parents[1])]


def run_trusted(context: VerificationContext, jobs: list, accelerator: bool = False) -> list:
    """Run jobs on this machine: one per core on CPU; one at a time on a GPU when ``accelerator`` is set."""
    from verifier.jobs import run_jobs

    on_gpu = accelerator and platform() != "cpu"
    workers = 1 if on_gpu else context.limits.workers
    return run_jobs(jobs, job_paths(context), workers, cpus(workers))

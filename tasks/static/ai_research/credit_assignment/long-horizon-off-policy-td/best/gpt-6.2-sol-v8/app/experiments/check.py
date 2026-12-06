"""Verify driver equivalence and time the mandatory A=8, k=64 workload."""

from __future__ import annotations

from dataclasses import replace
import json
import pickle
import resource
from time import process_time

import numpy as np

from credit_lab import envs, runner
from credit_lab.references import reference
from credit_lab.types import EnvSpec, Episode
from td_learner import make_learner

from experiments.cases import Case
from experiments.run import Protocol


def check_driver() -> None:
    instance = envs.key_door(20, 2, 0.1, 0.99, 0.6, "tile")
    for mode in ("evaluation", "control"):
        protocol = Protocol(Case("driver_check", instance, 3000, mode))
        for factory in (reference("retrace"), make_learner):
            actual = runner.run(instance, factory, mode, 3000, 7)
            cached = protocol.run(factory, 7, 3000)
            assert not actual.diverged and not cached["failure"]
            np.testing.assert_array_equal(actual.steps, cached["steps"])
            expected = actual.metric
            if mode == "control":
                optimal, uniform = actual.reference_returns
                expected = (expected - uniform) / (optimal - uniform)
            np.testing.assert_array_equal(expected, cached["metrics"])


def batch_data(size: int, random_walk: bool) -> list[Episode]:
    rng = np.random.default_rng(587)
    behavior = np.full((1001, 8), 0.125)
    target = np.tile([0.86, *([0.02] * 7)], (1001, 1))
    state_feature = rng.normal(size=(size, 1, 64))
    state_feature /= np.linalg.norm(state_feature, axis=-1, keepdims=True)
    values = np.repeat(state_feature, 8, axis=1)
    index = np.tile(np.arange(512, dtype=np.int32).reshape(1, 8, 64), (size, 1, 1))
    result = []
    for episode in range(16):
        rows = (rng.integers(0, size, 1001) if random_walk else slice(episode * 1001, (episode + 1) * 1001))
        result.append(Episode(index[rows], values[rows], behavior, target, rng.integers(0, 8, 1000),
                              rng.standard_normal(1000), np.full(1000, 0.999)))
    return result


def time_batch(random_walk: bool) -> dict:
    spec = EnvSpec(8, 512, 64, 0.999, 30)
    evaluation = batch_data(4096 if random_walk else 16 * 1001, random_walk)
    control = [replace(episode, target_probs=None) for episode in evaluation]
    timings: dict = {}
    bench = {"tree_backup": (reference("tree_backup"), "evaluation", evaluation),
             "evaluation": (make_learner, "evaluation", evaluation),
             "control": (make_learner, "control", control)}
    for name, (factory, mode, batch) in bench.items():
        runs = []
        for _ in range(3):
            learner = factory(spec, mode)
            samples = []
            for _ in range(1 if name == "tree_backup" else 3):
                start = process_time()
                learner.update(batch)
                samples.append(process_time() - start)
            runs.append(samples)
        timings[name] = runs
        if name != "tree_backup":
            start = process_time()
            payload = pickle.dumps(learner)
            pickle_seconds = process_time() - start
            query = batch[0]
            start = process_time()
            result = learner.q_values(query.feature_index, query.feature_value)
            query_seconds = process_time() - start
            assert np.all(np.isfinite(result)) and pickle.dumps(learner) == payload
            timings[name + "_operations"] = {"pickle_seconds": pickle_seconds,
                "query_seconds": query_seconds, "pickle_mib": len(payload) / 2**20}
    return timings


if __name__ == "__main__":
    check_driver()
    results = {"driver_equivalent": True, "unique_chain_packets": time_batch(False),
               "revisited_high_bandwidth": time_batch(True),
               "peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024}
    print(json.dumps(results, indent=2))

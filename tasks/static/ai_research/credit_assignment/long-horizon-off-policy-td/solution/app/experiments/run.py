"""Tune and compare the unmodified references under the credit_lab driver protocol."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
import gzip
import json
from pathlib import Path
from typing import Any

import numpy as np

from credit_lab import exact, runner
from credit_lab.references import REFERENCES, reference
from credit_lab.sampling import sample_episodes, sample_trajectories, sensor_noise
from credit_lab.types import Episode
from td_learner import Learner, make_learner
from td_learner.projection import fit

from experiments.cases import Case, cases

SCREEN_SEED = 101
SELECTION_SEED = 313
TEST_SEEDS = (11, 29, 71)
CHECKPOINTS = 20
ABLATIONS = {"key_tab150", "key_tile", "key_rand", "key_rand_noise", "umb_rand",
             "umb_tile", "chain_tab30k", "sparse_tab", "two_state", "hidden_mix"}
FEEDBACK_CASES = {"two_state", "baird", "hidden_mix"}
EXOGENOUS_CASES = {"key_alias_exo", "umb_tile_exo", "key_alias_exo8", "key_alias_exo64", "chain_alias_exo"}
IMPLEMENTATION = "omr-memory-10"


def candidates(case: Case, name: str) -> list[dict[str, Any]]:
    default = asdict(REFERENCES[name][0])
    squared_norm = np.sum(case.instance.features.value**2, axis=-1)
    unit = max(float(squared_norm.max()), 1e-12)
    slots = case.instance.features.max_active
    if name == "lstd":
        if case.instance.features.dim > 4096:
            return []
        if case.random_counterexample:
            return [default, {**default, "lam": 0.9}]
        grid = [{"lam": lam, "ridge": ridge * unit, "retrace": clip}
                for lam, ridge, clip in [(0, 1e-6, False), (0.5, 1e-4, False),
                                         (0.9, 1e-6, False), (0.99, 1e-6, True)]]
    elif name == "gq":
        grid = [{"alpha": alpha / unit, "beta": beta / unit, "lam": lam}
                for alpha, beta, lam in [(0.2, 0.1, 0), (0.08, 0.4, 0), (0.15, 0.1, 0.85),
                                        (0.03, 0.2, 0.97), (0.005, 0.03, 0.9)]]
    elif name == "emphatic":
        grid = [{"alpha": alpha / unit, "lam": lam}
                for alpha, lam in [(0.05, 0), (0.03, 0.9), (0.003, 0.95),
                                   (0.001, 0.5), (0.00003, 0.9)]]
    elif name == "target_network":
        grid = [{"alpha": alpha, "lam": lam, "epochs": epochs, "sync_every": sync, "ridge": ridge}
                for alpha, lam, epochs, sync, ridge in [(0.8 / slots, 0.95, 10, 1, 1e-5),
                      (0.4 / slots, 0.99, 14, 1, 1e-6), (0.8 / slots, 0.0, 10, 1, 1e-5),
                      (0.2 / slots, 1.0, 8, 4, 1e-4)]]
    else:
        grid = [{"alpha": alpha / unit, "lam": lam}
                for alpha, lam in [(0.75, 0.0), (0.55, 0.8), (0.35, 0.97),
                                   (0.10, 1.0), (0.015, 0.5)]]
        if name == "rbis":
            grid = [{**default, **params} for params in grid]
    return list({json.dumps(params, sort_keys=True): params for params in [default, *grid]}.values())


class Protocol:
    """Same sampling, steps, exact metrics and divergence as runner.run, plus weight norms.

    Evaluation caches only compact trajectories, never environment tables in the learner.
    A naturally truncated final batch is not split, just as in runner.run.
    """

    def __init__(self, case: Case):
        self.case = case
        self.instance = case.instance
        self.features = self.instance.features
        self.truth = exact.evaluation_truth(self.instance) if case.mode == "evaluation" else None
        self.returns = None
        if case.mode == "control":
            mdp = self.instance.mdp
            gamma = self.instance.gamma
            self.returns = (exact.policy_return(mdp, exact.greedy(exact.q_star(mdp, gamma)), gamma),
                            exact.policy_return(mdp, np.full_like(self.instance.target,
                                                                1.0 / mdp.num_actions), gamma))
        self.scale = runner.value_scale(self.truth, self.returns)
        self.behavior = self.instance.behavior()
        self.cache: dict[tuple[int, int], list] = {}

    def stream(self, seed: int, budget: int, q: Callable[[], np.ndarray]) -> Iterator[list[Episode]]:
        rng = np.random.default_rng(seed)
        if self.case.mode == "control":
            while True:
                behavior = self.instance.behavior(exact.greedy(q()))
                yield sample_episodes(self.instance, behavior, None, runner.BATCH_EPISODES, rng)
        stream_key = (seed, budget)
        if stream_key not in self.cache:
            trajectories = self.cache[stream_key] = []
            steps = 0
            while steps < budget:
                new = sample_trajectories(self.instance, self.behavior, runner.BATCH_EPISODES, rng)
                steps += sum(len(actions) for _, actions, _, _ in new)
                # sensor noise is drawn once per stream, so every learner sees the same observations
                noise = [sensor_noise(self.instance, state, rng) for state, _, _, _ in new]
                trajectories.append((new, noise))
        for batch, noise in self.cache[stream_key]:
            yield [Episode(self.features.index[state],
                           self.features.value[state] + (0.0 if e is None else e[:, None, :]),
                           self.behavior[state], self.instance.target[state], actions, rewards, discount)
                   for (state, actions, rewards, discount), e in zip(batch, noise)]

    def run(self, factory: Callable, seed: int, budget: int) -> dict:
        learner = factory(runner.env_spec(self.instance, seed), self.case.mode)
        q = learner.q_values(self.features.index, self.features.value)
        marks = np.linspace(budget / CHECKPOINTS, budget, CHECKPOINTS).astype(np.int64)
        peak = float(np.linalg.norm(learner.theta))
        metrics, steps = [], []
        consumed = 0
        failure = "diverged" if runner.divergent(q, self.scale, updated=False) else None
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            for batch in self.stream(seed, budget, lambda: q):
                if failure:
                    break
                try:
                    learner.update(batch)
                    q = learner.q_values(self.features.index, self.features.value)
                except (np.linalg.LinAlgError, FloatingPointError) as exc:
                    failure = type(exc).__name__
                    break
                norm = float(np.linalg.norm(learner.theta))
                peak = max(peak, norm) if np.isfinite(norm) else float("inf")
                if runner.divergent(q, self.scale):
                    failure = "diverged"
                    break
                consumed += sum(ep.length for ep in batch)
                if consumed >= marks[len(metrics)]:
                    if self.truth is not None:
                        metric = exact.excess_error(q, self.truth)
                    else:
                        optimal, uniform = self.returns
                        actual = exact.policy_return(self.instance.mdp, exact.greedy(q), self.instance.gamma)
                        metric = (actual - uniform) / (optimal - uniform)
                    while len(metrics) < len(marks) and consumed >= marks[len(metrics)]:
                        metrics.append(float(metric))
                        steps.append(consumed)
                if len(metrics) == len(marks):
                    break
        assert failure or len(metrics) == len(marks), (seed, budget, consumed)
        return {"seed": seed, "metrics": metrics, "steps": steps,
                "failure": failure, "peak_norm": peak if np.isfinite(peak) else None}


def screening_steps(case: Case) -> int:
    return min(20_000, max(8000, case.steps // 5))


def score(run: dict, case: Case) -> float:
    if run["failure"]:
        return float("inf")
    if case.mode == "control":
        return -run["metrics"][-1]
    if case.instance.family == "counterexample":
        return max(run["metrics"][-5:])
    return float(np.mean(run["metrics"]))


def serial_score(run: dict, case: Case) -> float | None:
    result = score(run, case)
    return result if np.isfinite(result) else None


def json_tree(value):
    """Preserve infinite configuration fields (e.g. uncapped emphatic follow-on)."""
    if isinstance(value, dict):
        return {key: json_tree(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_tree(item) for item in value]
    if isinstance(value, np.generic):
        return json_tree(value.item())
    if isinstance(value, float) and not np.isfinite(value):
        return str(value)
    return value


def ablated(spec, mode, name):
    learner = make_learner(spec, mode)
    if name == "raw_rewards":
        learner.reward_regularization = False
    elif name == "one_backup":
        learner.one_backup = True
    elif name == "no_set_aside":
        learner.detector.enabled = False
    return learner


class ProjectedFeedback(Learner):
    """Same stats and fit, but bootstrap each batch from the projected readout."""

    def update(self, episodes) -> None:
        if not self.ingest(episodes):
            return
        reward, continuation = self.model.estimate(regularize=True)
        size = self.model.size
        prediction = self.q_values(self.model.index[:size], self.model.features[:size])
        bootstrap = (self.model.policy[:size] * prediction).sum(axis=1)
        labels = reward.ravel() + continuation @ bootstrap
        rows = np.flatnonzero(self.model.count[:len(labels)])
        index = self.model.index.reshape(-1, self.model.slots)[rows]
        values = self.model.features.reshape(-1, self.model.slots)[rows]
        self.theta = fit(index, values, self.model.count[rows], labels[rows], self.theta)


def learner_runs(protocol: Protocol, result: dict, seeds: tuple[int, ...]) -> None:
    case = protocol.case
    result["implementation"] = IMPLEMENTATION
    result["runs"]["resolvent"] = [protocol.run(make_learner, seed, case.steps) for seed in seeds]
    if case.key in ABLATIONS and case.mode == "evaluation":
        for name in ("raw_rewards", "one_backup"):
            result["runs"][name] = [protocol.run(lambda spec, mode: ablated(spec, mode, name),
                                                  seed, case.steps) for seed in seeds]
    if case.key in EXOGENOUS_CASES and case.mode == "evaluation":
        result["runs"]["no_set_aside"] = [protocol.run(lambda spec, mode: ablated(spec, mode, "no_set_aside"),
                                                        seed, case.steps) for seed in seeds]
    if case.key in FEEDBACK_CASES and case.mode == "evaluation":
        result["runs"]["projected_feedback"] = [protocol.run(ProjectedFeedback, seed, case.steps) for seed in seeds]


def write_record(result: dict, filename: Path) -> None:
    temporary = filename.with_suffix(".tmp")
    with gzip.open(temporary, "wt", encoding="utf-8") as handle:
        json.dump(json_tree(result), handle, allow_nan=False, separators=(",", ":"))
    temporary.replace(filename)


def refresh(case: Case, output: Path) -> None:
    filename = output / f"{case.mode}-{case.key}.json.gz"
    if not filename.is_file():
        return
    with gzip.open(filename, "rt", encoding="utf-8") as handle:
        result = json.load(handle)
    if result.get("implementation") == IMPLEMENTATION:
        return
    seeds = tuple(run["seed"] for run in result["runs"]["resolvent"])
    learner_runs(Protocol(case), result, seeds)
    write_record(result, filename)
    print(f"{case.mode:10s} {case.key:18s} learner refreshed", flush=True)


def experiment(case: Case, output: Path, seeds: tuple[int, ...], finalists: int) -> None:
    protocol = Protocol(case)
    result = {"case": case.key, "mode": case.mode, "budget": case.steps, "name": case.instance.name,
              "family": case.instance.family, "params": case.instance.params,
              "feature": case.instance.features.kind, "dim": case.instance.features.dim,
              "states": case.instance.mdp.num_states, "actions": case.instance.mdp.num_actions,
              "returns": protocol.returns,
              "best_error": None if protocol.truth is None else protocol.truth.best_error,
              "scale": protocol.scale, "settings": {}, "selection": {}, "screen": {}, "runs": {}}
    for name in REFERENCES:
        configs = candidates(case, name)
        if not configs:
            continue
        screen = [(params, protocol.run(reference(name, **params), SCREEN_SEED, screening_steps(case)))
                  for params in configs]
        ranked = sorted(screen, key=lambda entry: score(entry[1], case))
        keep = len(ranked) if case.random_counterexample and name == "lstd" else finalists
        full = [(params, protocol.run(reference(name, **params), SELECTION_SEED, case.steps))
                for params, _ in ranked[:keep]]
        params, chosen = min(full, key=lambda entry: score(entry[1], case))
        result["screen"][name] = [{"params": kwargs, "score": serial_score(run, case),
                                   "default": kwargs == asdict(REFERENCES[name][0])}
                                  for kwargs, run in screen]
        result["selection"][name] = [{"params": kwargs, "score": serial_score(run, case)}
                                      for kwargs, run in full]
        result["settings"][name] = {"params": params, "score": serial_score(chosen, case)}
        result["runs"][name] = [protocol.run(reference(name, **params), seed, case.steps) for seed in seeds]
    selectable = [(entry["score"], name) for name, entry in result["settings"].items()
                  if entry["score"] is not None and (not case.random_counterexample or name == "lstd")]
    if selectable:
        _, strongest = min(selectable)
        result["best"] = strongest
    learner_runs(protocol, result, seeds)
    write_record(result, output / f"{case.mode}-{case.key}.json.gz")
    print(f"{case.mode:10s} {case.key:18s} complete", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("experiments/results"))
    parser.add_argument("--match", default="", help="Comma-separated case keys, or all if empty")
    parser.add_argument("--mode", choices=("evaluation", "control"))
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--finalists", type=int, default=2)
    parser.add_argument("--seeds", type=int, nargs="+", default=TEST_SEEDS)
    parser.add_argument("--skip-existing", action="store_true")
    parser.add_argument("--refresh-learner", action="store_true", help="Recompute older learner curves, keeping reference records")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    selected = [case for case in cases() if (not args.match or case.key in args.match.split(","))
                and (args.mode is None or args.mode == case.mode)
                and (not args.skip_existing or not (args.out / f"{case.mode}-{case.key}.json.gz").exists())]
    priority = ("baird", "two_state", "rnd0", "kolter", "rnd7", "rnd23", "hidden_mix", "rare_exit",
                "censored", "key_tab150", "chain_tab50", "key_tile", "chain_tab30k", "sparse_tab")
    selected.sort(key=lambda case: (priority.index(case.key) if case.key in priority else len(priority)))
    if args.refresh_learner:
        for case in selected:
            refresh(case, args.out)
        return
    if args.jobs == 1:
        for case in selected:
            experiment(case, args.out, args.seeds, args.finalists)
    else:
        with ProcessPoolExecutor(max_workers=args.jobs) as processes:
            futures = [processes.submit(experiment, case, args.out, args.seeds, args.finalists)
                       for case in selected]
            for future in as_completed(futures):
                future.result()


if __name__ == "__main__":
    main()

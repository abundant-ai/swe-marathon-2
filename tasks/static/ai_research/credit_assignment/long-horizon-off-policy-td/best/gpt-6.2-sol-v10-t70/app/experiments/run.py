"""Run the credit_lab protocol with shared evaluation batches and weight diagnostics."""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from credit_lab import exact, runner
from credit_lab.references import reference
from credit_lab.references.least_squares import MAX_DIM
from credit_lab.sampling import sample_episodes
from experiments import ablations, replay
from experiments.suite import TEST_SEEDS, SELECTION_SEED, cases, grid
from td_learner import make_learner
from td_learner.learner import Learner


LEARNER_REVISION = "terminal-strata"


def factory(spec, mode, name, setting):
    if name == "EBD":
        return make_learner(spec, mode)
    if name == "feedback":
        return ablations.ProjectedFeedback(spec, mode)
    if name in ablations.SETTINGS:
        return Learner(spec, mode, **ablations.SETTINGS[name])
    return replay.wrap(reference(name, **setting)(spec, mode), name, spec)


@dataclass
class Trial:
    learner: object
    q: np.ndarray
    metric: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    peak: float = 0.0
    diverged: bool = False

    def result(self, budget):
        marks = np.linspace(budget / 20, budget, 20).astype(np.int64)
        return {"steps": self.steps + marks[len(self.steps):].tolist(),
                "metric": self.metric + [None] * (20 - len(self.metric)),
                "peak_theta": self.peak if np.isfinite(self.peak) else None,
                "diverged": self.diverged}


def measure(instance, mode):
    if mode == "evaluation":
        return exact.evaluation_truth(instance), None
    optimal = exact.greedy(exact.q_star(instance.mdp, instance.gamma))
    uniform = np.full_like(optimal, 1.0 / instance.mdp.num_actions)
    return None, tuple(exact.policy_return(instance.mdp, policy, instance.gamma)
                       for policy in (optimal, uniform))


def run_group(case, configurations, budget, seed, truth, returns):
    """Check divergence after every update, including updates without checkpoints."""
    if case.mode == "control" and len(configurations) > 1:
        return [run_group(case, [config], budget, seed, truth, returns)[0]
                for config in configurations]
    instance, mode = case.instance, case.mode
    feats = instance.features
    scale = runner.value_scale(truth, returns)
    spec = runner.env_spec(instance, seed)
    trials = []
    for name, setting in configurations:
        learner = factory(spec, mode, name, setting)
        values = learner.q_values(feats.index, feats.value)
        trials.append(Trial(learner, values, diverged=runner.divergent(values, scale, updated=False)))
    marks = np.linspace(budget / 20, budget, 20).astype(np.int64)
    rng = np.random.default_rng(seed)
    behavior = instance.behavior()
    steps_done = 0
    mark = 0
    while mark < marks.size and any(not trial.diverged for trial in trials):
        if mode == "evaluation":
            batch = sample_episodes(instance, behavior, instance.target, runner.BATCH_EPISODES, rng)
        else:
            policy = exact.greedy(trials[0].q)
            batch = sample_episodes(instance, instance.behavior(policy), None, runner.BATCH_EPISODES, rng)
        steps_done += sum(episode.length for episode in batch)
        next_mark = int(np.searchsorted(marks, steps_done, side="right"))
        for trial in trials:
            if trial.diverged:
                continue
            with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                try:
                    trial.learner.update(batch)
                except np.linalg.LinAlgError:
                    trial.diverged = True
                    continue
                theta = trial.learner.theta
                norm = float(np.sqrt(np.einsum("i,i->", theta, theta)))
                trial.peak = max(trial.peak, norm) if np.isfinite(norm) else float("inf")
                trial.q = trial.learner.q_values(feats.index, feats.value)
            trial.diverged = runner.divergent(trial.q, scale)
            if trial.diverged or next_mark == mark:
                continue
            if mode == "evaluation":
                metric = exact.excess_error(trial.q, truth)
            else:
                optimal, uniform = returns
                reward = exact.policy_return(instance.mdp, exact.greedy(trial.q), instance.gamma)
                metric = (reward - uniform) / (optimal - uniform) if optimal > uniform else 0.0
            trial.metric.extend([metric] * (next_mark - mark))
            trial.steps.extend([steps_done] * (next_mark - mark))
        mark = next_mark
    return [trial.result(budget) for trial in trials]


def criterion(case, result):
    if result["diverged"]:
        return float("inf")
    curve = result["metric"]
    if case.mode == "control":
        return -curve[-1] - 1e-10 * np.mean(curve)
    if case.instance.family == "counterexample":
        return max(curve[-5:])
    return float(np.mean(curve))


def tune(case, budget, truth, returns, full_promote):
    candidates = grid(case.instance)
    ineligible = {}
    if case.instance.features.dim > MAX_DIM:
        del candidates["lstd"]
        ineligible["lstd"] = "feature_dim exceeds the reference's 4096 limit"
    settings = [(name, setting) for name, options in candidates.items() for setting in options]
    screen_budget = min(budget, max(8000, budget // 5))
    outcomes = run_group(case, settings, screen_budget, SELECTION_SEED, truth, returns)
    screened = {name: [] for name in candidates}
    for (name, setting), outcome in zip(settings, outcomes):
        screened[name].append({"setting": setting, **outcome})

    promoted = []
    for name, rows in screened.items():
        order = sorted(range(len(rows)), key=lambda pos: criterion(case, rows[pos]))
        indexes = [pos for pos in order if not rows[pos]["diverged"]][:full_promote]
        if case.restricted_lstd and name == "lstd":
            indexes = list(dict.fromkeys([0, 1] + indexes))
        promoted.extend((name, rows[pos]["setting"]) for pos in indexes if not rows[pos]["diverged"])
    final_outcomes = run_group(case, promoted, budget, SELECTION_SEED, truth, returns)
    selection = {name: [] for name in candidates}
    chosen = {}
    scores = {}
    restricted = []
    for (name, setting), outcome in zip(promoted, final_outcomes):
        selection[name].append({"setting": setting, **outcome})
        score = criterion(case, outcome)
        if np.isfinite(score) and (name not in scores or score < scores[name]):
            scores[name] = score
            chosen[name] = setting
        if case.restricted_lstd and name == "lstd" and setting in ({}, {"lam": 0.9}):
            if np.isfinite(score):
                restricted.append((score, setting))
    champion = min(scores, key=scores.get) if scores else None
    if case.restricted_lstd:
        if restricted:
            _, chosen["lstd_criterion"] = min(restricted, key=lambda item: item[0])
            champion = "lstd_criterion"
        else:
            champion = None
    return chosen, champion, dict(screen_budget=screen_budget, screened=screened, selection=selection,
                                  ineligible=ineligible, scores=scores)


def compare(case, budget, seeds, full_promote):
    truth, returns = measure(case.instance, case.mode)
    chosen, champion, audit = tune(case, budget, truth, returns, full_promote)
    settings = list(chosen.items()) + [("EBD", {})]
    settings += [(name, {}) for name in ablations.names(case)]
    training_settings = [("lstd" if name == "lstd_criterion" else name, setting) for name, setting in settings]
    compared = {name: [] for name, setting in settings}
    for seed in seeds:
        outcomes = run_group(case, training_settings, budget, seed, truth, returns)
        for (name, setting), outcome in zip(settings, outcomes):
            compared[name].append(outcome)
    return dict(name=case.name, mode=case.mode, group=case.group, budget=budget,
                instance=case.instance.name, params=case.instance.params,
                family=case.instance.family, features=case.instance.features.kind,
                dimension=case.instance.features.dim, state_actions=case.instance.mdp.num_states *
                case.instance.mdp.num_actions, seeds=seeds, selection_seed=SELECTION_SEED,
                returns=returns, truth_scale=truth.scale if truth else None,
                best_fit_error=truth.best_error if truth else None, chosen=chosen, champion=champion,
                compared=compared, learner_revision=LEARNER_REVISION, reference_engine=replay.engine(), **audit)


def save(path, result):
    temp = path.with_suffix(".part")
    with gzip.open(temp, "wt", encoding="utf-8") as stream:
        json.dump(result, stream, separators=(",", ":"), allow_nan=False)
    temp.replace(path)


def refresh(case, path):
    """Reuse independent reference trials after an EBD revision; replay the exact seeds."""
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        result = json.load(stream)
    names = ["EBD", *ablations.names(case)]
    if result.get("learner_revision") == LEARNER_REVISION:
        names = [name for name in names if name not in result["compared"]]
    if not names:
        return case.name
    truth, returns = measure(case.instance, case.mode)
    for name in names:
        result["compared"][name] = []
    for seed in result["seeds"]:
        outcomes = run_group(case, [(name, {}) for name in names], result["budget"], seed, truth, returns)
        for name, outcome in zip(names, outcomes):
            result["compared"][name].append(outcome)
    result["learner_revision"] = LEARNER_REVISION
    save(path, result)
    return case.name


def worker(case, output, budget, seeds, full_promote):
    result = compare(case, budget, seeds, full_promote)
    save(output / f"{case.name}.json.gz", result)
    return case.name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="+", help="case names or group names: public, stress, axes, matrix, control")
    parser.add_argument("--out", type=Path, default=Path("experiments/runs"))
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--cap", type=int, help="optional debug budget cap")
    parser.add_argument("--skip-existing", action="store_true")
    parser.add_argument("--promote", type=int, default=2)
    parser.add_argument("--refresh-ebd", action="store_true", help="refresh EBD on existing trials only")
    parser.add_argument("--compiled", action="store_true", help="use verified optional C99 reference replay")
    args = parser.parse_args()
    available = cases()
    requested = args.only or ["public", "stress", "axes", "matrix", "control"]
    names = list(dict.fromkeys(name for query in requested for name, case in available.items()
                               if query in (name, case.group)))
    if not names:
        parser.error("no case or group matches --only")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.refresh_ebd:
        task = refresh
        jobs = [(available[name], args.out / f"{name}.json.gz") for name in names
                if (args.out / f"{name}.json.gz").is_file()]
    else:
        task = worker
        jobs = [(available[name], args.out, min(args.cap or available[name].budget, available[name].budget),
                 TEST_SEEDS, args.promote) for name in names
                if not (args.skip_existing and (args.out / f"{name}.json.gz").is_file())]
    with TemporaryDirectory(prefix="ebd-run-") as temporary:
        library = replay.compile_replay(temporary) if args.compiled else None
        if args.jobs == 1:
            replay.activate_replay(library)
            for job in jobs:
                print(task(*job), flush=True)
        else:
            with ProcessPoolExecutor(max_workers=args.jobs, initializer=replay.activate_replay,
                                     initargs=(library,)) as executor:
                outstanding = [executor.submit(task, *job) for job in jobs]
                for future in as_completed(outstanding):
                    print(future.result(), flush=True)


if __name__ == "__main__":
    main()

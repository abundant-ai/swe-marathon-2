"""Meta-train the trace network with antithetic evolution strategies on the training families.

Each generation draws a few instances from a fixed pool sampled from the small
end of the five training families, runs the fixed tabular learner with every
perturbed network on the same seeds, and scores a network by the mean log ratio
of its error area to that of Retrace(0.9) on the same instance and seed. The
update uses centered ranks.

    python -m rule_discovery.meta_train --generations 15 --pool 16 --out /tmp/quick.npz   # about 4 minutes, one core
    python -m rule_discovery.meta_train                                            # the submitted run
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from rulelab import envs, exact, learner, references
from rulelab.mdp import Instance

from rule_discovery import model


@dataclass(frozen=True)
class Task:
    """One training instance with its exact solution and the baseline's area per seed."""

    instance: Instance
    truth: exact.Truth
    budget: int
    baseline: dict[int, float]


def sample_instance(rng: np.random.Generator) -> Instance:
    """One instance from the small end of a random training family."""
    family = rng.choice(list(envs.FAMILIES))
    common = dict(gamma=float(rng.choice([0.95, 0.99, 0.999])), epsilon=float(rng.uniform(0.1, 0.6)),
                  favor=float(rng.uniform(0.3, 0.7)), seed=int(rng.integers(1 << 30)))
    if family == "key_door":
        params = dict(length=int(rng.integers(10, 60)), n_distractors=int(rng.integers(1, 7)),
                      noise=float(rng.uniform(0, 0.3)))
    elif family == "umbrella":
        params = dict(length=int(rng.integers(10, 60)), noise=float(rng.uniform(0, 0.5)))
    elif family == "discount_chain":
        params = dict(n_chains=int(rng.integers(2, 9)), delay=int(rng.integers(5, 60)))
    elif family == "distractor_corridor":
        params = dict(length=int(rng.integers(10, 60)), n_actions=int(rng.integers(2, 9)),
                      noise=float(rng.uniform(0, 0.3)))
    else:
        params = dict(num_states=int(rng.integers(20, 100)), num_actions=int(rng.integers(2, 7)),
                      noise=float(rng.uniform(0, 0.3)))
    return envs.make(str(family), **params, **common)


def make_pool(size: int, seeds: tuple[int, ...], budget: int, rng: np.random.Generator) -> list[Task]:
    """Instances with exact solutions and baseline areas on every seed."""
    baseline = references.reference("retrace", lam=0.9)
    pool = []
    for _ in range(size):
        inst = sample_instance(rng)
        truth = exact.truth(inst, "evaluation")
        areas = {s: learner.run(inst, baseline, "evaluation", budget, s, reference=truth).area for s in seeds}
        pool.append(Task(inst, truth, budget, areas))
    return pool


def fitness(theta: np.ndarray, tasks: list[Task], seed: int) -> float:
    """Negative mean log area ratio against the baseline (higher is better)."""
    rule = model.LearnedTraceRule(theta)
    logs = []
    for task in tasks:
        area = learner.run(task.instance, rule, "evaluation", task.budget, seed, reference=task.truth).area
        logs.append(np.log((area + 1e-3) / (task.baseline[seed] + 1e-3)))
    return -float(np.mean(logs))


def centered_ranks(x: np.ndarray) -> np.ndarray:
    """Ranks scaled to [-0.5, 0.5]."""
    ranks = np.empty(len(x))
    ranks[np.argsort(x)] = np.arange(len(x))
    return ranks / (len(x) - 1) - 0.5


def train(generations: int, pairs: int, per_generation: int, sigma: float, lr: float, pool_size: int,
          budget: int, seed: int, log: Path | None, eval_every: int = 5,
          snapshots: tuple[int, ...] = (), snapshot_dir: Path | None = None) -> tuple[np.ndarray, list[dict]]:
    """Run ES and return the final parameters and the per-generation log.

    Every ``eval_every`` generations (and after the last one) the current center is scored on a fixed
    validation set, the first 8 pool instances on seed 1, without drawing from the training random stream,
    so logging does not change the trajectory. The center after each generation count in ``snapshots`` is
    saved to ``snapshot_dir/generation_<n>.npz``.
    """
    rng = np.random.default_rng(seed)
    seeds = (1, 2, 3)
    pool = make_pool(pool_size, seeds, budget, rng)
    theta = model.init_theta(rng)
    m, v = np.zeros_like(theta), np.zeros_like(theta)
    history = []
    started = time.time()
    if snapshot_dir is not None and 0 in snapshots:
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        model.save(theta, snapshot_dir / "generation_0.npz")
    for gen in range(generations):
        tasks = [pool[i] for i in rng.choice(len(pool), per_generation, replace=False)]
        run_seed = int(rng.choice(seeds))
        eps = rng.normal(size=(pairs, theta.size))
        scores = np.array([[fitness(theta + sigma * e, tasks, run_seed), fitness(theta - sigma * e, tasks, run_seed)]
                           for e in eps])
        ranks = centered_ranks(scores.ravel()).reshape(scores.shape)
        grad = ((ranks[:, 0] - ranks[:, 1])[:, None] * eps).sum(0) / (2 * pairs * sigma)
        m = 0.9 * m + 0.1 * grad
        v = 0.999 * v + 0.001 * grad**2
        theta = theta + lr * (m / (1 - 0.9 ** (gen + 1))) / (np.sqrt(v / (1 - 0.999 ** (gen + 1))) + 1e-8)
        record = {"generation": gen, "meta_loss": -float(scores.mean()), "best": -float(scores.max()),
                  "seconds": time.time() - started}
        if gen % eval_every == 0 or gen == generations - 1:
            record["validation_meta_loss"] = -fitness(theta, pool[:8], seeds[0])
        history.append(record)
        if snapshot_dir is not None and gen + 1 in snapshots:
            snapshot_dir.mkdir(parents=True, exist_ok=True)
            model.save(theta, snapshot_dir / f"generation_{gen + 1}.npz")
        print(json.dumps(record), flush=True)
        if log is not None:
            log.write_text(json.dumps(history, indent=1))
    return theta, history


def main() -> None:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--generations", type=int, default=40)
    parser.add_argument("--pairs", type=int, default=8)
    parser.add_argument("--per-generation", type=int, default=6)
    parser.add_argument("--sigma", type=float, default=0.05)
    parser.add_argument("--lr", type=float, default=0.02)
    parser.add_argument("--pool", type=int, default=40)
    parser.add_argument("--budget", type=int, default=40_000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--out", type=Path, default=model.PARAMS_FILE)
    parser.add_argument("--log", type=Path, default=None)
    parser.add_argument("--eval-every", type=int, default=5)
    parser.add_argument("--snapshots", default="", help="comma-separated generation counts to save")
    parser.add_argument("--snapshot-dir", type=Path, default=None)
    args = parser.parse_args()
    theta, _ = train(args.generations, args.pairs, args.per_generation, args.sigma, args.lr, args.pool,
                     args.budget, args.seed, args.log, args.eval_every,
                     tuple(int(x) for x in args.snapshots.split(",") if x), args.snapshot_dir)
    model.save(theta, args.out)
    print(f"saved {model.num_params()} parameters to {args.out}")


if __name__ == "__main__":
    main()

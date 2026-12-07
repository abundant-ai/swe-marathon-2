"""Audit the population limit from the true tables (never used by the learner)."""

import argparse
import csv
from pathlib import Path

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve

from credit_lab import exact
from experiments.suite import cases
from td_learner.planning import policy_system


def population(instance):
    truth = exact.evaluation_truth(instance)
    model, features = instance.mdp, instance.features
    states, actions = model.num_states, model.num_actions
    live = np.flatnonzero(~model.terminal)
    labels = np.full(states, -1, dtype=np.int32)
    keys, reps = {}, []
    for state in live:
        key = (features.index[state].tobytes() + features.value[state].tobytes() +
               instance.target[state].tobytes())
        if key not in keys:
            keys[key] = len(keys)
            reps.append(state)
        labels[state] = keys[key]
    cells = len(reps)
    lift = sparse.csr_matrix((np.ones(live.size), (live, labels[live])), shape=(states, cells))
    fine_weight = truth.weights.ravel()
    pair = np.flatnonzero(fine_weight)
    row = labels[pair // actions] * actions + pair % actions
    mass = np.bincount(row, weights=fine_weight[pair], minlength=cells * actions)
    average = sparse.csr_matrix((fine_weight[pair] / mass[row], (row, pair)),
                                shape=(cells * actions, states * actions))
    state_kernel = instance.gamma * model.action_transition_matrix()
    transition = (average @ state_kernel @ lift).tocsr()
    cell_r = average @ model.reward_mean.ravel()
    kernel, rhs = policy_system(transition, cell_r, instance.target[reps])
    value = spsolve(sparse.eye(cells, format="csr") - kernel, rhs)
    cell_y = (cell_r + transition @ value).reshape(cells, actions)
    full_y = lift @ cell_y
    theta = exact.best_fit(features, truth.weights, full_y)
    q = (features.dense() @ theta).reshape(states, actions)

    cell_true_mean = (average @ truth.q.ravel()).reshape(cells, actions)
    defect = truth.q - lift @ cell_true_mean
    covered_defect = exact.weighted_norm(defect, truth.weights)
    uncovered = (truth.weights == 0) & ~model.terminal[:, None]
    missing_next_mass = np.sum(uncovered * instance.target, axis=1)
    leakage = float((average @ state_kernel @ missing_next_mass).max(initial=0.0))
    return dict(states=states, labels=cells, positive_rows=pair.size,
                best_fit_error=truth.best_error / truth.scale,
                aggregation_defect=covered_defect / truth.scale,
                population_excess=exact.excess_error(q, truth), target_leak=leakage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("experiments/results/population.tsv"))
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as stream:
        writer = None
        for name, case in cases().items():
            if case.mode == "evaluation":
                row = dict(case=name, **population(case.instance))
                if writer is None:
                    writer = csv.DictWriter(stream, fieldnames=row.keys(), delimiter="\t")
                    writer.writeheader()
                writer.writerow(row)


if __name__ == "__main__":
    main()

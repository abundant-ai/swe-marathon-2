"""Calculate the infinite-data model and bound on selected identifiable and aliased cases."""

from __future__ import annotations

import json

import numpy as np
from scipy import linalg, sparse
from scipy.sparse.linalg import spsolve

from credit_lab import exact

from experiments.cases import cases


def audit(instance) -> dict[str, float]:
    mdp, features = instance.mdp, instance.features
    behavior = instance.behavior()
    truth = exact.evaluation_truth(instance)
    data_weight = truth.weights.ravel()
    supported = np.flatnonzero(data_weight > 0)
    omitted = np.flatnonzero(data_weight == 0)
    num_pairs = len(data_weight)
    actions = mdp.num_actions
    target = instance.target
    packet_ids: dict[bytes, int] = {}
    state_packets = []
    for index, value, pi, mu in zip(features.index, features.value, target, behavior, strict=True):
        key = index.tobytes() + value.tobytes() + pi.tobytes() + mu.tobytes()
        state_packets.append(packet_ids.setdefault(key, len(packet_ids)))
    all_rows = (np.asarray(state_packets)[:, None] * actions + np.arange(actions)).ravel()
    kept_rows, inverse = np.unique(all_rows[supported], return_inverse=True)
    group_dim = len(kept_rows)
    group_mass = np.bincount(inverse, weights=data_weight[supported])
    lift_group = np.full(len(packet_ids) * actions, -1)
    lift_group[kept_rows] = np.arange(group_dim)
    lift_index = lift_group[all_rows]
    nonzero_lift = np.flatnonzero(lift_index >= 0)
    lift = sparse.csr_matrix((np.ones(nonzero_lift.size), (nonzero_lift, lift_index[nonzero_lift])),
                             shape=(num_pairs, group_dim))
    mean = sparse.csr_matrix((data_weight[supported] / group_mass[inverse], (inverse, supported)),
                             shape=(group_dim, num_pairs))
    expect = sparse.csr_matrix((target.ravel(), (np.repeat(np.arange(mdp.num_states), actions),
                                                np.arange(num_pairs))), shape=(mdp.num_states, num_pairs))
    trans = instance.gamma * (mean @ mdp.action_transition_matrix() @ expect)
    system = (sparse.eye(group_dim, format="csc") - trans @ lift).tocsc()
    model = np.asarray(lift @ spsolve(system, mean @ mdp.reward_mean.ravel()))
    design = features.dense()[supported]
    weight = data_weight[supported]
    gram = (design.T @ design.multiply(weight[:, None])).tocsc()
    rhs = np.asarray(design.T @ (weight * model[supported]))
    ridge = 1e-8 * gram.diagonal().mean() if features.max_active > 1 else 0.0
    if features.max_active == 1:
        diagonal = gram.diagonal()
        theta = np.divide(rhs, diagonal, out=np.zeros_like(rhs), where=diagonal > 0)
    else:
        theta = spsolve(gram + ridge * sparse.eye(features.dim, format="csc"), rhs)
    actual = (features.dense() @ theta).reshape(truth.q.shape)
    best = truth.best_error
    original = truth.q.ravel()
    unmodeled = original - lift @ (mean @ original)
    coverage = np.linalg.norm(np.sqrt(weight) * (lift[supported] @ spsolve(
        system, trans[:, omitted] @ unmodeled[omitted])))
    spread = float(np.linalg.norm(np.sqrt(weight) * unmodeled[supported]))
    factor = 0.0
    if group_dim < len(supported):
        orthogonal = sparse.eye(len(supported), format="csr") - lift[supported] @ mean[:, supported]
        response = lift[supported] @ spsolve(system, (trans[:, supported] @ orthogonal).toarray())
        factor = float(linalg.svdvals(response * np.sqrt(weight[:, None] / weight[None, :]))[0])
    ridge_bound = 0.0
    if ridge:
        sigmas = linalg.svdvals(design.multiply(np.sqrt(weight[:, None]).astype(float)).toarray())
        positive = sigmas[sigmas > sigmas[0] * max(design.shape) * np.finfo(float).eps]
        if positive.size:
            ridge_bound = ridge / (positive[-1]**2 + ridge) * np.linalg.norm(np.sqrt(weight) * model[supported])
    total = exact.weighted_norm(actual - truth.q, truth.weights)
    bound = np.hypot(1.0, factor) * best + coverage + ridge_bound
    assert total <= bound + 1e-7 * max(1.0, bound), (instance.name, total, bound)
    return {"best_error": best, "alias_spread": spread, "population_excess": exact.excess_error(actual, truth),
            "population_total": total, "population_bound": float(bound), "c": factor,
            "epsilon_censor": float(coverage), "epsilon_ridge": float(ridge_bound)}


if __name__ == "__main__":
    keys = {"key_tab", "key_alias", "key_alias_high", "umb_alias", "hidden_mix", "censored", "rnd0"}
    result = {case.key: audit(case.instance) for case in cases()
              if case.mode == "evaluation" and case.key in keys}
    print(json.dumps(result, indent=2))

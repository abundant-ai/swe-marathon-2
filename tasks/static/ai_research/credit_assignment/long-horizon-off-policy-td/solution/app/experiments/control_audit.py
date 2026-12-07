"""Locate the greedy wait trap on the held-out tile key-door task."""

from __future__ import annotations

import json

import numpy as np

from credit_lab import exact, runner
from credit_lab.sampling import sample_episodes
from td_learner import make_learner

from experiments.cases import cases
from experiments.run import TEST_SEEDS


def audit() -> dict:
    case = next(case for case in cases() if case.key == "key_tile" and case.mode == "control")
    instance = case.instance
    features = instance.features
    carrying_key = np.arange(2, 2 * instance.params["length"] + 1, 2)
    outcome = {}
    for seed in TEST_SEEDS:
        learner = make_learner(runner.env_spec(instance, seed), "control")
        rng = np.random.default_rng(seed)
        q = learner.q_values(features.index, features.value)
        steps = 0
        while steps < case.steps:
            policy = exact.greedy(q)
            batch = sample_episodes(instance, instance.behavior(policy), None, runner.BATCH_EPISODES, rng)
            learner.update(batch)
            steps += sum(ep.length for ep in batch)
            q = learner.q_values(features.index, features.value)
        policy = exact.greedy(q)
        model = learner.model
        reward, continuation = model.estimate(regularize=True)
        teacher = reward + (continuation @ learner.value).reshape(reward.shape)
        packets = {learner.packet_ids[key] for state in carrying_key
                   if (key := features.index[state].tobytes() + features.value[state].tobytes()) in learner.packet_ids}
        # memory states whose current packet is a key-carrying state's packet
        known = np.flatnonzero(np.isin(learner.state_packet, list(packets)))
        predicted_wait = int(np.count_nonzero(policy[carrying_key, 1] == 1.0))
        teacher_wait = int(np.count_nonzero(exact.greedy(teacher[known])[:, 1] == 1.0))
        outcome[seed] = {"start_takes_key": float(policy[0, 0]), "covered_key_carrying_packets": len(packets),
                         "memory_states_of_those_packets": int(known.size),
                         "linear_wait_only_states": predicted_wait, "teacher_wait_only_states": teacher_wait,
                         "raw_greedy_return": exact.policy_return(instance.mdp, policy, instance.gamma)}
    return outcome


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))

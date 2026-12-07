"""Time 16 x 1000 by 8 by 64 in CPU clock ticks, with a dense-signature stress case."""

import argparse
import os
import pickle
import resource

import numpy as np

from credit_lab import envs, runner
from credit_lab.references import reference
from credit_lab.sampling import sample_episodes
from credit_lab.types import Episode, EnvSpec
from td_learner import make_learner


def distinct_batch(mode):
    rng = np.random.default_rng(88)
    length, actions, slots = 1000, 8, 64
    shape = (length + 1, actions, slots)
    index = np.broadcast_to(np.arange(actions * slots, dtype=np.int32).reshape(actions, slots), shape)
    target = np.full((length + 1, actions), 1.0 / actions)
    discount = np.full(length, 0.999)
    episodes = []
    for _ in range(16):
        value = rng.normal(size=shape)
        value /= np.linalg.norm(value, axis=-1, keepdims=True)
        episodes.append(Episode(index, value, target, target if mode == "evaluation" else None,
                                rng.integers(actions, size=length), rng.normal(size=length), discount))
    return EnvSpec(actions, actions * slots, slots, 0.999, 0), episodes


def cpu_ticks():
    elapsed = os.times()
    return round(100 * (elapsed.user + elapsed.system))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--affine", action="store_true", help="pin to one available logical core on Linux")
    args = parser.parse_args()
    if args.affine:
        os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    instance = envs.sparse_random(5000, 8, feature="random", random_dim=64, horizon=1000, gamma=0.999)
    spec = runner.env_spec(instance, 0)
    batch = sample_episodes(instance, instance.behavior(), instance.target, 16, np.random.default_rng(0))
    build = reference("tree_backup")
    tree_times = []
    for _ in range(3):
        learner = build(spec, "evaluation")
        start = cpu_ticks()
        learner.update(batch)
        tree_times.append(cpu_ticks() - start)
    print(f"Tree-backup (ticks): {tree_times}; scaled strict budget = {5 * max(1, min(tree_times) / 25):.3g} s")
    for mode in ("evaluation", "control"):
        sampled = (batch if mode == "evaluation" else sample_episodes(
            instance, instance.behavior(np.eye(8)[np.zeros(instance.mdp.num_states, dtype=int)]), None,
            16, np.random.default_rng(0)))
        print(mode)
        for label in ("sampled", "all distinct"):
            local_spec, episodes = (spec, sampled) if label == "sampled" else distinct_batch(mode)
            start = cpu_ticks()
            learner = make_learner(local_spec, mode)
            build_ticks = cpu_ticks() - start
            updates = []
            for _ in range(3):
                start = cpu_ticks()
                learner.update(episodes)
                updates.append(cpu_ticks() - start)
            start = cpu_ticks()
            before = pickle.dumps(learner)
            pickle_ticks = cpu_ticks() - start
            start = cpu_ticks()
            learner.q_values(episodes[0].feature_index, episodes[0].feature_value)
            query_ticks = cpu_ticks() - start
            assert before == pickle.dumps(learner)
            print(f"  {label}: build {build_ticks}, updates {updates}, pickle {pickle_ticks}, query {query_ticks} ticks; "
                  f"{len(before) / 2**20:.1f} MiB pickle, {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.1f} MiB process peak")
            del before, learner, episodes


if __name__ == "__main__":
    main()

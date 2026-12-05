"""Instances, episodes, and counterexamples meet their documented contracts."""

from __future__ import annotations

import numpy as np
from credit_lab import envs, exact, sampling


def test_public_instances_validate_and_sample() -> None:
    """Every public instance validates and yields well-formed episodes."""
    rng = np.random.default_rng(0)
    for inst in envs.public_instances():
        inst.validate()
        for ep in sampling.sample_episodes(inst, inst.behavior(), inst.target, 3, rng):
            T, A, k = ep.length, inst.mdp.num_actions, inst.features.max_active
            assert ep.feature_index.shape == (T + 1, A, k) and ep.feature_value.shape == (T + 1, A, k)
            assert ep.behavior_probs.shape == (T + 1, A) and ep.target_probs.shape == (T + 1, A)
            assert ep.actions.shape == ep.rewards.shape == ep.discounts.shape == (T,)
            assert 1 <= T <= inst.horizon
            assert np.all(ep.feature_index < inst.features.dim)


def test_terminal_and_truncation_conventions() -> None:
    """Terminal transitions have discount 0 and zero features; truncation keeps gamma."""
    rng = np.random.default_rng(0)
    door = envs.key_door(5, 1, 0.0, 0.9, 0.0, "one_hot")
    for ep in sampling.sample_episodes(door, door.target, door.target, 20, rng):
        if ep.length < door.horizon:
            assert ep.discounts[-1] == 0.0 and np.all(ep.feature_value[-1] == 0)
            assert np.all(ep.discounts[:-1] == door.gamma)
    ring = envs.sparse_random(30, 2, horizon=25)
    for ep in sampling.sample_episodes(ring, ring.behavior(), ring.target, 5, rng):
        assert ep.length == 25 and ep.discounts[-1] == ring.gamma


def test_sampling_is_deterministic_given_seed() -> None:
    """The same seed reproduces the same episodes."""
    inst = envs.umbrella(10, 2, 1.0, 0.99, 0.3, "one_hot")
    a = sampling.sample_episodes(inst, inst.behavior(), inst.target, 4, np.random.default_rng(7))
    b = sampling.sample_episodes(inst, inst.behavior(), inst.target, 4, np.random.default_rng(7))
    assert all(np.array_equal(x.rewards, y.rewards) and np.array_equal(x.actions, y.actions) for x, y in zip(a, b))


def test_counterexamples_have_their_documented_properties() -> None:
    """Baird, two-state, and random instances destabilize semi-gradient TD; Kolter does not."""
    assert envs.semi_gradient_unstable(envs.baird())
    assert envs.semi_gradient_unstable(envs.baird(spokes=9, gamma=0.95))
    assert envs.semi_gradient_unstable(envs.two_state())
    for seed in range(5):
        assert envs.semi_gradient_unstable(envs.random_counterexample(seed))
    assert not envs.semi_gradient_unstable(envs.kolter())
    assert exact.evaluation_truth(envs.baird()).best_error < 1e-8


def test_distractors_are_equivalent_to_forward_in_key_door() -> None:
    """Distractor actions lead to the same next states and rewards as action 0."""
    inst = envs.key_door(12, 3, 0.0, 0.99, 0.3, "one_hot")
    mdp = inst.mdp
    corridor = np.arange(1, mdp.num_states - 1)
    for a in range(2, mdp.num_actions):
        assert np.array_equal(mdp.successors[corridor, a], mdp.successors[corridor, 0])
        assert np.array_equal(mdp.reward_mean[corridor, a], mdp.reward_mean[corridor, 0])

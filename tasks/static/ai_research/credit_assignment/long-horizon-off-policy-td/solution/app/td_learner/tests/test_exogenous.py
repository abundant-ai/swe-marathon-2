import numpy as np

from credit_lab import envs, runner
from credit_lab.sampling import sample_episodes
from td_learner import make_learner
from td_learner.exogenous import Detector


def exogenous_indices(instance, chain_states):
    """Indices that differ between the chain states of one base state."""
    index = instance.features.index.reshape(-1, chain_states, *instance.features.index.shape[1:])
    value = instance.features.value.reshape(index.shape)
    found = set()
    for s in range(index.shape[0]):
        rows = [set(index[s, e][value[s, e] != 0].tolist()) for e in range(chain_states)]
        if rows[0]:
            found |= set.union(*rows) - set.intersection(*rows)
    return found


def detect(instance, steps, seed=0):
    detector = Detector(instance.features.dim, instance.mdp.num_actions, instance.features.max_active)
    rng, seen = np.random.default_rng(seed), 0
    while seen < steps:
        batch = sample_episodes(instance, instance.behavior(), instance.target, 16, rng)
        detector.add(batch)
        seen += sum(episode.length for episode in batch)
    return set(detector.decide().tolist())


def test_detector_finds_exogenous_features_and_no_others():
    base = envs.key_door(40, 2, 0.0, 0.99, 0.3, "one_hot", seed=1)
    instance = envs.with_exogenous(base, num_states=8, active=2, stay=0.9, seed=2)
    truth = exogenous_indices(instance, 8)
    dropped = detect(instance, 40_000)
    assert dropped <= truth
    assert len(dropped) >= 0.8 * len(truth)


def test_detector_drops_nothing_without_an_exogenous_process():
    for instance in (envs.key_door(40, 2, 0.0, 0.99, 0.3, "aliased", seed=3),
                     envs.sparse_random(150, 3, feature="tile", seed=4, horizon=300)):
        assert detect(instance, 30_000) == set()


def test_detector_keeps_branches_that_never_meet():
    # after the first choice the umbrella's branches share no index and no transition; with noisy
    # chain rewards a branch's own reward link is weak, and only the episode rates tie it to the rest
    instance = envs.umbrella(140, 3, 1.0, 0.995, 0.6, "tile", seed=45)
    assert detect(instance, 48_000) == set()


def test_learner_with_exogenous_features_approaches_the_plain_error():
    base = envs.key_door(40, 2, 0.0, 0.99, 0.3, "one_hot", seed=5)
    instance = envs.with_exogenous(base, num_states=16, active=2, stay=0.9, seed=6)
    plain = runner.run(base, make_learner, "evaluation", 60_000, 7).metric[-1]
    extended = runner.run(instance, make_learner, "evaluation", 60_000, 7).metric[-1]
    assert extended <= 2.0 * plain + 0.01


def test_constant_episode_rates_make_no_rate_link():
    """Components on at every step have constant rates; rounding noise must not link them."""
    detector = Detector(2, 1, 2)
    rng = np.random.default_rng(3)
    value = 0.37  # a feature value that is not exact in binary
    for _ in range(400):
        length = int(rng.integers(50, 900))
        rate = np.full(length, value).sum() / length  # as an episode's rate is computed
        detector.episode_index.append(np.arange(2))
        detector.episode_rate.append(np.array([rate, rate]))
        detector.episode_size.append(np.array([rate, rate]))
    label = np.array([0, 1])
    linked = np.ones(2, dtype=bool)
    kept = detector._episode_links(label, linked, np.array([0]))
    assert kept.tolist() == [0]


def test_rate_links_do_not_depend_on_the_scale_of_the_features():
    """Small but real rate variation links components whatever the feature values' scale."""
    rng = np.random.default_rng(5)
    shared = rng.uniform(0.2, 0.8, size=400)  # a choice made at the start sets both rates
    for factor in (1.0, 1e-12):
        detector = Detector(2, 1, 2)
        for rate in shared:
            detector.episode_index.append(np.arange(2))
            detector.episode_rate.append(factor * np.array([rate, 1.0 - rate]))
            detector.episode_size.append(factor * np.array([rate, 1.0 - rate]))
        label = np.array([0, 1])
        linked = np.ones(2, dtype=bool)
        kept = detector._episode_links(label, linked, np.array([0]))
        assert kept.tolist() == [0, 1]


def test_signed_values_that_cancel_make_no_rate_link():
    """A component whose signed values sum to zero in every episode is constant, despite rounding."""
    detector = Detector(6, 1, 6)
    rng = np.random.default_rng(7)
    parts = (0.3, 0.1, -0.4)  # sums to zero in exact arithmetic, not in floating point
    for _ in range(400):
        length = int(rng.integers(50, 900))
        rate = [np.full(length, v).sum() / length for v in parts]
        detector.episode_index.append(np.arange(6))
        detector.episode_rate.append(np.array(rate + rate))
        detector.episode_size.append(np.abs(np.array(rate + rate)))
    label = np.array([0, 0, 0, 1, 1, 1])
    linked = np.ones(6, dtype=bool)
    kept = detector._episode_links(label, linked, np.array([0]))
    assert kept.tolist() == [0]

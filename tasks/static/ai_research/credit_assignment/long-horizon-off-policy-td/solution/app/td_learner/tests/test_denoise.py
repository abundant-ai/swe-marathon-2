import pickle

import numpy as np

from credit_lab import envs, runner
from credit_lab.sampling import sample_episodes, sample_trajectories, sensor_noise
from td_learner import make_learner
from td_learner.denoise import Cells, Denoiser


def noisy_instance(sigma, states=240, actions=3, dim=32, seed=3):
    base = envs.sparse_random(states, actions, feature="random", random_dim=dim, policy_classes=3, seed=seed,
                              horizon=300, noise=0.2)
    return base if sigma == 0 else envs.with_sensor_noise(base, sigma)


def labelled_rows(instance, batches, seed=0):
    """Rows as the learner sees them, their exact parts, and the true state of each."""
    rng = np.random.default_rng(seed)
    exact, rows, states = [], [], []
    behavior = instance.behavior()
    for _ in range(batches):
        for st, _, _, discounts in sample_trajectories(instance, behavior, 16, rng):
            noise = sensor_noise(instance, st, rng)
            values = instance.features.value[st] + (0.0 if noise is None else noise[:, None, :])
            live = len(st) - int(discounts[-1] == 0)
            for t in range(live):
                s = st[t]
                exact.append(instance.features.index[s].tobytes() + instance.target[s].tobytes()
                             + behavior[s].tobytes())
                rows.append(values[t].reshape(-1))
                states.append(int(s))
    return exact, np.stack(rows), np.array(states)


def test_denoiser_stays_off_without_noise():
    instance = noisy_instance(0.0)
    exact, rows, _ = labelled_rows(instance, 1)
    denoiser = Denoiser()
    assert denoiser.calibrate(exact, list(rows))
    assert denoiser.decided and not denoiser.enabled


def test_noise_law_and_clusters_recover_the_states():
    sigma, actions, dim = 0.4, 3, 32
    instance = noisy_instance(sigma, actions=actions, dim=dim)
    exact, rows, states = labelled_rows(instance, 6)
    denoiser = Denoiser()
    assert denoiser.calibrate(exact[:4000], list(rows[:4000]))
    assert denoiser.enabled
    # each row's noise is the same k-dimensional draw in all A action rows: E||e||^2 = A sigma^2
    assert abs(denoiser.s2 / (actions * sigma**2) - 1.0) < 0.15
    ids = denoiser.assign(exact, rows)
    pure = 0
    for c in np.unique(ids):
        pure += np.bincount(states[ids == c]).max()
    assert pure / len(ids) > 0.98  # rows sharing a cluster come from one state
    assert len(np.unique(ids)) <= 1.25 * len(np.unique(states))


def test_assignment_is_causal_and_openings_stop():
    instance = noisy_instance(0.4)
    exact, rows, states = labelled_rows(instance, 6)
    denoiser = Denoiser()
    assert denoiser.calibrate(exact[:4000], list(rows[:4000]))
    first = Denoiser()
    first.__dict__.update(denoiser.__dict__, clusters=Cells(rows.shape[1]))
    whole = first.assign(exact, rows)
    second = Denoiser()
    second.__dict__.update(denoiser.__dict__, clusters=Cells(rows.shape[1]))
    half = len(rows) // 2
    # a row's cell depends only on that row and on earlier rows: appending rows changes no earlier cell
    # (cell IDs are numbered across groups, so compare the partitions, labelled by first occurrence)
    def canonical(ids):
        first: dict[int, int] = {}
        return np.array([first.setdefault(int(i), len(first)) for i in ids])
    np.testing.assert_array_equal(canonical(second.assign(exact[:half], rows[:half])), canonical(whole[:half]))
    # cells open while states are first seen, and (almost) never afterwards
    opened_late = len(np.unique(whole[half:])) - len(np.intersect1d(whole[half:], whole[:half]))
    new_states = len(np.setdiff1d(states[half:], states[:half]))
    assert opened_late <= new_states + 2


def test_noise_costs_little_error():
    quiet = runner.run(noisy_instance(0.0), make_learner, "evaluation", 40_000, seed=5)
    noisy = runner.run(noisy_instance(0.4), make_learner, "evaluation", 40_000, seed=5)
    assert not noisy.diverged
    assert noisy.metric[-1] <= 2.0 * quiet.metric[-1] + 0.01


def test_pickled_learner_with_clusters_continues_identically():
    instance = noisy_instance(0.3)
    learner = make_learner(runner.env_spec(instance, 0), "evaluation")
    rng = np.random.default_rng(1)
    for _ in range(3):
        learner.update(sample_episodes(instance, instance.behavior(), instance.target, 16, rng))
    assert learner.denoiser.enabled
    copy = pickle.loads(pickle.dumps(learner))
    batch = sample_episodes(instance, instance.behavior(), instance.target, 16, rng)
    learner.update(batch)
    copy.update(batch)
    features = instance.features
    np.testing.assert_array_equal(learner.q_values(features.index, features.value),
                                  copy.q_values(features.index, features.value))

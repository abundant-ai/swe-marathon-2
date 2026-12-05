"""Reference learners show the behavior the task is built around."""

from __future__ import annotations

import numpy as np
from credit_lab import envs, runner
from credit_lab.references import REFERENCES, reference


def test_every_reference_runs_in_both_modes() -> None:
    """All references learn without errors in evaluation and control."""
    inst = envs.discount_chain(3, 6, 0.0, 0.9, 0.3, "one_hot")
    for name in REFERENCES:
        for mode in ("evaluation", "control"):
            result = runner.run(inst, reference(name), mode, 2_000, seed=0, checkpoints=2)
            assert result.metric.shape == (2,)


def test_tabular_retrace_and_rbis_converge_to_q_pi() -> None:
    """Safe trace learners reach small error with one-hot features."""
    inst = envs.key_door(15, 2, 0.0, 0.95, 0.3, "one_hot")
    for name in ("retrace", "rbis"):
        result = runner.run(inst, reference(name), "evaluation", 60_000, seed=0, checkpoints=3)
        assert not result.diverged and result.metric[-1] < 0.02


def test_semi_gradient_diverges_on_baird_and_lstd_does_not() -> None:
    """Off-policy semi-gradient TD diverges on Baird; LSTD finds Q^pi."""
    inst = envs.baird()
    diverging = runner.run(inst, reference("q_lambda", lam=0.0, alpha=0.05), "evaluation", 100_000, 0, 4)
    assert diverging.diverged
    stable = runner.run(inst, reference("lstd"), "evaluation", 20_000, 0, 2)
    assert not stable.diverged and stable.metric[-1] < 1e-3


def test_control_improves_greedy_return() -> None:
    """Control mode moves the greedy return toward the optimum."""
    inst = envs.discount_chain(3, 6, 0.0, 0.9, 0.2, "one_hot", seed=1)
    result = runner.run(inst, reference("retrace", alpha=0.3), "control", 20_000, seed=0, checkpoints=4)
    optimal, uniform = result.reference_returns
    assert result.metric[-1] > uniform and abs(result.metric[-1] - optimal) < 0.05 * abs(optimal)


def test_learners_are_deterministic() -> None:
    """The same seed gives identical curves."""
    inst = envs.umbrella(10, 2, 1.0, 0.95, 0.3, "tile")
    a = runner.run(inst, reference("rbis"), "evaluation", 3_000, seed=3, checkpoints=2)
    b = runner.run(inst, reference("rbis"), "evaluation", 3_000, seed=3, checkpoints=2)
    assert np.array_equal(a.metric, b.metric)

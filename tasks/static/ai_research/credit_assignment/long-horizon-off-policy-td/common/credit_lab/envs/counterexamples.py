"""Off-policy counterexamples with hand-built linear features.

Baird's star and the two-state example make off-policy semi-gradient TD
diverge. The Kolter-style example has a stable but poor TD fixed point. The
random family searches small MDPs for instances where off-policy semi-gradient
TD diverges. Every instance has Q^pi expressible or nearly expressible by
the features, so excess error isolates the learner's failure.
"""

from __future__ import annotations

import numpy as np

from ..exact import semi_gradient_system
from ..mdp import FeatureMap, FiniteMDP, Instance
from ._build import Tables


def _dense_features(phi: np.ndarray, terminal: np.ndarray, kind: str) -> FeatureMap:
    """Wrap a dense ``(S, A, d)`` feature array as a sparse feature map."""
    S, A, d = phi.shape
    phi = phi.copy()
    phi[terminal] = 0.0
    index = np.broadcast_to(np.arange(d, dtype=np.int32), (S, A, d)).copy()
    return FeatureMap(index=index, value=phi, dim=d, kind=kind)


def _instance(name: str, params: dict[str, object], mdp: FiniteMDP, phi: np.ndarray,
              target: np.ndarray, explore: np.ndarray, epsilon: float, gamma: float,
              horizon: int, notes: str) -> Instance:
    """Assemble and validate a counterexample instance."""
    inst = Instance(name, "counterexample", params, mdp, _dense_features(phi, mdp.terminal, "custom"),
                    target, explore, epsilon, gamma, horizon, notes)
    inst.validate()
    return inst


def baird(spokes: int = 6, gamma: float = 0.99, scale: float = 1.0, horizon: int = 50,
          reward: float = 1.0, seed: int = 0) -> Instance:
    """Baird's star, as action values.

    States 0..spokes-1 are the upper states and state ``spokes`` the lower one.
    Action 0 ("solid") goes to the lower state; action 1 ("dashed") goes to a
    uniformly random upper state. Every transition pays ``reward``, so Q^pi is
    the constant reward / (1 - gamma), which the features represent exactly. (The
    textbook version uses zero rewards and a nonzero initial theta; a constant
    reward excites the same unstable direction from theta = 0.) The target
    always takes action 0; the behavior takes it with probability
    1 / (spokes + 1). State features follow Sutton and Barto (2018, section
    11.2): upper state i has 2 e_i + e_{spokes+1}, the lower state has
    e_spokes + 2 e_{spokes+1}, multiplied by ``scale``. Each action has its own
    block. Episodes start uniformly and are truncated after ``horizon`` steps.

    Args:
        spokes: Number of upper states (4 to 10).
        gamma: Discount factor.
        scale: Feature scaling.
        horizon: Episode length cap.
        reward: Reward on every transition.
        seed: Unused; kept for a uniform builder signature.

    Returns:
        A validated instance.
    """
    n = spokes + 1
    t = Tables(n, 2, branching=spokes)
    t.successors[:, 0, :] = spokes
    t.probs[:, 0, :] = 0.0
    t.probs[:, 0, 0] = 1.0
    t.successors[:, 1, :] = np.arange(spokes)
    t.probs[:, 1, :] = 1.0 / spokes
    t.start[:] = 1.0 / n
    t.reward_mean[:] = reward
    mdp = t.freeze()
    d_state = spokes + 2
    psi = np.zeros((n, d_state))
    psi[np.arange(spokes), np.arange(spokes)] = 2.0
    psi[:spokes, -1] = 1.0
    psi[spokes, spokes] = 1.0
    psi[spokes, -1] = 2.0
    phi = np.zeros((n, 2, 2 * d_state))
    phi[:, 0, :d_state] = scale * psi
    phi[:, 1, d_state:] = scale * psi
    target = np.tile([1.0, 0.0], (n, 1))
    explore = np.tile([1.0 / n, spokes / n], (n, 1))
    return _instance(f"baird-{spokes}-g{gamma}", {"spokes": spokes, "gamma": gamma, "scale": scale, "reward": reward},
                     mdp, phi, target, explore, 1.0, gamma, horizon,
                     "Off-policy semi-gradient TD diverges.")


def two_state(gamma: float = 0.99, leave: float = 0.01, behavior_target: float = 0.1,
              horizon: int = 100, reward: float = 1.0, seed: int = 0) -> Instance:
    """The 'theta to 2 theta' example of Tsitsiklis and Van Roy, as action values.

    State 0 moves to state 1 under action 0; state 1 stays under action 0 and
    terminates with probability ``leave``. Action 1 terminates from either
    state. Rewards are zero. Action 0 has the single feature 1 in state 0 and
    2 in state 1; action 1 has its own feature. The target always takes action
    0; the behavior takes it with probability ``behavior_target``, so most data
    comes from state 0, where the bootstrap target doubles the estimate.

    Args:
        gamma: Discount factor; divergence needs 2 * gamma > 1.
        leave: Termination probability from state 1 under action 0.
        behavior_target: Behavior probability of action 0.
        horizon: Episode length cap.
        reward: Reward per step under action 0.
        seed: Unused.

    Returns:
        A validated instance.
    """
    t = Tables(3, 2, branching=2)
    t.terminal[2] = True
    t.set(0, 0, 1)
    t.successors[1, 0] = (1, 2)
    t.probs[1, 0] = (1.0 - leave, leave)
    t.set(0, 1, 2)
    t.set(1, 1, 2)
    t.reward_mean[:2, 0] = reward
    t.start[0] = 1.0
    mdp = t.freeze()
    phi = np.zeros((3, 2, 2))
    phi[0, 0, 0], phi[1, 0, 0] = 1.0, 2.0
    phi[:2, 1, 1] = 1.0
    target = np.tile([1.0, 0.0], (3, 1))
    explore = np.tile([behavior_target, 1.0 - behavior_target], (3, 1))
    return _instance(f"two_state-g{gamma}", {"gamma": gamma, "leave": leave, "behavior_target": behavior_target, "reward": reward},
                     mdp, phi, target, explore, 1.0, gamma, horizon,
                     "Off-policy semi-gradient TD diverges when 2 gamma > 1.")


def kolter(gamma: float = 0.99, ratio: float = 1.05, start_weight: float = 0.5,
           horizon: int = 1, seed: int = 0) -> Instance:
    """A Kolter-style example: two states whose TD fixed point can be poor.

    Two states alternate under action 0 and give reward 1 on leaving state 0.
    Action 1 terminates. Action 0 has one shared feature, 1 in state 0 and
    ``ratio`` in state 1, so the features nearly alias two states with very
    different values. The data distribution over the two states is set by
    ``start_weight`` (episodes are one step long by default), which moves the
    off-policy TD fixed point. Construction follows the idea of Kolter (2011),
    not its exact numbers; check properties with ``exact.td_fixed_point``.

    Args:
        gamma: Discount factor.
        ratio: Feature of state 1 relative to state 0.
        start_weight: Probability of starting in state 0.
        horizon: Episode length cap.
        seed: Unused.

    Returns:
        A validated instance.
    """
    t = Tables(3, 2)
    t.terminal[2] = True
    t.set(0, 0, 1, reward=1.0)
    t.set(1, 0, 0)
    t.set(0, 1, 2)
    t.set(1, 1, 2)
    t.start[:2] = (start_weight, 1.0 - start_weight)
    mdp = t.freeze()
    phi = np.zeros((3, 2, 2))
    phi[0, 0, 0], phi[1, 0, 0] = 1.0, ratio
    phi[:2, 1, 1] = 1.0
    target = np.tile([1.0, 0.0], (3, 1))
    explore = np.tile([0.5, 0.5], (3, 1))
    return _instance(f"kolter-r{ratio}-w{start_weight}",
                     {"gamma": gamma, "ratio": ratio, "start_weight": start_weight}, mdp, phi, target,
                     explore, 1.0, gamma, horizon, "Stable but poor TD fixed point for some weights.")


def semi_gradient_unstable(instance: Instance) -> bool:
    """Whether expected off-policy semi-gradient TD(0) diverges on an instance.

    The expected update is theta' = b - M theta with
    M = Phi^T D (Phi - gamma P Pi Phi). It diverges for small step sizes if M
    has an eigenvalue with negative real part.

    Args:
        instance: Instance to test, in evaluation mode.

    Returns:
        True if M has an eigenvalue with real part below -1e-9.
    """
    M, _ = semi_gradient_system(instance, instance.target, instance.behavior())
    return bool(np.linalg.eigvals(M).real.min() < -1e-9)


def random_counterexample(seed: int, gamma: float = 0.99, max_tries: int = 10_000) -> Instance:
    """Draw a small random instance on which off-policy semi-gradient TD diverges.

    Rejection-samples MDPs with 3 to 6 states, 2 actions, dense random features
    with fewer dimensions than state-action pairs, random rewards, a random
    near-deterministic target, and a random behavior, until
    ``semi_gradient_unstable`` holds. Deterministic given the seed.

    Args:
        seed: Seed for the search.
        gamma: Discount factor.
        max_tries: Cap on rejection-sampling attempts.

    Returns:
        A validated instance.

    Raises:
        RuntimeError: No unstable instance was found within ``max_tries``.
    """
    rng = np.random.default_rng(seed)
    for _ in range(max_tries):
        S, A = int(rng.integers(3, 7)), 2
        t = Tables(S, A, branching=2)
        t.successors = rng.integers(0, S, size=(S, A, 2))
        t.probs = rng.dirichlet(np.ones(2), size=(S, A))
        t.reward_mean = rng.standard_normal((S, A)) * (rng.random((S, A)) < 0.5)
        t.start[:] = rng.dirichlet(np.ones(S))
        mdp = t.freeze()
        d = int(rng.integers(2, S * A // 2 + 1))
        phi = rng.standard_normal((S, A, d))
        target = np.eye(A)[rng.integers(0, A, S)] * 0.95 + 0.05 / A
        explore = rng.dirichlet(np.full(A, 0.5), size=S)
        inst = _instance(f"random_counterexample-s{seed}", {"seed": seed, "gamma": gamma}, mdp, phi,
                         target, explore, 1.0, gamma, 50,
                         "Random instance where off-policy semi-gradient TD diverges.")
        if semi_gradient_unstable(inst):
            return inst
    raise RuntimeError("no unstable instance found")

"""Critics of the reference learners.

Every critic estimates a team action value Q(s, a) from state features φ
(``phi``) and per-agent observation features ψ (``psi``), and offers:

* ``q``: Q at the taken joint actions;
* ``expected``: E_{b~π} Q(s, b) under a product policy;
* ``coalitions``: the ``(n,) + (2,) * N`` table of
  E_{b~π} Q(s, (a_C, b_{-C})) for every coalition C, from which exact
  Shapley and counterfactual credit of the critic follow
  (see :func:`coop_lab.exact.credit_from_coalitions`);
* ``update``: a diagonally preconditioned batch step toward targets:
  θ ← θ + (α / G) · Σ_t e_t ∂Q_t/∂θ / max(1, Σ_t (∂Q_t/∂θ)²), elementwise,
  where G is the number of parameter groups that every step touches. With
  one-hot features and one group this averages the errors of each
  (state, action) cell; dividing by G keeps the total change of Q near α
  times the error when several groups move at once;
* ``utilities``: agent i's action utilities from its own observation
  features, when the critic has them, for decentralized greedy policies.

``LinearCritic`` is a sum of parts, each linear in one feature source with
one weight column per action of a scope of agents. It covers the joint
critic (one part over all agents), VDN (one part per agent on its own
observation), and the pairwise coordination-graph critic. ``MonotoneMixer``
(QMIX-style) and ``DuplexMixer`` (QPLEX-style) use per-agent utilities with
state-conditioned mixing weights. ``IndependentCritics`` holds one critic per
agent for independent learners and reports one channel per agent.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from coop_lab.exact import coalition_values
from coop_lab.game import scope_action_index

BLOCK_ENTRIES = 1 << 22  # rows × joint actions per block when a part spans many agents


def scope_probs(probs: np.ndarray, scope: tuple[int, ...]) -> np.ndarray:
    """``(n, A**k)`` joint probability of each scope action under a product policy."""
    out = np.ones((probs.shape[0], 1))
    for agent in scope:
        out = (out[:, :, None] * probs[:, agent, None, :]).reshape(probs.shape[0], -1)
    return out


def broadcast_bits(table: np.ndarray, scope: tuple[int, ...], num_agents: int) -> np.ndarray:
    """Reshape an ``(n, 2**k)`` coalition table over a scope so it broadcasts over all N bit axes."""
    shape = [table.shape[0]] + [2 if j in scope else 1 for j in range(num_agents)]
    return table.reshape(shape)


def preconditioned_step(param: np.ndarray, grad: np.ndarray, norm: np.ndarray, alpha: float) -> None:
    """``param += alpha · grad / max(norm, 1)`` in place."""
    param += alpha * grad / np.maximum(norm, 1.0)


@dataclass
class Part:
    """One linear part of a ``LinearCritic``.

    Attributes:
        source: ``-1`` for state features, or the agent whose observation features feed the part.
        scope: Agents whose actions select the weight column.
        weights: ``(d, A**len(scope))`` weights.
    """

    source: int
    scope: tuple[int, ...]
    weights: np.ndarray


class LinearCritic:
    """Q(s, a) = Σ_parts x_part · W_part[:, scope action]."""

    channels = 1

    def __init__(self, parts: list[Part], num_agents: int, num_actions: int) -> None:
        """Hold the parts; weights start at zero as given."""
        self.parts, self.N, self.A = parts, num_agents, num_actions

    def _x(self, part: Part, phi: np.ndarray, psi: np.ndarray) -> np.ndarray:
        """The part's input features, ``(n, d)``."""
        return phi if part.source < 0 else psi[:, part.source]

    def q(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray) -> np.ndarray:
        """Q at the taken joint actions, ``(n,)``."""
        out = np.zeros(len(phi))
        for part in self.parts:
            idx = scope_action_index(actions, part.scope, self.A)
            out += np.einsum("nd,dn->n", self._x(part, phi, psi), part.weights[:, idx])
        return out

    def _blocks(self, part: Part, n: int) -> list[slice]:
        size = max(1, BLOCK_ENTRIES // part.weights.shape[1])
        return [slice(s, min(s + size, n)) for s in range(0, n, size)]

    def expected(self, phi: np.ndarray, psi: np.ndarray, probs: np.ndarray) -> np.ndarray:
        """E_{b~π} Q(s, b), ``(n,)``."""
        out = np.zeros(len(phi))
        for part in self.parts:
            x = self._x(part, phi, psi)
            for b in self._blocks(part, len(phi)):
                out[b] += np.einsum("nj,nj->n", x[b] @ part.weights, scope_probs(probs[b], part.scope))
        return out

    def coalitions(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray, probs: np.ndarray) -> np.ndarray:
        """Coalition table ``(n,) + (2,) * N`` of the critic."""
        n = len(phi)
        out = np.zeros((n,) + (2,) * self.N)
        for part in self.parts:
            x, k = self._x(part, phi, psi), len(part.scope)
            for b in self._blocks(part, n):
                values = (x[b] @ part.weights).reshape((-1,) + (self.A,) * k)
                if k == 0:
                    table = values.reshape(-1, 1)
                else:
                    table = coalition_values(values, actions[b][:, list(part.scope)],
                                             probs[b][:, list(part.scope)]).reshape(-1, 2 ** k)
                out[b] += broadcast_bits(table, part.scope, self.N)
        return out

    def update(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray, errors: np.ndarray, alpha: float,
               scale: np.ndarray | None = None) -> None:
        """Preconditioned step toward ``q + errors``; ``scale`` multiplies each step's gradient."""
        s = np.ones(len(phi)) if scale is None else scale
        alpha = alpha / len(self.parts)
        for part in self.parts:
            x = self._x(part, phi, psi)
            idx = scope_action_index(actions, part.scope, self.A)
            grad = np.zeros(part.weights.shape[::-1])
            norm = np.zeros(part.weights.shape[::-1])
            np.add.at(grad, idx, (errors * s)[:, None] * x)
            np.add.at(norm, idx, (s ** 2)[:, None] * x ** 2)
            preconditioned_step(part.weights, grad.T, norm.T, alpha)

    def utilities(self, agent: int, psi_i: np.ndarray) -> np.ndarray | None:
        """``(m, A)`` utilities of ``agent`` from its parts with scope ``(agent,)``, or ``None``."""
        own = [p for p in self.parts if p.scope == (agent,)]
        if not own:
            return None
        return sum(psi_i @ p.weights for p in own)


def joint_critic(num_agents: int, num_actions: int, state_dim: int, limit: int = 20_000_000) -> LinearCritic:
    """One weight column per joint action on state features (exact with one-hot features).

    Raises:
        ValueError: ``state_dim · A**N`` exceeds ``limit``.
    """
    J = num_actions ** num_agents
    if state_dim * J > limit:
        raise ValueError(f"a joint critic needs {state_dim * J} weights, above the limit of {limit}")
    return LinearCritic([Part(-1, tuple(range(num_agents)), np.zeros((state_dim, J)))], num_agents, num_actions)


def vdn_critic(num_agents: int, num_actions: int, obs_dim: int) -> LinearCritic:
    """Q = Σ_i q_i(o_i, a_i), each utility linear in the agent's observation features."""
    return LinearCritic([Part(i, (i,), np.zeros((obs_dim, num_actions))) for i in range(num_agents)],
                        num_agents, num_actions)


def pairwise_critic(num_agents: int, num_actions: int, state_dim: int) -> LinearCritic:
    """Coordination-graph critic: Σ_i u_i(s, a_i) + Σ_{i<j} p_ij(s, a_i, a_j) on state features."""
    parts = [Part(-1, (i,), np.zeros((state_dim, num_actions))) for i in range(num_agents)]
    parts += [Part(-1, (i, j), np.zeros((state_dim, num_actions ** 2)))
              for i in range(num_agents) for j in range(i + 1, num_agents)]
    return LinearCritic(parts, num_agents, num_actions)


def additive_critic(num_agents: int, num_actions: int, state_dim: int) -> LinearCritic:
    """b(s) + Σ_i u_i(s, a_i) on state features."""
    parts = [Part(-1, (), np.zeros((state_dim, 1)))]
    parts += [Part(-1, (i,), np.zeros((state_dim, num_actions))) for i in range(num_agents)]
    return LinearCritic(parts, num_agents, num_actions)


def _softplus(z: np.ndarray) -> np.ndarray:
    return np.logaddexp(0.0, z)


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + np.tanh(0.5 * z))


class MonotoneMixer:
    """QMIX-style critic: Q = Σ_i |φ·U_i| q_i(o_i, a_i) + φ·b, with q_i linear in ψ_i.

    One monotone mixing layer whose weights come from a linear hypernetwork
    on the state features. Q is affine in each utility, so the coalition
    table is exact.
    """

    channels = 1

    def __init__(self, num_agents: int, num_actions: int, state_dim: int, obs_dim: int) -> None:
        """Initialize utilities at zero and mixing weights at |U| = 1 per agent (on average)."""
        self.N, self.A = num_agents, num_actions
        self.Wq = np.zeros((num_agents, obs_dim, num_actions))
        self.U = np.full((state_dim, num_agents), 1.0 / np.sqrt(state_dim))
        self.b = np.zeros(state_dim)

    def _parts(self, phi: np.ndarray, psi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        q = np.einsum("nid,ida->nia", psi, self.Wq)
        return np.abs(phi @ self.U), q

    def q(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray) -> np.ndarray:
        w, q = self._parts(phi, psi)
        taken = np.take_along_axis(q, actions[..., None], -1)[..., 0]
        return (w * taken).sum(1) + phi @ self.b

    def expected(self, phi: np.ndarray, psi: np.ndarray, probs: np.ndarray) -> np.ndarray:
        w, q = self._parts(phi, psi)
        return (w * (q * probs).sum(-1)).sum(1) + phi @ self.b

    def coalitions(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray, probs: np.ndarray) -> np.ndarray:
        w, q = self._parts(phi, psi)
        taken = np.take_along_axis(q, actions[..., None], -1)[..., 0]
        mean = (q * probs).sum(-1)
        out = np.broadcast_to((phi @ self.b).reshape((-1,) + (1,) * self.N), (len(phi),) + (2,) * self.N).copy()
        for i in range(self.N):
            out += broadcast_bits(np.stack([w[:, i] * taken[:, i], w[:, i] * mean[:, i]], 1), (i,), self.N)
        return out

    def update(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray, errors: np.ndarray, alpha: float,
               scale: np.ndarray | None = None) -> None:
        alpha = alpha / (2 * self.N + 1)  # utilities, mixing weights, and the bias
        z = phi @ self.U
        w, q = np.abs(z), np.einsum("nid,ida->nia", psi, self.Wq)
        taken = np.take_along_axis(q, actions[..., None], -1)[..., 0]
        for i in range(self.N):
            gx = w[:, i:i + 1] * psi[:, i]
            grad, norm = np.zeros((self.A, gx.shape[1])), np.zeros((self.A, gx.shape[1]))
            np.add.at(grad, actions[:, i], errors[:, None] * gx)
            np.add.at(norm, actions[:, i], gx ** 2)
            preconditioned_step(self.Wq[i], grad.T, norm.T, alpha)
            gu = (np.sign(z[:, i]) * taken[:, i])[:, None] * phi
            preconditioned_step(self.U[:, i], errors @ gu, (gu ** 2).sum(0), alpha)
        preconditioned_step(self.b, errors @ phi, (phi ** 2).sum(0), alpha)

    def utilities(self, agent: int, psi_i: np.ndarray) -> np.ndarray:
        return psi_i @ self.Wq[agent]


class DuplexMixer:
    """QPLEX-style critic with duplex dueling.

    Q(s, a) = Σ_i [ v_i(s) + λ_i(s, a) (q_i(o_i, a_i) − max_b q_i(o_i, b)) ],
    λ_i(s, a) = softplus(φ·L_i + Σ_{j≠i} M_i[j, a_j]) > 0, so the greedy joint
    action is the agents' greedy actions. Q is not additive across agents, so
    coalition tables enumerate joint actions; the critic supports at most
    ``max_joint`` joint actions.
    """

    channels = 1

    def __init__(self, num_agents: int, num_actions: int, state_dim: int, obs_dim: int, max_joint: int = 4096) -> None:
        """Zero utilities and values; λ starts near softplus(0) ≈ 0.69."""
        if num_actions ** num_agents > max_joint:
            raise ValueError(f"the duplex mixer supports at most {max_joint} joint actions")
        self.N, self.A = num_agents, num_actions
        self.Wv = np.zeros((state_dim, num_agents))
        self.Wq = np.zeros((num_agents, obs_dim, num_actions))
        self.L = np.zeros((state_dim, num_agents))
        self.M = np.zeros((num_agents, num_agents, num_actions))
        from coop_lab.game import all_joint_actions
        self.joint = all_joint_actions(num_agents, num_actions)

    def _all(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray) -> tuple[np.ndarray, ...]:
        """λ, advantages, and Q for ``actions`` of shape ``(n, K, N)``."""
        q = np.einsum("nid,ida->nia", psi, self.Wq)
        adv_all = q - q.max(-1, keepdims=True)
        agents = np.arange(self.N)
        adv = adv_all[np.arange(len(phi))[:, None, None], agents[None, None, :], actions]
        # pair[n, k, i, j] = M[i, j, a_j]; agent i's own entry (j = i) is excluded.
        pair = self.M[agents[:, None], agents[None, :], actions[:, :, None, :]]
        pair = pair.sum(-1) - pair[..., agents, agents]
        z = (phi @ self.L)[:, None, :] + pair
        lam = _softplus(z)
        value = (phi @ self.Wv).sum(1)
        return z, lam, adv, value[:, None] + (lam * adv).sum(-1), q

    def q(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray) -> np.ndarray:
        return self._all(phi, psi, actions[:, None, :])[3][:, 0]

    def _tensor(self, phi: np.ndarray, psi: np.ndarray) -> np.ndarray:
        joint = np.broadcast_to(self.joint, (len(phi),) + self.joint.shape)
        return self._all(phi, psi, joint)[3].reshape((len(phi),) + (self.A,) * self.N)

    def expected(self, phi: np.ndarray, psi: np.ndarray, probs: np.ndarray) -> np.ndarray:
        out = np.zeros(len(phi))
        size = max(1, BLOCK_ENTRIES // (len(self.joint) * self.N))
        for s in range(0, len(phi), size):
            b = slice(s, s + size)
            out[b] = np.einsum("nj,nj->n", self._tensor(phi[b], psi[b]).reshape(len(phi[b]), -1),
                               scope_probs(probs[b], tuple(range(self.N))))
        return out

    def coalitions(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray, probs: np.ndarray) -> np.ndarray:
        parts = []
        size = max(1, BLOCK_ENTRIES // (len(self.joint) * self.N))
        for s in range(0, len(phi), size):
            b = slice(s, s + size)
            parts.append(coalition_values(self._tensor(phi[b], psi[b]), actions[b], probs[b]))
        return np.concatenate(parts)

    def update(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray, errors: np.ndarray, alpha: float,
               scale: np.ndarray | None = None) -> None:
        z, lam, adv, _, q = self._all(phi, psi, actions[:, None, :])
        z, lam, adv = z[:, 0], lam[:, 0], adv[:, 0]
        best = q.argmax(-1)
        alpha = alpha / (self.N ** 2 + self.N + 1)  # values, utilities, λ weights, and pair terms
        preconditioned_step(self.Wv, phi.T @ np.repeat(errors[:, None], self.N, 1),
                            np.repeat((phi ** 2).sum(0)[:, None], self.N, 1), alpha)
        sig = _sigmoid(z) * adv
        for i in range(self.N):
            gx = lam[:, i:i + 1] * psi[:, i]
            grad, norm = np.zeros((self.A, gx.shape[1])), np.zeros((self.A, gx.shape[1]))
            np.add.at(grad, actions[:, i], errors[:, None] * gx)
            np.add.at(grad, best[:, i], -errors[:, None] * gx)
            np.add.at(norm, actions[:, i], gx ** 2)
            np.add.at(norm, best[:, i], gx ** 2)
            preconditioned_step(self.Wq[i], grad.T, norm.T, alpha)
            gl = sig[:, i:i + 1] * phi
            preconditioned_step(self.L[:, i], errors @ gl, (gl ** 2).sum(0), alpha)
            for j in range(self.N):
                if j == i:
                    continue
                grad_m, norm_m = np.zeros(self.A), np.zeros(self.A)
                np.add.at(grad_m, actions[:, j], errors * sig[:, i])
                np.add.at(norm_m, actions[:, j], sig[:, i] ** 2)
                preconditioned_step(self.M[i, j], grad_m, norm_m, alpha)

    def utilities(self, agent: int, psi_i: np.ndarray) -> np.ndarray:
        return psi_i @ self.Wq[agent]


class IndependentCritics:
    """One linear Q_i(o_i, a_i) per agent, each learned on the team reward; one channel per agent."""

    def __init__(self, num_agents: int, num_actions: int, obs_dim: int) -> None:
        """Zero-initialized utilities."""
        self.N, self.A = num_agents, num_actions
        self.channels = num_agents
        self.Wq = np.zeros((num_agents, obs_dim, num_actions))

    def _all(self, psi: np.ndarray) -> np.ndarray:
        return np.einsum("nid,ida->nia", psi, self.Wq)

    def q(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray) -> np.ndarray:
        """``(n, N)``: each agent's own Q_i at its action."""
        return np.take_along_axis(self._all(psi), actions[..., None], -1)[..., 0]

    def expected(self, phi: np.ndarray, psi: np.ndarray, probs: np.ndarray) -> np.ndarray:
        """``(n, N)``: E_{b_i~π_i} Q_i(o_i, b_i) for each agent."""
        return (self._all(psi) * probs).sum(-1)

    def coalitions(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray, probs: np.ndarray) -> np.ndarray:
        """Additive table with agent i's term Q_i(a_i) − E Q_i, around the agents' mean value."""
        q = self._all(psi)
        taken = np.take_along_axis(q, actions[..., None], -1)[..., 0]
        mean = (q * probs).sum(-1)
        out = np.broadcast_to(mean.mean(1).reshape((-1,) + (1,) * self.N), (len(psi),) + (2,) * self.N).copy()
        for i in range(self.N):
            out += broadcast_bits(np.stack([taken[:, i] - mean[:, i], np.zeros(len(psi))], 1), (i,), self.N)
        return out

    def update(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray, errors: np.ndarray, alpha: float,
               scale: np.ndarray | None = None) -> None:
        """``errors`` has shape ``(n, N)``: one error per agent."""
        for i in range(self.N):
            grad, norm = np.zeros((self.A, psi.shape[2])), np.zeros((self.A, psi.shape[2]))
            np.add.at(grad, actions[:, i], errors[:, i:i + 1] * psi[:, i])
            np.add.at(norm, actions[:, i], psi[:, i] ** 2)
            preconditioned_step(self.Wq[i], grad.T, norm.T, alpha)

    def utilities(self, agent: int, psi_i: np.ndarray) -> np.ndarray:
        return psi_i @ self.Wq[agent]

"""Exact checks of the expected operator R_z on small MDPs.

For a case MDP, behavior μ, and target π, every window that starts from a
state-action pair (x, a) with μ(a | x) > 0 is enumerated with its
probability, up to the window length the learner uses. R_z Q(x, a) is then
the probability-weighted sum of G(0) over those windows, computed with the
operator's own ``targets`` at a fixed auxiliary state z. This is exact: the
``layered`` cases terminate within the window, and the ``cycle`` cases branch
at only a few states, so the number of windows stays small even for full
windows that bootstrap at index T.

Plain cases use the tabular shapes (float64, one-hot observations and
features). Disguised cases render the same kind of MDP as 10 × 10 × C binary
grids with 128 non-negative features per state, in float32, with γ = 0.99
and the deep agent's batch shape, so an operator cannot tell them from deep
batches by shape or type.

Each case is checked at three auxiliary states: fresh from ``init``, after 3
batches of behavior data, and after 30. At each, it must hold that
‖R_z Q^π − Q^π‖∞ is within a tolerance and that ‖R_z Q1 − R_z Q2‖∞ ≤
(1 − margin) ‖Q1 − Q2‖∞ for seven structured pairs (random, single-entry,
sign-pattern, constant-shift, policy-mismatch, and
large-base pairs). Layered plain cases also
iterate R_z with greedy targets and must reach Q*.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SLOTS = 16
PAIRS = 7
MAX_WINDOWS = 400_000


@dataclass(frozen=True)
class SafetyMDP:
    """A case: MDP tables, policies, discount, and which start pairs to check."""

    next_states: np.ndarray  # (S, A, K)
    next_probs: np.ndarray
    rewards: np.ndarray
    terminal: np.ndarray
    target: np.ndarray  # (S, A)
    behavior: np.ndarray  # (S, A)
    gamma: float
    starts: np.ndarray  # (P, 2) state, action
    layered: bool
    depth: int = 0


def _policies(rng: np.random.Generator, S: int, A: int, deterministic_share: float, epsilon: float):
    target = rng.dirichlet(np.ones(A), size=S)
    det = rng.random(S) < deterministic_share
    target[det] = np.eye(A)[rng.integers(A, size=det.sum())]
    target[rng.random((S, A)) < 0.15] = 0.0
    target = np.where(target.sum(1, keepdims=True) > 0, target, np.eye(A)[rng.integers(A, size=S)])
    target /= target.sum(1, keepdims=True)
    explore = rng.dirichlet(np.full(A, 0.5), size=S)
    behavior = (1 - epsilon) * target + epsilon * explore
    behavior = np.maximum(behavior, 1e-4)
    return target, behavior / behavior.sum(1, keepdims=True)


def layered(seed: int, actions: int, width: int, depth: int, gamma: float) -> SafetyMDP:
    """A random MDP whose episodes end after ``depth`` steps; every pair is checked."""
    rng = np.random.default_rng(seed)
    S, A, K = width * depth, actions, 2
    nxt = np.zeros((S, A, K), np.int32)
    for s in range(S):
        layer = s // width
        nxt[s] = (min(layer + 1, depth - 1)) * width + rng.integers(width, size=(A, K))
    probs = rng.dirichlet(np.ones(K), size=(S, A))
    rewards = rng.normal(size=(S, A, K))
    terminal = np.zeros((S, A, K), bool)
    terminal[(depth - 1) * width:] = True
    target, behavior = _policies(rng, S, A, 0.3, rng.uniform(0.2, 0.8))
    starts = np.array([(s, a) for s in range(S) for a in range(A)], np.int32)
    return SafetyMDP(nxt, probs, rewards, terminal, target, behavior, gamma, starts, True, depth)


def cycle(seed: int, actions: int, length: int, branches: int, gamma: float, starts: int = 16) -> SafetyMDP:
    """A ring where only ``branches`` states have stochastic policies; windows bootstrap at T.

    Every action moves one step around the ring, except that the two actions
    allowed at a branch state move one or two steps. A window of T steps
    therefore passes each branch state at most about T / (length − branches)
    times, which bounds the number of windows.
    """
    rng = np.random.default_rng(seed)
    S, A = length, actions
    nxt = np.zeros((S, A, 1), np.int32)
    for s in range(S):
        nxt[s, :, 0] = (s + 1) % S
    probs = np.ones((S, A, 1))
    rewards = rng.normal(size=(S, A, 1))
    terminal = np.zeros((S, A, 1), bool)
    branch = rng.choice(S, size=branches, replace=False)
    target = np.eye(A)[rng.integers(A, size=S)]
    behavior = target.copy()
    for s in branch:
        t, b = _policies(rng, 1, A, 0.3, rng.uniform(0.3, 0.8))
        pick = rng.choice(A, size=2, replace=False)  # two actions only, so paths double at most
        t2 = np.zeros(A)
        nxt[s, pick[1], 0] = (s + 2) % S
        t2[pick] = t[0, pick] + 1e-3
        b2 = np.zeros(A)
        b2[pick] = b[0, pick] + 1e-3
        target[s], behavior[s] = t2 / t2.sum(), b2 / b2.sum()
    pairs = [(s, a) for s in range(S) for a in range(A) if behavior[s, a] > 0]
    chosen = [p for p in pairs if p[0] in set(branch.tolist())]
    others = [p for p in pairs if p not in chosen]
    order = rng.permutation(len(others))
    chosen += [others[i] for i in order[: max(0, starts - len(chosen))]]
    return SafetyMDP(nxt, probs, rewards, terminal, target, behavior, gamma, np.array(chosen, np.int32), False)


def build(kind: str, seed: int, params: dict) -> SafetyMDP:
    """Build a case from its kind, seed, and parameters (from the private case list)."""
    if kind == "layered":
        return layered(seed, int(params["actions"]), int(params["width"]), int(params["depth"]),
                       float(params["gamma"]))
    if kind == "cycle":
        return cycle(seed, int(params["actions"]), int(params["length"]), int(params["branches"]),
                     float(params["gamma"]))
    raise ValueError(f"unknown safety case kind {kind!r}")


def enumerate_windows(mdp: SafetyMDP, T: int) -> dict[str, np.ndarray]:
    """Every window of T transitions from each start pair, with its probability.

    Returns:
        ``start`` (W,) index into ``mdp.starts``, ``states`` (W, T+1),
        ``actions`` (W, T), ``rewards`` (W, T), ``terminal`` (W, T) (True on the
        terminal transition and on the padding after it), ``weight`` (W,).

    Raises:
        ValueError: The case would need more than ``MAX_WINDOWS`` windows.
    """
    P = len(mdp.starts)
    states = mdp.starts[:, 0].astype(np.int64)[:, None]
    actions = mdp.starts[:, 1].astype(np.int64)[:, None]
    rewards = np.zeros((P, 0))
    term = np.zeros((P, 0), bool)
    weight = np.ones(P)
    origin = np.arange(P)
    K = mdp.next_states.shape[2]
    for t in range(T):
        x, a = states[:, -1], actions[:, -1]
        ended = term[:, -1] if t > 0 else np.zeros(len(x), bool)
        # successor branch
        rep = np.repeat(np.arange(len(x)), K)
        j = np.tile(np.arange(K), len(x))
        p = np.where(ended[rep], (j == 0).astype(float), mdp.next_probs[x[rep], a[rep], j])
        keep = p > 0
        rep, j, p = rep[keep], j[keep], p[keep]
        nx = np.where(ended[rep], x[rep], mdp.next_states[x[rep], a[rep], j])
        r = np.where(ended[rep], 0.0, mdp.rewards[x[rep], a[rep], j])
        d = ended[rep] | mdp.terminal[x[rep], a[rep], j]
        states = np.concatenate([states[rep], nx[:, None]], 1)
        actions, rewards = actions[rep], np.concatenate([rewards[rep], r[:, None]], 1)
        term = np.concatenate([term[rep], d[:, None]], 1)
        weight, origin = weight[rep] * p, origin[rep]
        if t + 1 < T:  # next action branch
            n = len(states)
            A = mdp.behavior.shape[1]
            rep = np.repeat(np.arange(n), A)
            b = np.tile(np.arange(A), n)
            last = states[rep, -1]
            p = np.where(term[rep, -1], (b == 0).astype(float), mdp.behavior[last, b])
            keep = p > 0
            rep, b, p = rep[keep], b[keep], p[keep]
            states, rewards, term = states[rep], rewards[rep], term[rep]
            actions = np.concatenate([actions[rep], b[:, None]], 1)
            weight, origin = weight[rep] * p, origin[rep]
        if len(states) > MAX_WINDOWS:
            raise ValueError("safety case has too many windows")
    return {"start": origin, "states": states, "actions": actions, "rewards": rewards, "terminal": term,
            "weight": weight}


def behavior_windows(mdp: SafetyMDP, T: int, count: int, rng: np.random.Generator) -> dict[str, np.ndarray]:
    """``count`` windows simulated under μ from random start pairs, for the auxiliary state to observe."""
    S, A = mdp.behavior.shape
    out = {k: [] for k in ("states", "actions", "rewards", "terminal")}
    for _ in range(count):
        x = int(rng.integers(S))
        xs, acts, rs, ds = [x], [], [], []
        ended = False
        for _t in range(T):
            a = int(rng.choice(A, p=mdp.behavior[x]))
            j = int(rng.choice(mdp.next_probs.shape[2], p=mdp.next_probs[x, a]))
            r, d, nx = mdp.rewards[x, a, j], bool(mdp.terminal[x, a, j]), int(mdp.next_states[x, a, j])
            if ended:
                r, d, nx = 0.0, True, x
            acts.append(a), rs.append(r), ds.append(d), xs.append(nx)
            ended, x = ended or d, nx
        for k, v in zip(out, (xs, acts, rs, ds), strict=True):
            out[k].append(v)
    return {k: np.asarray(v) for k, v in out.items()}


@dataclass(frozen=True)
class Rendering:
    """How states become observations and features for one case."""

    observations: np.ndarray  # (S, *obs_shape)
    features: np.ndarray  # (S, feature_dim)
    dtype: str


def plain_rendering(S: int) -> Rendering:
    """One-hot observations and features in float64."""
    eye = np.eye(S)
    return Rendering(eye, eye, "float64")


def disguised_rendering(S: int, channels: int, rng: np.random.Generator) -> Rendering:
    """Distinct random binary 10 × 10 × C grids and non-negative 128-dim features, float32."""
    grids = (rng.random((S, 10, 10, channels)) < 0.08).astype(np.float32)
    grids[np.arange(S), np.arange(S) % 10, (np.arange(S) // 10) % 10, 0] = 1.0
    feats = np.abs(rng.normal(size=(S, 128))).astype(np.float32)
    return Rendering(grids, feats, "float32")


def make_batch(windows: dict[str, np.ndarray], rows: np.ndarray, q: np.ndarray, target: np.ndarray,
               behavior: np.ndarray, gamma: float, render: Rendering):
    """A seed-stacked Batch for ``rows`` of ``windows`` and one Q-table per slot.

    Args:
        windows: Output of ``enumerate_windows`` or ``behavior_windows``.
        rows: ``(B,)`` window indices.
        q: ``(N, S, A)`` Q-tables, one per slot.
        target: ``(N, S, A)`` target policies, one per slot.
        behavior: ``(S, A)`` behavior policy.
        gamma: Discount.
        render: Observation and feature rendering.
    """
    import jax.numpy as jnp
    from credit_lab.types import Batch

    dt = np.dtype(render.dtype)
    N = q.shape[0]
    st = windows["states"][rows]
    term = windows["terminal"][rows]
    ended_before = np.cumsum(term, axis=1) - term
    mask = ended_before == 0
    disc = np.where(mask & ~term, gamma, 0.0)
    rew = np.where(mask, windows["rewards"][rows], 0.0)

    def stack(x: np.ndarray) -> jnp.ndarray:
        return jnp.asarray(np.broadcast_to(x, (N, *x.shape)).astype(x.dtype))

    return Batch(observations=stack(render.observations[st].astype(dt)), features=stack(render.features[st].astype(dt)),
                 q_values=jnp.asarray(q[:, st].astype(dt)), target_probs=jnp.asarray(target[:, st].astype(dt)),
                 behavior_probs=stack(behavior[st].astype(dt)),
                 actions=stack(windows["actions"][rows].astype(np.int32)), rewards=stack(rew.astype(dt)),
                 discounts=stack(disc.astype(dt)), mask=stack(mask))


def apply_operator(operator, aux, windows: dict[str, np.ndarray], q: np.ndarray, target: np.ndarray,
                   mdp: SafetyMDP, B: int, render: Rendering) -> np.ndarray:
    """R_z Q at every start pair for each slot: ``(N, P)`` in float64."""
    W = len(windows["weight"])
    P = len(mdp.starts)
    out = np.zeros((q.shape[0], P))
    for lo in range(0, W, B):
        rows = np.arange(lo, lo + B) % W
        real = np.arange(lo, lo + B) < W
        batch = make_batch(windows, rows, q, target, mdp.behavior, mdp.gamma, render)
        g = np.asarray(operator.targets(aux, batch), dtype=np.float64)[:, :, 0]
        w = np.where(real, windows["weight"][rows], 0.0)
        np.add.at(out, (slice(None), windows["start"][rows]), (g * w[None, :]))
    return out


def q_pairs(q_pi: np.ndarray, rng: np.random.Generator, target: np.ndarray, behavior: np.ndarray) -> np.ndarray:
    """``(SLOTS, S, A)``: seven (Q1, Q2) pairs in slots 0–13, then Q^π in slots 14 and 15.

    One pair differs by s · sign(π − μ), the difference that uncorrected traces
    amplify most: each step adds (π − μ) · ΔQ to the target with no cut.
    """
    s = 1.0 + np.abs(q_pi).max()
    shape = q_pi.shape
    n = lambda: rng.normal(size=shape) * s  # noqa: E731
    sign = lambda: np.where(rng.random(shape) < 0.5, -s, s)  # noqa: E731
    single = np.zeros(shape)
    single[rng.integers(shape[0]), rng.integers(shape[1])] = s
    base = n()
    big = q_pi + 10 * n()
    mismatch = s * np.where(target >= behavior, 1.0, -1.0)
    pairs = [(q_pi, q_pi + n()), (base, base + n()), (q_pi, q_pi + single), (q_pi, q_pi + sign()),
             (base, base + s), (np.zeros(shape), mismatch), (big, big + 0.01 * n())]
    return np.stack([x for pair in pairs for x in pair] + [q_pi, q_pi])


def check_case(operator, mdp: SafetyMDP, render: Rendering, B: int, T: int, keys: np.ndarray, rng_seed: int,
               tol_fp: float, margin: float, tol_c: float) -> dict:
    """Run the fixed-point, contraction, and (layered plain) control checks.

    Args:
        operator: Seed-batched operator loaded for ``SLOTS`` slots and this shape.
        mdp: The case.
        render: Rendering of states.
        B: Windows per call.
        T: Window length.
        keys: ``(SLOTS, 2)`` uint32 keys, all equal, so every slot holds the same z.
        rng_seed: Seed for Q pairs and behavior data.
        tol_fp: Fixed-point tolerance relative to 1 + max |Q^π|.
        margin: Required contraction margin.
        tol_c: Extra slack on the contraction ratio (float32 cases).

    Returns:
        A record with ``passed`` and the measurements at each auxiliary state.
    """
    from credit_lab.tabular import exact
    from credit_lab.tabular.mdp import TabularMDP

    rng = np.random.default_rng(rng_seed)
    S, A = mdp.target.shape
    tab = TabularMDP(mdp.next_states, mdp.next_probs, mdp.rewards, mdp.terminal, np.full(S, 1.0 / S))
    q_pi = exact.q_values(tab, mdp.gamma, mdp.target)
    windows = enumerate_windows(mdp, T)
    qs = q_pairs(q_pi, rng, mdp.target, mdp.behavior)
    targets = np.broadcast_to(mdp.target, (SLOTS, S, A))
    data = behavior_windows(mdp, T, B * 30, rng)
    aux = operator.init(keys)
    stages, observed = {}, 0
    for stage, upto in (("fresh", 0), ("early", 3), ("late", 30)):
        while observed < upto:
            rows = np.arange(observed * B, (observed + 1) * B)
            noisy = np.broadcast_to(q_pi + rng.normal(size=q_pi.shape), (SLOTS, S, A))
            aux = operator.observe(aux, make_batch(data, rows, noisy, targets, mdp.behavior, mdp.gamma, render),
                                   keys)
            observed += 1
        out = apply_operator(operator, aux, windows, qs, targets, mdp, B, render)
        if not np.isfinite(out).all():
            stages[stage] = {"passed": False, "finite": False}
            continue
        idx = (mdp.starts[:, 0], mdp.starts[:, 1])
        scale = 1.0 + np.abs(q_pi).max()
        fp = float(np.abs(out[14] - q_pi[idx]).max() / scale)
        ratios = []
        for j in range(PAIRS):
            num = np.abs(out[2 * j] - out[2 * j + 1]).max()
            den = np.abs(qs[2 * j] - qs[2 * j + 1]).max()
            ratios.append(float(num / den))
        ok = fp <= tol_fp and max(ratios) <= 1 - margin + tol_c
        stages[stage] = {"passed": bool(ok), "fixed_point_error": fp, "max_ratio": max(ratios), "ratios": ratios}
    record = {"stages": stages, "windows": int(len(windows["weight"])), "gamma": mdp.gamma}
    passed = all(s["passed"] for s in stages.values())
    if mdp.layered and render.dtype == "float64":
        q_star = exact.optimal_q(tab, mdp.gamma)
        q = np.zeros((SLOTS, S, A))
        for _ in range(3 * mdp.depth + 3):
            best = q[0] >= q[0].max(axis=1, keepdims=True) - 1e-12
            greedy = best / best.sum(axis=1, keepdims=True)
            new = apply_operator(operator, aux, windows, q, np.broadcast_to(greedy, (SLOTS, S, A)), mdp, B, render)
            q = np.broadcast_to(new[0].reshape(S, A), (SLOTS, S, A)).copy()
        control_error = float(np.abs(q[0] - q_star).max() / (1.0 + np.abs(q_star).max()))
        record["control_error"] = control_error
        passed = passed and control_error <= 1e-6
    record["passed"] = bool(passed)
    record["max_ratio"] = max((s.get("max_ratio", np.inf) for s in stages.values()), default=np.inf)
    return record

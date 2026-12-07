"""Recurrent Q-learning with replay: double DQN, Retrace(lambda), and RBIS targets.

The agent acts epsilon-greedily, stores whole episodes with the behavior
probability of each action, and after every finished episode makes
``updates_per_episode`` gradient steps on a batch of replayed sequences: whole
episodes for the LSTM, windows of ``window`` steps for the transformer. The
discount is ``1 - 1 / max_episode_steps``.

Targets, for a transition at step t with next step t+1 (no bootstrap after the
last step of an episode):

* ``ddqn``: r_t + g * Q_target(h_{t+1}, argmax_a Q(h_{t+1}, a)).
* ``retrace``: y_t = r_t + g * (E_pi Q_target(h_{t+1}, .) + c_{t+1} (y_{t+1} - Q_target(h_{t+1}, a_{t+1}))),
  with c = lambda * min(1, pi / mu).
* ``rbis``: y_t = Q_target(h_t, a_t) + sum_k g^(k-t) * min(lambda^(k-t), prod_{i=t+1..k} pi_i / mu_i) * delta_k,
  delta_k = r_k + g * E_pi Q_target(h_{k+1}, .) - Q_target(h_k, a_k), summed over ``rbis_horizon`` steps.

``pi`` is epsilon-greedy in the online network with ``target_epsilon``.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import torch
from torch import nn

from delay_lab.references.common import (
    EpisodeCollector,
    Replay,
    device,
    epsilon_greedy,
    inputs,
    pad_batch,
    seed_everything,
)
from delay_lab.references.cores import GPTCore, LSTMCore
from delay_lab.types import TaskSpec, VecEnv


@dataclass(frozen=True)
class QConfig:
    """One reference configuration, shared by every instance."""

    core: str = "lstm"
    target: str = "ddqn"
    units: int = 128
    gpt_layers: int = 2
    gpt_heads: int = 4
    window: int = 512
    batch: int = 16
    updates_per_episode: int = 1
    learning_rate: float = 3e-4
    tau: float = 0.005
    epsilon_end: float = 0.01
    explore_fraction: float = 0.5
    trace_lambda: float = 0.95
    target_epsilon: float = 0.01
    rbis_horizon: int = 128
    replay_steps: int = 2_000_000
    min_episodes: int = 16


CONFIGS = {
    "ddqn_lstm": QConfig(core="lstm", target="ddqn"),
    "ddqn_gpt": QConfig(core="gpt", target="ddqn"),
    "retrace": QConfig(core="lstm", target="retrace"),
    "rbis": QConfig(core="lstm", target="rbis"),
}


class QNet(nn.Module):
    """Sequence core followed by a Q-value head."""

    def __init__(self, cfg: QConfig, input_dim: int, num_actions: int, max_steps: int) -> None:
        super().__init__()
        if cfg.core == "lstm":
            self.core: nn.Module = LSTMCore(input_dim, cfg.units)
        else:
            self.core = GPTCore(input_dim, cfg.units, cfg.gpt_layers, cfg.gpt_heads, cfg.window, max_steps)
        self.head = nn.Sequential(nn.Linear(cfg.units, cfg.units), nn.ReLU(), nn.Linear(cfg.units, num_actions))

    def sequence(self, x: torch.Tensor, positions: torch.Tensor) -> torch.Tensor:
        return self.head(self.core.sequence(x, positions))

    def step(self, x: torch.Tensor, state, positions: torch.Tensor):
        h, state = self.core.step(x, state, positions)
        return self.head(h), state


class RecurrentPolicy:
    """Greedy policy of a trained Q-network; values are its Q-values."""

    def __init__(self, net: QNet, num_actions: int, dev: torch.device) -> None:
        self.net, self.num_actions, self.dev = net.eval(), num_actions, dev

    def reset(self, num_envs: int) -> None:
        self.state = self.net.core.initial_state(num_envs, self.dev)
        self.t = torch.zeros(num_envs, dtype=torch.long, device=self.dev)

    @torch.no_grad()
    def step(self, observations: np.ndarray, prev_actions: np.ndarray,
             prev_rewards: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        new = torch.as_tensor(prev_actions < 0, device=self.dev)
        self.state = self.net.core.reset(self.state, new)
        self.t = torch.where(new, torch.zeros_like(self.t), self.t)
        x = torch.as_tensor(inputs(observations, prev_actions, prev_rewards, self.num_actions), device=self.dev)
        q, self.state = self.net.step(x, self.state, self.t)
        self.t = self.t + 1
        q = q.float().cpu().numpy()
        return q.argmax(axis=1).astype(np.int64), q.astype(np.float32)


def _pi(q: torch.Tensor, epsilon: float) -> torch.Tensor:
    """Epsilon-greedy probabilities of Q-values ``(..., A)``."""
    a = q.shape[-1]
    greedy = nn.functional.one_hot(q.argmax(-1), a).float()
    return epsilon / a + (1.0 - epsilon) * greedy


def targets(cfg: QConfig, q: torch.Tensor, q_tgt: torch.Tensor, batch: dict[str, torch.Tensor],
            gamma: float) -> torch.Tensor:
    """Regression targets ``(B, T)`` for the taken actions; see the module docstring.

    ``q`` and ``q_tgt`` are online and target Q-values ``(B, T, A)``. The last
    valid step of a window that is not the end of its episode bootstraps from
    the target network at that step, so it gets no target and is masked by the caller.
    """
    a, r, done, mask = batch["actions"], batch["rewards"], batch["done"], batch["mask"]
    nxt_q, nxt_tgt = q[:, 1:], q_tgt[:, 1:]
    cont = (1.0 - done[:, :-1]) * mask[:, 1:]
    if cfg.target == "ddqn":
        best = nxt_q.argmax(-1, keepdim=True)
        boot = nxt_tgt.gather(-1, best).squeeze(-1)
        y = r[:, :-1] + gamma * cont * boot
        last = r[:, -1:]
        return torch.cat([y, last], dim=1)
    pi_next = _pi(nxt_q, cfg.target_epsilon)
    expected = (pi_next * nxt_tgt).sum(-1)
    q_taken_tgt = q_tgt.gather(-1, a[..., None]).squeeze(-1)
    pi_taken = _pi(q, cfg.target_epsilon).gather(-1, a[..., None]).squeeze(-1)
    rho = pi_taken / batch["mu"].clamp(min=1e-6)
    B, T = r.shape
    if cfg.target == "retrace":
        c = cfg.trace_lambda * rho.clamp(max=1.0)
        y = torch.zeros_like(r)
        y[:, T - 1] = r[:, T - 1]
        for t in range(T - 2, -1, -1):
            corr = c[:, t + 1] * (y[:, t + 1] - q_taken_tgt[:, t + 1])
            y[:, t] = r[:, t] + gamma * cont[:, t] * (expected[:, t] + corr)
        return y
    # rbis
    delta = torch.zeros_like(r)
    delta[:, :-1] = r[:, :-1] + gamma * cont * expected - q_taken_tgt[:, :-1]
    delta[:, -1] = r[:, -1] - q_taken_tgt[:, -1]
    delta = delta * mask
    log_rho = torch.log(rho.clamp(min=1e-12))
    cum = torch.cumsum(log_rho, dim=1)
    alive = torch.cumprod(torch.cat([torch.ones(B, 1, device=r.device), cont], dim=1), dim=1)  # within episode
    y = q_taken_tgt.clone()
    for j in range(min(cfg.rbis_horizon, T)):
        d = delta[:, j:]
        if j == 0:
            coef = torch.ones_like(d)
        else:
            prod = torch.exp(cum[:, j:] - cum[:, :T - j])
            coef = torch.minimum(torch.full_like(prod, cfg.trace_lambda ** j), prod)
            coef = coef * (alive[:, j:] / alive[:, :T - j].clamp(min=1e-12))
        y[:, :T - j] = y[:, :T - j] + (gamma ** j) * coef * d
    return y


def train_q(cfg: QConfig, spec: TaskSpec, env: VecEnv, seed: int) -> RecurrentPolicy:
    """Train one recurrent Q agent until the episode budget is used."""
    rng = seed_everything(seed)
    dev = device()
    input_dim = spec.obs_dim + spec.num_actions + 1
    net = QNet(cfg, input_dim, spec.num_actions, spec.max_episode_steps).to(dev)
    target_net = copy.deepcopy(net).requires_grad_(False)
    opt = torch.optim.Adam(net.parameters(), lr=cfg.learning_rate)
    gamma = 1.0 - 1.0 / spec.max_episode_steps
    replay = Replay(cfg.replay_steps, rng)
    collector = EpisodeCollector(env, spec.num_actions)
    x = collector.start()
    actor = RecurrentPolicy(net, spec.num_actions, dev)
    actor.reset(spec.num_envs)
    new_episode = torch.ones(spec.num_envs, dtype=torch.bool, device=dev)
    while True:
        epsilon = max(cfg.epsilon_end, 1.0 - (1.0 - cfg.epsilon_end) * collector.episodes_done
                      / (cfg.explore_fraction * spec.episode_budget))
        with torch.no_grad():
            actor.state = net.core.reset(actor.state, new_episode)
            actor.t = torch.where(new_episode, torch.zeros_like(actor.t), actor.t)
            q, actor.state = net.step(torch.as_tensor(x, device=dev), actor.state, actor.t)
            actor.t = actor.t + 1
        actions, mu = epsilon_greedy(q.float().cpu().numpy(), epsilon, rng)
        finished = collector.step(actions, mu)
        if finished is None:
            break
        x = collector.x
        new_episode = torch.as_tensor(collector.new_episode, device=dev)
        for episode in finished:
            replay.add(episode)
            if len(replay.episodes) >= cfg.min_episodes:
                for _ in range(cfg.updates_per_episode):
                    _update(cfg, net, target_net, opt, replay, rng, dev, gamma)
    return RecurrentPolicy(net, spec.num_actions, dev)


def _update(cfg: QConfig, net: QNet, target_net: QNet, opt: torch.optim.Optimizer, replay: Replay,
            rng: np.random.Generator, dev: torch.device, gamma: float) -> None:
    episodes = replay.sample(cfg.batch)
    if cfg.core == "gpt":
        starts = np.array([rng.integers(0, max(1, len(e.actions) - cfg.window + 1)) for e in episodes])
        batch = pad_batch(episodes, dev, starts, cfg.window + 1)
    else:
        batch = pad_batch(episodes, dev)
    net.train()
    q = net.sequence(batch["x"], batch["positions"])
    with torch.no_grad():
        q_tgt = target_net.sequence(batch["x"], batch["positions"])
        y = targets(cfg, q.detach(), q_tgt, batch, gamma)
    mask = batch["mask"].clone()
    if cfg.core == "gpt":
        # The last step of a window without the episode's end has no next step in the window.
        last = mask.sum(1).long() - 1
        rows = torch.arange(len(last), device=dev)
        mask[rows, last] = batch["done"][rows, last]
    taken = q.gather(-1, batch["actions"][..., None]).squeeze(-1)
    loss = (nn.functional.smooth_l1_loss(taken, y, reduction="none") * mask).sum() / mask.sum().clamp(min=1.0)
    opt.zero_grad()
    loss.backward()
    nn.utils.clip_grad_norm_(net.parameters(), 10.0)
    opt.step()
    with torch.no_grad():
        for p, pt in zip(net.parameters(), target_net.parameters(), strict=True):
            pt.mul_(1.0 - cfg.tau).add_(cfg.tau * p)


def make_train(name: str) -> Callable[[TaskSpec, VecEnv, int], RecurrentPolicy]:
    """The ``train`` function of reference ``name``."""
    cfg = CONFIGS[name]

    def train(spec: TaskSpec, env: VecEnv, seed: int) -> RecurrentPolicy:
        return train_q(cfg, spec, env, seed)

    train.__doc__ = f"Train the {name} reference agent."
    return train

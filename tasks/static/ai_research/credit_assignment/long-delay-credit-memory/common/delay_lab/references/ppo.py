"""Recurrent PPO with GAE(lambda).

Rollouts of ``rollout`` steps per copy; the LSTM state at the start of each
rollout is stored and the rollout is replayed with truncated backpropagation
through it, resetting the state where an episode starts. Advantages use
GAE with ``gae_lambda`` and discount ``1 - 1 / max_episode_steps``. The
returned policy is greedy in the learned action distribution; its action
values are the critic's state value for every action.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch
from torch import nn

from delay_lab.references.common import device, inputs, seed_everything
from delay_lab.types import BudgetExhausted, TaskSpec, VecEnv


@dataclass(frozen=True)
class PPOConfig:
    """The single PPO configuration."""

    units: int = 128
    rollout: int = 128
    epochs: int = 4
    minibatches: int = 4
    learning_rate: float = 3e-4
    clip: float = 0.2
    gae_lambda: float = 0.95
    entropy: float = 0.01
    value_coef: float = 0.5


CONFIG = PPOConfig()


class ActorCritic(nn.Module):
    """Shared LSTM with policy and value heads."""

    def __init__(self, input_dim: int, num_actions: int, units: int) -> None:
        super().__init__()
        self.embed = nn.Sequential(nn.Linear(input_dim, units), nn.ReLU())
        self.cell = nn.LSTMCell(units, units)
        self.pi = nn.Linear(units, num_actions)
        self.v = nn.Linear(units, 1)
        self.units = units

    def step(self, x: torch.Tensor, state: tuple[torch.Tensor, torch.Tensor], start: torch.Tensor):
        keep = (~start).float()[:, None]
        h, c = self.cell(self.embed(x), (state[0] * keep, state[1] * keep))
        return self.pi(h), self.v(h).squeeze(-1), (h, c)


class PPOPolicy:
    """Greedy policy of a trained actor-critic."""

    def __init__(self, net: ActorCritic, num_actions: int, dev: torch.device) -> None:
        self.net, self.num_actions, self.dev = net.eval(), num_actions, dev

    def reset(self, num_envs: int) -> None:
        z = torch.zeros(num_envs, self.net.units, device=self.dev)
        self.state = (z, z.clone())

    @torch.no_grad()
    def step(self, observations: np.ndarray, prev_actions: np.ndarray,
             prev_rewards: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        x = torch.as_tensor(inputs(observations, prev_actions, prev_rewards, self.num_actions), device=self.dev)
        logits, v, self.state = self.net.step(x, self.state, torch.as_tensor(prev_actions < 0, device=self.dev))
        values = v[:, None].expand(-1, self.num_actions)
        return logits.argmax(-1).cpu().numpy().astype(np.int64), values.float().cpu().numpy()


def train(spec: TaskSpec, env: VecEnv, seed: int) -> PPOPolicy:
    """Train recurrent PPO until the episode budget is used."""
    cfg = CONFIG
    seed_everything(seed)
    gen = torch.Generator().manual_seed(seed)
    dev = device()
    n, A = spec.num_envs, spec.num_actions
    net = ActorCritic(spec.obs_dim + A + 1, A, cfg.units).to(dev)
    opt = torch.optim.Adam(net.parameters(), lr=cfg.learning_rate)
    gamma = 1.0 - 1.0 / spec.max_episode_steps
    obs = env.reset()
    prev_a, prev_r = np.full(n, -1), np.zeros(n, np.float32)
    z = torch.zeros(n, cfg.units, device=dev)
    state = (z, z.clone())
    while True:
        start_state = (state[0].detach(), state[1].detach())
        xs, starts, acts, logps, vals, rews, dones = [], [], [], [], [], [], []
        exhausted = False
        for _ in range(cfg.rollout):
            x = torch.as_tensor(inputs(obs, prev_a, prev_r, A), device=dev)
            start = torch.as_tensor(prev_a < 0, device=dev)
            with torch.no_grad():
                logits, v, state = net.step(x, state, start)
                dist = torch.distributions.Categorical(logits=logits.cpu())
                a = torch.multinomial(dist.probs, 1, generator=gen).squeeze(-1)
            try:
                obs, r, d = env.step(a.numpy().astype(np.int64))
            except BudgetExhausted:
                exhausted = True
                break
            xs.append(x), starts.append(start), acts.append(a.to(dev)), logps.append(dist.log_prob(a).to(dev))
            vals.append(v), rews.append(torch.as_tensor(r, device=dev)), dones.append(torch.as_tensor(d, device=dev))
            prev_a = np.where(d, -1, a.numpy())
            prev_r = np.where(d, 0.0, r).astype(np.float32)
        if len(xs) < 2:
            break
        with torch.no_grad():
            x = torch.as_tensor(inputs(obs, prev_a, prev_r, A), device=dev)
            _, last_v, _ = net.step(x, state, torch.as_tensor(prev_a < 0, device=dev))
        _ppo_update(cfg, net, opt, start_state, xs, starts, acts, logps, vals, rews, dones, last_v, gamma, gen)
        if exhausted:
            break
    return PPOPolicy(net, A, dev)


def _ppo_update(cfg: PPOConfig, net: ActorCritic, opt, start_state, xs, starts, acts, logps, vals, rews, dones,
                last_v, gamma: float, gen: torch.Generator) -> None:
    X, S, Aa, LP = torch.stack(xs), torch.stack(starts), torch.stack(acts), torch.stack(logps)
    V, R, D = torch.stack(vals), torch.stack(rews).float(), torch.stack(dones).float()
    T, n = R.shape
    adv = torch.zeros_like(R)
    running = torch.zeros(n, device=R.device)
    for t in range(T - 1, -1, -1):
        nxt = last_v if t == T - 1 else V[t + 1]
        delta = R[t] + gamma * (1 - D[t]) * nxt - V[t]
        running = delta + gamma * cfg.gae_lambda * (1 - D[t]) * running
        adv[t] = running
    ret = adv + V
    adv = (adv - adv.mean()) / (adv.std() + 1e-8)
    for _ in range(cfg.epochs):
        perm = torch.randperm(n, generator=gen).to(R.device)
        for idx in perm.chunk(cfg.minibatches):
            state = (start_state[0][idx], start_state[1][idx])
            logits_all, v_all = [], []
            for t in range(T):
                logits, v, state = net.step(X[t, idx], state, S[t, idx])
                logits_all.append(logits), v_all.append(v)
            dist = torch.distributions.Categorical(logits=torch.stack(logits_all))
            new_lp = dist.log_prob(Aa[:, idx])
            ratio = torch.exp(new_lp - LP[:, idx])
            a_mb = adv[:, idx]
            policy_loss = -torch.min(ratio * a_mb, ratio.clamp(1 - cfg.clip, 1 + cfg.clip) * a_mb).mean()
            value_loss = (torch.stack(v_all) - ret[:, idx]).pow(2).mean()
            loss = policy_loss + cfg.value_coef * value_loss - cfg.entropy * dist.entropy().mean()
            opt.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(net.parameters(), 0.5)
            opt.step()

"""Pieces shared by the reference agents: device choice, inputs, episode collection, replay."""

from __future__ import annotations

import os
import random
from dataclasses import dataclass, field

import numpy as np
import torch

from delay_lab.types import BudgetExhausted, VecEnv


def device() -> torch.device:
    """CUDA when available unless ``DELAY_LAB_DEVICE=cpu``."""
    if os.environ.get("DELAY_LAB_DEVICE", "auto") != "cpu" and torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def seed_everything(seed: int) -> np.random.Generator:
    """Seed Python, NumPy, and PyTorch; return a generator for the agent's own sampling."""
    random.seed(seed)
    np.random.seed(seed % 2**32)
    torch.manual_seed(seed)
    return np.random.default_rng(seed)


def inputs(obs: np.ndarray, prev_actions: np.ndarray, prev_rewards: np.ndarray, num_actions: int) -> np.ndarray:
    """Network input per copy: observation, one-hot previous action (zeros at the first step), previous reward."""
    onehot = np.zeros((len(obs), num_actions), np.float32)
    has_prev = prev_actions >= 0
    onehot[np.flatnonzero(has_prev), prev_actions[has_prev]] = 1.0
    return np.concatenate([obs.astype(np.float32), onehot, prev_rewards.astype(np.float32)[:, None]], axis=1)


@dataclass
class Episode:
    """One finished training episode: per-step network inputs, actions, rewards, behavior probabilities."""

    x: np.ndarray
    actions: np.ndarray
    rewards: np.ndarray
    mu: np.ndarray


@dataclass
class EpisodeCollector:
    """Steps a ``VecEnv`` and assembles finished episodes per copy.

    Call :meth:`start` once, then :meth:`step` with the chosen actions and
    their behavior probabilities. ``step`` returns the finished episodes and
    ``None`` once the budget is used.
    """

    env: VecEnv
    num_actions: int
    x: np.ndarray = field(init=False)
    episodes_done: int = 0

    def start(self) -> np.ndarray:
        """Reset the environment; return the first network inputs."""
        n = self.env.num_envs
        obs = self.env.reset()
        self.x = inputs(obs, np.full(n, -1), np.zeros(n, np.float32), self.num_actions)
        self.buffers: list[list[tuple[np.ndarray, int, float, float]]] = [[] for _ in range(n)]
        self.new_episode = np.ones(n, bool)
        return self.x

    def step(self, actions: np.ndarray, mu: np.ndarray) -> list[Episode] | None:
        """Apply ``actions``; return finished episodes, or ``None`` when the budget is exhausted."""
        try:
            obs, rewards, dones = self.env.step(actions)
        except BudgetExhausted:
            return None
        finished = []
        for i in range(len(actions)):
            self.buffers[i].append((self.x[i], int(actions[i]), float(rewards[i]), float(mu[i])))
            if dones[i]:
                xs, acts, rews, mus = zip(*self.buffers[i], strict=True)
                finished.append(Episode(np.stack(xs), np.array(acts), np.array(rews, np.float32),
                                        np.array(mus, np.float32)))
                self.buffers[i] = []
        self.episodes_done += len(finished)
        prev_a = np.where(dones, -1, actions)
        prev_r = np.where(dones, 0.0, rewards).astype(np.float32)
        self.x = inputs(obs, prev_a, prev_r, self.num_actions)
        self.new_episode = dones.astype(bool)
        return finished


class Replay:
    """Uniform replay of whole episodes, holding at most ``capacity`` environment steps."""

    def __init__(self, capacity: int, rng: np.random.Generator) -> None:
        self.capacity, self.rng = capacity, rng
        self.episodes: list[Episode] = []
        self.size = 0

    def add(self, episode: Episode) -> None:
        self.episodes.append(episode)
        self.size += len(episode.actions)
        while self.size > self.capacity and len(self.episodes) > 1:
            self.size -= len(self.episodes.pop(0).actions)

    def sample(self, n: int) -> list[Episode]:
        return [self.episodes[i] for i in self.rng.integers(0, len(self.episodes), size=n)]


def pad_batch(episodes: list[Episode], dev: torch.device, start: np.ndarray | None = None,
              length: int | None = None) -> dict[str, torch.Tensor]:
    """Stack episodes (or windows of them) into padded tensors.

    Args:
        episodes: Episodes to stack.
        dev: Target device.
        start: Optional first step of each window.
        length: Window length; the whole episode if ``None``.

    Returns:
        ``x (B,T,D)``, ``actions``, ``rewards``, ``mu``, ``mask`` (valid steps),
        ``done`` (1 on an episode's last step), and ``positions`` (step index in the episode).
    """
    start = np.zeros(len(episodes), np.int64) if start is None else start
    spans = [(s, min(len(e.actions), s + length) if length else len(e.actions)) for e, s in zip(episodes, start,
                                                                                                strict=True)]
    T = max(b - a for a, b in spans)
    B, D = len(episodes), episodes[0].x.shape[1]
    x = np.zeros((B, T, D), np.float32)
    act = np.zeros((B, T), np.int64)
    rew = np.zeros((B, T), np.float32)
    mu = np.ones((B, T), np.float32)
    mask = np.zeros((B, T), np.float32)
    done = np.zeros((B, T), np.float32)
    pos = np.zeros((B, T), np.int64)
    for i, (e, (a, b)) in enumerate(zip(episodes, spans, strict=True)):
        n = b - a
        x[i, :n], act[i, :n], rew[i, :n], mu[i, :n] = e.x[a:b], e.actions[a:b], e.rewards[a:b], e.mu[a:b]
        mask[i, :n] = 1.0
        pos[i, :n] = np.arange(a, b)
        if b == len(e.actions):
            done[i, n - 1] = 1.0
    t = {"x": x, "actions": act, "rewards": rew, "mu": mu, "mask": mask, "done": done, "positions": pos}
    return {k: torch.as_tensor(v, device=dev) for k, v in t.items()}


def epsilon_greedy(q: np.ndarray, epsilon: float, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """Sample epsilon-greedy actions from Q-values ``(N, A)``; return actions and their probabilities."""
    n, a = q.shape
    greedy = q.argmax(axis=1)
    explore = rng.random(n) < epsilon
    actions = np.where(explore, rng.integers(0, a, size=n), greedy)
    mu = epsilon / a + (1.0 - epsilon) * (actions == greedy)
    return actions.astype(np.int64), mu.astype(np.float32)

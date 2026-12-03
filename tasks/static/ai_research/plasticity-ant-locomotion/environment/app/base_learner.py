"""The base learner: standard PPO, and your starting point.

Generalised advantage estimation (gamma 0.99, lambda 0.95), then 10 epochs of clipped-surrogate updates
(clip 0.2) over the 2,048 transitions in mini-batches of 128, with Adam at learning rate 1e-4 and its
default betas, and advantages normalised over the rollout. The value network is trained on the squared
error to the returns. The end of an episode is treated as the end of the return, whether the ant fell or
the 1,000 steps ran out. This is the PPO of the paper's code.

A learner is any class named `Learner` with these four methods. The protocol builds a new object at the
start of every segment, so nothing kept on `self` survives a segment; write what you need to `state_dir`
in `end_segment` and read it back in `__init__`. The base learner keeps its Adam state this way.
"""

from __future__ import annotations

from pathlib import Path

import torch

LR = 1e-4
GAMMA, LAMBDA = 0.99, 0.95
CLIP = 0.2
EPOCHS, MINIBATCH = 10, 128


def log_prob(
    mean: torch.Tensor, log_std: torch.Tensor, action: torch.Tensor
) -> torch.Tensor:
    """Log density of the actions under the policy's diagonal Gaussian."""
    z = (action - mean) / log_std.exp()
    return (-0.5 * z.pow(2) - log_std - 0.9189385332046727).sum(-1)


def advantages(
    agent: torch.nn.Module, batch: dict
) -> tuple[torch.Tensor, torch.Tensor]:
    """(normalised advantages, value targets) by generalised advantage estimation over one rollout."""
    with torch.no_grad():
        value = agent.value(batch["obs"]).squeeze(-1)
        next_value = agent.value(batch["next_obs"]).squeeze(-1)
    go_on = 1 - batch["done"]
    delta = batch["reward"] + GAMMA * next_value * go_on - value
    adv = torch.zeros_like(delta)
    running = 0.0
    for t in range(len(delta) - 1, -1, -1):
        running = delta[t] + GAMMA * LAMBDA * go_on[t] * running
        adv[t] = running
    target = adv + value
    adv = adv - adv.mean()
    return adv / adv.std(), target


class Learner:
    def __init__(self, agent: torch.nn.Module, state_dir: str) -> None:
        """Called at the start of every segment.

        Args:
            agent: The networks (`agent.policy`, `agent.value`, `agent.log_std`), holding the previous
                segment's result. Change their parameters in place; do not replace the object or its layers.
            state_dir: A directory that persists across the segments of one run.
        """
        self.agent = agent
        self.state = Path(state_dir) / "adam.pt"
        self.optimizer = torch.optim.Adam(agent.parameters(), lr=LR)
        if self.state.exists():
            self.optimizer.load_state_dict(torch.load(self.state, weights_only=True))

    def start_segment(self, segment: int, steps: int) -> None:
        """Called once before the first step of the segment (1-based) of `steps` environment steps."""

    def update(self, batch: dict) -> None:
        """Learn from the 2,048 transitions just collected.

        Args:
            batch: Tensors in time order: `obs` [2048, 111], `action` [2048, 8] (as sampled), `log_prob` [2048] (of `action` under the policy that acted), `reward` [2048],
                `next_obs` [2048, 111], `terminated` [2048] (1 where the ant fell) and `done` [2048] (1
                where the episode ended for any reason; the next row starts a new episode).
        """
        adv, target = advantages(self.agent, batch)
        n = len(adv)
        for _ in range(EPOCHS):
            perm = torch.randperm(n)
            for i in range(0, n, MINIBATCH):
                idx = perm[i : i + MINIBATCH]
                mean = self.agent.policy(batch["obs"][idx])
                ratio = (
                    log_prob(mean, self.agent.log_std, batch["action"][idx])
                    - batch["log_prob"][idx]
                ).exp()
                surrogate = torch.min(
                    ratio * adv[idx], ratio.clamp(1 - CLIP, 1 + CLIP) * adv[idx]
                )
                value_loss = (
                    (self.agent.value(batch["obs"][idx]).squeeze(-1) - target[idx])
                    .pow(2)
                    .mean()
                )
                loss = -surrogate.mean() + value_loss
                self.optimizer.zero_grad(set_to_none=True)
                loss.backward()
                self.optimizer.step()

    def end_segment(self) -> None:
        """Called after the last step of the segment, before the networks are saved."""
        torch.save(self.optimizer.state_dict(), self.state)

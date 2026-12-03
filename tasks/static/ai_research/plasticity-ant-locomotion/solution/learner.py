"""Reference learner: PPO with L2 regularisation and continual backpropagation.

Three changes to the base learner, after Dohare et al., "Loss of plasticity in deep continual learning"
(Nature 2024) and the authors' code (lop/algos/rl/ppo.py, lop/algos/gnt.py, lop/rl/cfg/sant/cbp.yml):

- Adam with betas (0.99, 0.99), so the two moment estimates track the same horizon.
- Weight decay 1e-4 on all parameters, applied as an L2 term in the gradient.
- Continual backpropagation on the four hidden layers (two in the policy, two in the value network). Each
  hidden unit has a utility: a running average (decay 0.99, bias-corrected by the unit's age) of its mean
  absolute activation over the mini-batch times the mean magnitude of its outgoing weights. After every
  mini-batch update, each layer replaces REPLACEMENT_RATE times its number of units older than MATURITY
  updates; that number is below one, so it is the probability of replacing a single unit. The mature unit
  with the lowest utility gets fresh incoming weights, a zero bias and zero outgoing weights. Adam's moments
  are left as they are.

The Adam state, utilities, ages and the random generator are kept in `state_dir` between segments.
"""

from __future__ import annotations

import math
from pathlib import Path

import torch

LR = 1e-4
BETAS = (0.99, 0.99)
WEIGHT_DECAY = 1e-4
GAMMA, LAMBDA = 0.99, 0.95
CLIP = 0.2
EPOCHS, MINIBATCH = 10, 128
REPLACEMENT_RATE = 1e-4
MATURITY = 10_000
UTILITY_DECAY = 0.99


def log_prob(
    mean: torch.Tensor, log_std: torch.Tensor, action: torch.Tensor
) -> torch.Tensor:
    """Log density of the actions under the policy's diagonal Gaussian."""
    z = (action - mean) / log_std.exp()
    return (-0.5 * z.pow(2) - log_std - 0.5 * math.log(2 * math.pi)).sum(-1)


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
        self.agent = agent
        self.path = Path(state_dir) / "continual_backprop.pt"
        self.optimizer = torch.optim.Adam(
            agent.parameters(), lr=LR, betas=BETAS, weight_decay=WEIGHT_DECAY
        )
        # (incoming layer, outgoing layer) of every hidden layer: indices 0, 2, 4 of each Sequential are Linear.
        self.groups = [
            (net[i], net[i + 2]) for net in (agent.policy, agent.value) for i in (0, 2)
        ]
        self.utility = [torch.zeros(g[0].out_features) for g in self.groups]
        self.age = [torch.zeros(g[0].out_features) for g in self.groups]
        self.replaced = 0
        self.gen = torch.Generator()
        if self.path.exists():
            saved = torch.load(self.path, weights_only=True)
            self.optimizer.load_state_dict(saved["optimizer"])
            self.utility, self.age, self.replaced = (
                saved["utility"],
                saved["age"],
                saved["replaced"],
            )
            self.gen.set_state(saved["generator"])
        self.activations: list[torch.Tensor | None] = [None] * len(self.groups)
        for j, net in enumerate((agent.policy, agent.value)):
            for i in (1, 3):  # the two ReLU modules
                index = 2 * j + i // 2
                net[i].register_forward_hook(
                    lambda _m, _i, out, k=index: self.activations.__setitem__(
                        k, out.detach()
                    )
                )

    def start_segment(self, segment: int, steps: int) -> None:
        """Nothing to prepare."""

    @torch.no_grad()
    def replace_units(self) -> None:
        """Update utilities from the last forward pass and replace the units that are due."""
        for j, (incoming, outgoing) in enumerate(self.groups):
            self.age[j] += 1
            contribution = outgoing.weight.abs().mean(0) * self.activations[
                j
            ].abs().mean(0)
            self.utility[j].mul_(UTILITY_DECAY).add_((1 - UTILITY_DECAY) * contribution)
            mature = torch.where(self.age[j] > MATURITY)[0]
            if len(mature) == 0:
                continue
            expected = REPLACEMENT_RATE * len(mature)
            count = (
                int(expected)
                if expected >= 1
                else int(torch.rand(1, generator=self.gen).item() <= expected)
            )
            if count == 0:
                continue
            corrected = self.utility[j] / (1 - UTILITY_DECAY ** self.age[j])
            units = mature[torch.topk(-corrected[mature], count)[1]]
            bound = math.sqrt(3.0 / incoming.in_features)
            incoming.weight[units] = torch.empty(count, incoming.in_features).uniform_(
                -bound, bound, generator=self.gen
            )
            incoming.bias[units] = 0.0
            outgoing.weight[:, units] = 0.0
            self.utility[j][units] = 0.0
            self.age[j][units] = 0.0
            self.replaced += count

    def update(self, batch: dict) -> None:
        """PPO on one rollout, with unit replacement after every mini-batch."""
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
                if REPLACEMENT_RATE > 0:
                    self.replace_units()

    def end_segment(self) -> None:
        """Save what the next segment's object needs."""
        state = {
            "optimizer": self.optimizer.state_dict(),
            "utility": self.utility,
            "age": self.age,
        }
        torch.save(
            {**state, "replaced": self.replaced, "generator": self.gen.get_state()},
            self.path,
        )

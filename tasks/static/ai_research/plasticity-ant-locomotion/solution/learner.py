"""Reference learner: PPO with L2 regularisation and continual backpropagation.

Three changes to the base learner, after Dohare et al., "Loss of plasticity in deep continual learning"
(Nature 2024):

- Adam with betas (0.99, 0.99), so the two moment estimates track the same horizon.
- Weight decay 1e-3 on all weights, applied as an L2 penalty in the gradient.
- Continual backpropagation on the four hidden layers (two in the policy, two in the value network). Each
  hidden unit has a utility, a running average (decay 0.99) of its mean absolute activation times the summed
  magnitude of its outgoing weights. After every mini-batch update, a fraction REPLACEMENT_RATE of the units
  older than MATURITY updates is due for replacement in each layer; the fractions accumulate, and when one
  whole unit is due the mature unit with the lowest utility gets fresh incoming weights, zero outgoing
  weights, and zeroed Adam moments.

The Adam state, utilities, ages and accumulated fractions are kept in `state_dir` between segments.
"""

import math
from pathlib import Path

import torch

LR = 1e-4
BETAS = (0.99, 0.99)
WEIGHT_DECAY = 1e-3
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
    """(advantages, value targets) by generalised advantage estimation over one rollout."""
    with torch.no_grad():
        value = agent.value(batch["obs"]).squeeze(-1)
        next_value = agent.value(batch["next_obs"]).squeeze(-1)
    delta = batch["reward"] + GAMMA * next_value * (1 - batch["terminated"]) - value
    adv = torch.zeros_like(delta)
    running = 0.0
    for t in range(len(delta) - 1, -1, -1):
        running = delta[t] + GAMMA * LAMBDA * (1 - batch["done"][t]) * running
        adv[t] = running
    return adv, adv + value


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
        self.due = [0.0 for _ in self.groups]
        self.replaced = 0
        if self.path.exists():
            saved = torch.load(self.path, weights_only=True)
            self.optimizer.load_state_dict(saved["optimizer"])
            self.utility, self.age, self.due = (
                saved["utility"],
                saved["age"],
                saved["due"],
            )
            self.replaced = saved["replaced"]
        self.activations: list[torch.Tensor | None] = [None] * len(self.groups)
        for j, (incoming, _) in enumerate(self.groups):
            incoming.register_forward_hook(
                lambda _m, _i, out, j=j: self.activations.__setitem__(j, out.detach())
            )

    def start_segment(self, segment: int, steps: int) -> None:
        """Nothing to prepare."""

    def reinitialise(self, j: int, unit: int) -> None:
        """Give one hidden unit fresh incoming weights and take it out of the function the network computes."""
        incoming, outgoing = self.groups[j]
        bound = 1.0 / math.sqrt(incoming.in_features)
        with torch.no_grad():
            incoming.weight[unit].uniform_(-bound, bound)
            incoming.bias[unit].uniform_(-bound, bound)
            outgoing.weight[:, unit] = 0.0
        for p, index in (
            (incoming.weight, unit),
            (incoming.bias, unit),
            (outgoing.weight, (slice(None), unit)),
        ):
            state = self.optimizer.state.get(p)
            if state:
                state["exp_avg"][index] = 0.0
                state["exp_avg_sq"][index] = 0.0
        self.utility[j][unit] = 0.0
        self.age[j][unit] = 0.0
        self.replaced += 1

    def replace_units(self) -> None:
        """Update utilities from the last forward pass and replace the units that are due."""
        for j, (_, outgoing) in enumerate(self.groups):
            h = torch.tanh(self.activations[j])
            contribution = h.abs().mean(0) * outgoing.weight.detach().abs().sum(0)
            self.utility[j].mul_(UTILITY_DECAY).add_((1 - UTILITY_DECAY) * contribution)
            self.age[j] += 1
            mature = self.age[j] > MATURITY
            self.due[j] += REPLACEMENT_RATE * int(mature.sum())
            while self.due[j] >= 1.0 and mature.any():
                self.due[j] -= 1.0
                unit = int(torch.where(mature, self.utility[j], torch.inf).argmin())
                self.reinitialise(j, unit)
                mature[unit] = False

    def update(self, batch: dict) -> None:
        """PPO on one rollout, with unit replacement after every mini-batch."""
        adv, target = advantages(self.agent, batch)
        adv = (adv - adv.mean()) / (adv.std() + 1e-8)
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
        torch.save(
            {
                "optimizer": self.optimizer.state_dict(),
                "utility": self.utility,
                "age": self.age,
                "due": self.due,
                "replaced": self.replaced,
            },
            self.path,
        )

"""Fresh, independently trained discriminators for adjacent class pairs."""

import math

import torch
from torch import nn
from torch.nn import functional as F

from .augmentation import reflected_crop
from .inference import fixed_chunks


class ConvStage(nn.Sequential):
    def __init__(self, incoming, outgoing, stride):
        super().__init__(nn.Conv2d(incoming, outgoing, 3, stride, 1, bias=False),
                         nn.GroupNorm(8, outgoing), nn.SiLU())


class PairNetwork(nn.Module):
    """Compact convnet without batch-dependent normalization."""

    def __init__(self, channels, generator):
        super().__init__()
        with torch.random.fork_rng(devices=[]):
            self.stages = nn.Sequential(ConvStage(channels, 48, 1),
                                        ConvStage(48, 64, 2),
                                        ConvStage(64, 96, 1),
                                        ConvStage(96, 128, 2),
                                        ConvStage(128, 128, 1),
                                        ConvStage(128, 160, 2))
            self.output = nn.Linear(320, 2)
        self.reset(generator)

    @torch.no_grad()
    def reset(self, generator):
        for module in self.modules():
            if isinstance(module, (nn.Conv2d, nn.Linear)):
                nn.init.kaiming_uniform_(module.weight, a=math.sqrt(5), generator=generator)
                if module.bias is not None:
                    module.bias.zero_()
            elif isinstance(module, nn.GroupNorm):
                module.weight.fill_(1)
                module.bias.zero_()

    def forward(self, inputs):
        features = self.stages(inputs * 2 - 1)
        pooled = torch.cat((features.mean((-1, -2)), features.amax((-1, -2))), dim=1)
        return self.output(pooled)

    def frozen_logits(self, inputs, weights):
        features = inputs * 2 - 1
        for index, stage in enumerate(self.stages):
            prefix = f"stages.{index}"
            features = F.conv2d(features, weights[f"{prefix}.0.weight"],
                                stride=stage[0].stride, padding=1)
            features = F.group_norm(features, 8, weights[f"{prefix}.1.weight"],
                                    weights[f"{prefix}.1.bias"])
            features = F.silu(features)
        pooled = torch.cat((features.mean((-1, -2)), features.amax((-1, -2))), dim=1)
        return F.linear(pooled, weights["output.weight"], weights["output.bias"])


def merge_pair_evidence(logits, pair_logits, fraction):
    """Change class odds within a pair, preserving its total probability mass."""
    conditional_logits = logits.lerp(pair_logits, fraction)
    return logits.logsumexp(dim=1, keepdim=True) + conditional_logits.log_softmax(dim=1)


class Experts:
    """Own only model snapshots, a single active optimizer, and stream counters."""

    def __init__(self, channels, device, seed, config):
        self.device = device
        self.seed = seed
        self.config = config
        initial = torch.Generator().manual_seed(seed)
        factory = lambda: PairNetwork(channels, initial).to(device, memory_format=torch.channels_last)
        self.model, self.average = factory(), factory()
        self.average.requires_grad_(False)
        self.averaged_params = list(self.average.parameters())
        self.live_params = list(self.model.parameters())
        self.rng = torch.Generator(device=device).manual_seed(seed + 827)
        self.archive = {}
        self.active = -1
        self.examples = 0
        self.optimizer = self._optimizer()

    def _optimizer(self):
        return torch.optim.AdamW(self.live_params, lr=0.0025, weight_decay=0.025,
                                 fused=self.device.type == "cuda")

    @torch.no_grad()
    def _start(self, pair):
        if self.active >= 0:
            self.archive[self.active] = {name: weight.detach().to(device="cpu", dtype=torch.bfloat16)
                                         for name, weight in self.average.state_dict().items()}
        pair_seed = self.seed + pair * 104729
        self.rng.manual_seed(pair_seed + 827)
        generator = torch.Generator(device=self.device).manual_seed(pair_seed)
        self.model.reset(generator)
        self.average.load_state_dict(self.model.state_dict())
        self.active = pair
        self.examples = 0
        self.optimizer = self._optimizer()

    def train_pair(self, inputs, labels, pair):
        if pair > self.active:
            self._start(pair)
        if pair != self.active or len(labels) == 0:
            return
        self.examples += len(labels)
        patience = self.config.get("expert_budget", 48000)
        if self.examples > patience + len(labels):
            return
        progress = min(self.examples / patience, 1.0)
        rate = 0.0025 * (0.23 + 0.77 * (1 + math.cos(math.pi * progress)) * 0.5)
        self.optimizer.param_groups[0]["lr"] = rate * min(1, 0.25 + self.examples / 512)
        self.optimizer.zero_grad(set_to_none=True)
        with torch.enable_grad():
            views = reflected_crop(inputs, self.rng, radius=4).contiguous(memory_format=torch.channels_last)
            with torch.autocast(self.device.type, dtype=torch.bfloat16,
                                enabled=self.device.type == "cuda"):
                logits = self.model(views)
                loss = F.cross_entropy(logits, labels % 2, label_smoothing=0.05)
            loss.backward()
            self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)
        with torch.no_grad():
            new_fraction = max(0.025, len(labels) / self.examples)
            torch._foreach_lerp_(self.averaged_params, self.live_params, new_fraction)

    def _logits(self, images, pair):
        if pair == self.active:
            state = {name: weight.to(torch.bfloat16) for name, weight in self.average.state_dict().items()}
        else:
            state = self.archive[pair]
        state = {key: value.to(device=self.device, dtype=torch.float32) for key, value in state.items()}
        def score(inputs):
            if self.config.get("expert_mirror", True):
                inputs = torch.cat((inputs, inputs.flip((-1,))))
            inputs = inputs.contiguous(memory_format=torch.channels_last)
            with torch.autocast(self.device.type, dtype=torch.bfloat16,
                                enabled=self.device.type == "cuda" and not self.config.get("exact_inference", False)):
                logits = self.average.frozen_logits(inputs, state).float()
            if self.config.get("expert_mirror", True):
                original, reflected = logits.chunk(2)
                logits = (original + reflected) * 0.5
            return logits

        return fixed_chunks(images, 16, score) if self.config.get("fixed_inference", False) else score(images)

    def refine(self, images, class_logits, seen):
        if self.active < 0 or class_logits.shape[1] < 2:
            return class_logits
        pairs = class_logits.shape[1] // 2
        logits = class_logits[:, :2 * pairs].reshape(len(images), pairs, 2).clone()
        hard_route = self.config.get("expert_hard", False)
        if hard_route:
            shortlist = class_logits.argmax(1, keepdim=True) // 2
        else:
            routed = logits.logsumexp(2)
            shortlist = routed.topk(min(self.config.get("expert_top", 3), pairs), dim=1).indices
        for pair in shortlist.unique().tolist():
            if pair >= pairs:
                continue
            if (pair != self.active and pair not in self.archive) or not seen[2 * pair:2 * pair + 2].all():
                continue
            selected = (shortlist == pair).any(1).nonzero().flatten()
            local = self._logits(images[selected], pair)
            trust = min(1, self.examples / 1400) if pair == self.active else 1
            before = logits[selected, pair]
            fraction = trust * self.config["expert"]
            if hard_route:
                revised = before.lerp(local, fraction)
                logits[selected, pair] = (revised - revised.amax(1, keepdim=True)
                                          + before.amax(1, keepdim=True))
            else:
                logits[selected, pair] = merge_pair_evidence(before, local, fraction)
        return torch.cat((logits.flatten(1), class_logits[:, 2 * pairs:]), dim=1)

    def state_dict(self):
        return {"seed": self.seed, "active": self.active, "examples": self.examples,
                "model": self.model.state_dict(), "average": self.average.state_dict(),
                "archive": self.archive, "optimizer": self.optimizer.state_dict(),
                "rng": self.rng.get_state()}

    def load_state_dict(self, state):
        self.seed, self.active, self.examples = state["seed"], state["active"], state["examples"]
        self.model.load_state_dict(state["model"])
        self.average.load_state_dict(state["average"])
        self.archive = state["archive"]
        self.optimizer.load_state_dict(state["optimizer"])
        self.rng.set_state(state["rng"])

"""Optional contrastively trained representation, frozen before collecting its moments."""

import torch
from torch import nn
from torch.nn import functional as F

from .experts import ConvStage


class ContrastiveEncoder(nn.Module):
    dimension = 768

    def __init__(self, channels, seed):
        with torch.random.fork_rng(devices=[]):
            super().__init__()
            torch.random.default_generator.manual_seed(seed)
            self.low = nn.Sequential(ConvStage(channels, 48, 1), ConvStage(48, 64, 2))
            self.mid = nn.Sequential(ConvStage(64, 80, 1), ConvStage(80, 96, 2))
            self.high = nn.Sequential(ConvStage(96, 128, 1), ConvStage(128, 128, 2))
            self.project = nn.Sequential(nn.Linear(128, 256), nn.LayerNorm(256), nn.GELU(),
                                         nn.Linear(256, 128))

    def stages(self, images):
        low = self.low(images * 2 - 1)
        mid = self.mid(low)
        high = self.high(mid)
        return low, mid, high

    def encode(self, images):
        low, mid, high = self.stages(images)
        maps = [F.adaptive_avg_pool2d(feats, (2, 2)).flatten(1).float()
                for feats in (low, mid, high)]
        return torch.cat((maps[0], maps[1], high.mean((-1, -2)).float()), dim=1)

    def forward(self, images):
        high = self.stages(images)[-1]
        return F.normalize(self.project(high.mean((-1, -2))).float(), dim=1)


def view(inputs, generator):
    batch = len(inputs)
    draws = torch.rand((12, batch), device=inputs.device, generator=generator)
    params = inputs.new_zeros(batch, 2, 3)
    params[:, 0, 0] = (0.62 + 0.53 * draws[0]) * torch.where(draws[1] < 0.5, -1, 1)
    params[:, 1, 1] = 0.62 + 0.53 * draws[2]
    params[:, :, 2] = (draws[3:5].T - 0.5) * 0.52
    grid = F.affine_grid(params, inputs.shape, align_corners=False)
    output = F.grid_sample(inputs, grid, padding_mode="reflection", align_corners=False)
    gray = output.mean(1, keepdim=True)
    saturation = torch.where(draws[5] < 0.16, 0, 0.45 + 1.15 * draws[6])[:, None, None, None]
    output = gray + (output - gray) * saturation
    output = (output - 0.5) * (0.65 + 0.72 * draws[7])[:, None, None, None] + 0.5
    output += ((draws[8] - 0.5) * 0.42)[:, None, None, None]
    return output.clamp_(0, 1)


class Anchor:
    def __init__(self, channels, device, seed, budget):
        self.model = ContrastiveEncoder(channels, seed).to(device, memory_format=torch.channels_last)
        self.device = device
        self.budget = budget
        self.samples = 0
        self.rng = torch.Generator(device=device).manual_seed(seed + 143)
        self.optimizer = torch.optim.AdamW(self.model.parameters(), lr=0.002,
                                           fused=device.type == "cuda")

    def train(self, images):
        if len(images) < 2 or self.samples >= self.budget:
            return
        self.samples += len(images)
        batch = len(images)
        views = torch.cat((view(images, self.rng), view(images, self.rng)))
        self.optimizer.zero_grad(set_to_none=True)
        with torch.enable_grad():
            with torch.autocast(self.device.type, dtype=torch.bfloat16, enabled=self.device.type == "cuda"):
                embeddings = self.model(views.contiguous(memory_format=torch.channels_last))
            similarity = (embeddings @ embeddings.T) * 8
            similarity = similarity - 100 * torch.eye(2 * batch, device=self.device)
            targets = (torch.arange(2 * batch, device=self.device) + batch) % (2 * batch)
            F.cross_entropy(similarity, targets).backward()
            self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)

    def state_dict(self):
        return {"model": self.model.state_dict(), "optimizer": self.optimizer.state_dict(),
                "samples": self.samples, "rng": self.rng.get_state()}

    def load_state_dict(self, state):
        self.model.load_state_dict(state["model"])
        self.optimizer.load_state_dict(state["optimizer"])
        self.samples = state["samples"]
        self.rng.set_state(state["rng"])

"""A tied-embedding causal decoder with record-local attention and logical-pack dropout."""

import math

import torch
from torch import nn
from torch.nn import functional as F


class Block(nn.Module):
    """Scaled causal attention and residual feedforward for one decoder layer."""

    def __init__(self, width: int, heads: int) -> None:
        super().__init__()
        self.heads = heads
        self.norm1 = nn.LayerNorm(width)
        self.qkv = nn.Linear(width, 3 * width)
        self.out = nn.Linear(width, width)
        self.norm2 = nn.LayerNorm(width)
        self.ff = nn.Sequential(
            nn.Linear(width, 2 * width), nn.GELU(), nn.Linear(2 * width, width)
        )

    def forward(
        self,
        x: torch.Tensor,
        mask: torch.Tensor,
        generator: torch.Generator,
        drop: float,
    ) -> torch.Tensor:
        """Apply attention and inverted dropout with a caller-owned logical RNG."""
        length, width = x.shape
        q, k, v = (
            self.qkv(self.norm1(x))
            .reshape(length, 3, self.heads, width // self.heads)
            .permute(1, 2, 0, 3)
            .unbind(0)
        )
        logits = q @ k.transpose(-2, -1) / math.sqrt(width // self.heads)
        weights = torch.softmax(logits.masked_fill(~mask, -torch.inf), dim=-1)
        attention = self.out((weights @ v).transpose(0, 1).reshape(length, width))
        keep = (
            torch.rand(attention.shape, generator=generator, dtype=x.dtype) >= drop
        ).to(x.dtype) / (1 - drop)
        x = x + attention * keep
        return x + self.ff(self.norm2(x))


class Decoder(nn.Module):
    """Predict next tokens in packed independent records and share input/output token weights."""

    def __init__(self, spec: dict) -> None:
        super().__init__()
        self.spec = spec
        width = spec["width"]
        self.embedding = nn.Embedding(spec["vocab"], width)
        self.position = nn.Embedding(spec["positions"], width)
        self.blocks = nn.ModuleList(
            [Block(width, spec["heads"]) for _ in range(spec["layers"])]
        )
        self.norm = nn.LayerNorm(width)
        self.double()

    def forward(self, pack: list[list[int]], ordinal: int, drop: float) -> torch.Tensor:
        """Return checkpoint logits for one logical pack, independent of physical rank."""
        rows = torch.tensor(pack, dtype=torch.long)
        owner, pos, ids, _ = rows.unbind(1)
        mask = (owner[:, None] == owner[None, :]) & torch.ones(
            len(pack), len(pack), dtype=torch.bool
        ).tril()
        g = torch.Generator().manual_seed(self.spec["seed"] * 1_000_003 + ordinal)
        x = self.embedding(ids) + self.position(pos % self.spec["positions"])
        for block in self.blocks:
            x = block(x, mask, g, drop)
        return F.linear(self.norm(x), self.embedding.weight)

"""Sequence models for the reference agents: an LSTM and a GPT-2-style transformer.

Both offer ``sequence`` (a batch of sequences from the start of a window,
for training) and ``step`` (one step for many copies with carried state, for
acting).
"""

from __future__ import annotations

import math

import torch
from torch import nn


class LSTMCore(nn.Module):
    """Input projection, one LSTM layer."""

    def __init__(self, input_dim: int, units: int) -> None:
        super().__init__()
        self.embed = nn.Sequential(nn.Linear(input_dim, units), nn.ReLU())
        self.lstm = nn.LSTM(units, units, batch_first=True)
        self.units = units

    def sequence(self, x: torch.Tensor, positions: torch.Tensor) -> torch.Tensor:  # noqa: ARG002
        """Outputs ``(B, T, H)`` for inputs ``(B, T, D)`` from a zero state."""
        out, _ = self.lstm(self.embed(x))
        return out

    def initial_state(self, n: int, dev: torch.device) -> tuple[torch.Tensor, torch.Tensor]:
        z = torch.zeros(1, n, self.units, device=dev)
        return z, z.clone()

    def reset(self, state: tuple[torch.Tensor, torch.Tensor], mask: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        """Zero the state of copies where ``mask`` is true."""
        keep = (~mask).float()[None, :, None]
        return state[0] * keep, state[1] * keep

    def step(self, x: torch.Tensor, state: tuple[torch.Tensor, torch.Tensor],
             positions: torch.Tensor) -> tuple[torch.Tensor, tuple[torch.Tensor, torch.Tensor]]:  # noqa: ARG002
        out, state = self.lstm(self.embed(x)[:, None], state)
        return out[:, 0], state


class _Block(nn.Module):
    """Pre-norm transformer block with causal self-attention."""

    def __init__(self, width: int, heads: int) -> None:
        super().__init__()
        self.heads, self.width = heads, width
        self.ln1, self.ln2 = nn.LayerNorm(width), nn.LayerNorm(width)
        self.qkv = nn.Linear(width, 3 * width)
        self.proj = nn.Linear(width, width)
        self.mlp = nn.Sequential(nn.Linear(width, 4 * width), nn.GELU(), nn.Linear(4 * width, width))

    def _split(self, t: torch.Tensor) -> torch.Tensor:
        b, n, _ = t.shape
        return t.view(b, n, self.heads, self.width // self.heads).transpose(1, 2)

    def forward(self, h: torch.Tensor) -> torch.Tensor:
        q, k, v = self.qkv(self.ln1(h)).chunk(3, dim=-1)
        att = nn.functional.scaled_dot_product_attention(self._split(q), self._split(k), self._split(v),
                                                         is_causal=True)
        h = h + self.proj(att.transpose(1, 2).reshape(h.shape))
        return h + self.mlp(self.ln2(h))

    def step(self, h: torch.Tensor, cache: dict[str, torch.Tensor], slot: torch.Tensor,
             valid: torch.Tensor) -> torch.Tensor:
        """One token per copy; ``cache`` holds keys and values ``(N, heads, W, dh)`` written at ``slot``."""
        q, k, v = self.qkv(self.ln1(h)).chunk(3, dim=-1)
        n = h.shape[0]
        dh = self.width // self.heads
        rows = torch.arange(n, device=h.device)
        cache["k"][rows, :, slot] = k.view(n, self.heads, dh)
        cache["v"][rows, :, slot] = v.view(n, self.heads, dh)
        logits = torch.einsum("nhd,nhwd->nhw", q.view(n, self.heads, dh), cache["k"]) / math.sqrt(dh)
        logits = logits.masked_fill(~valid[:, None, :], float("-inf"))
        att = torch.einsum("nhw,nhwd->nhd", logits.softmax(-1), cache["v"]).reshape(n, self.width)
        h = h + self.proj(att)
        return h + self.mlp(self.ln2(h))


class GPTCore(nn.Module):
    """GPT-2-style transformer over a window of the most recent ``window`` steps.

    Positions are absolute step indices of the episode, up to ``max_steps``.
    """

    def __init__(self, input_dim: int, width: int, layers: int, heads: int, window: int, max_steps: int) -> None:
        super().__init__()
        self.embed = nn.Linear(input_dim, width)
        self.position = nn.Embedding(max_steps + 1, width)
        self.blocks = nn.ModuleList(_Block(width, heads) for _ in range(layers))
        self.ln = nn.LayerNorm(width)
        self.window, self.width, self.heads, self.max_steps = window, width, heads, max_steps

    def sequence(self, x: torch.Tensor, positions: torch.Tensor) -> torch.Tensor:
        h = self.embed(x) + self.position(positions.clamp(max=self.max_steps))
        for block in self.blocks:
            h = block(h)
        return self.ln(h)

    def initial_state(self, n: int, dev: torch.device) -> dict:
        dh = self.width // self.heads
        caches = [{"k": torch.zeros(n, self.heads, self.window, dh, device=dev),
                   "v": torch.zeros(n, self.heads, self.window, dh, device=dev)} for _ in self.blocks]
        return {"caches": caches, "valid": torch.zeros(n, self.window, dtype=torch.bool, device=dev)}

    def reset(self, state: dict, mask: torch.Tensor) -> dict:
        state["valid"][mask] = False
        return state

    def step(self, x: torch.Tensor, state: dict, positions: torch.Tensor) -> tuple[torch.Tensor, dict]:
        slot = positions % self.window
        rows = torch.arange(x.shape[0], device=x.device)
        state["valid"][rows, slot] = True
        h = self.embed(x) + self.position(positions.clamp(max=self.max_steps))
        for block, cache in zip(self.blocks, state["caches"], strict=True):
            h = block.step(h, cache, slot, state["valid"])
        return self.ln(h), state

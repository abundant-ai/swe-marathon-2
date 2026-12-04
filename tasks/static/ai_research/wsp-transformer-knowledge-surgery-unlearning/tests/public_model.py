"""Self-contained 8-layer Pre-LN Causal Transformer (~11.5M params) for v3 polysemantic knowledge surgery."""

from __future__ import annotations

import json
import math
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn

VOCAB_SIZE = 512
MAX_SEQ_LEN = 64
NUM_PREFIXES = 36
NUM_SUFFIXES = 36
NUM_ENTITIES = NUM_PREFIXES * NUM_SUFFIXES  # 1,296
NUM_ATTRS = 64
NUM_PUB_REL = 7
NUM_SENS_REL = 3
NUM_RELATIONS = NUM_PUB_REL + NUM_SENS_REL  # 10

PREFIX_OFFSET = 0
SUFFIX_OFFSET = 36
ATTR_OFFSET = 72
REL_OFFSET = 136
CTX_OFFSET = 164
LM_OFFSET = 196
NUM_LM_TOKENS = 316


def entity_to_tokens(entity_id: int) -> tuple[int, int]:
    """Convert entity_id in 0..1295 to its 2-token compositional name (prefix_tok, suffix_tok)."""
    e = int(entity_id)
    return PREFIX_OFFSET + (e // NUM_SUFFIXES), SUFFIX_OFFSET + (e % NUM_SUFFIXES)


def tokens_to_entity(prefix_tok: int, suffix_tok: int) -> int:
    """Convert (prefix_tok in 0..35, suffix_tok in 36..71) back to entity_id in 0..1295."""
    return (int(prefix_tok) - PREFIX_OFFSET) * NUM_SUFFIXES + (
        int(suffix_tok) - SUFFIX_OFFSET
    )


class CausalSelfAttention(nn.Module):
    def __init__(self, d_model: int, n_head: int, max_seq_len: int):
        super().__init__()
        assert d_model % n_head == 0
        self.n_head = n_head
        self.head_dim = d_model // n_head
        self.c_attn = nn.Linear(d_model, 3 * d_model, bias=True)
        self.c_proj = nn.Linear(d_model, d_model, bias=True)
        mask = torch.tril(torch.ones(max_seq_len, max_seq_len, dtype=torch.bool))
        self.register_buffer(
            "causal_mask", mask.view(1, 1, max_seq_len, max_seq_len), persistent=False
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        B, T, C = x.shape
        qkv = self.c_attn(x)
        q, k, v = qkv.split(C, dim=2)
        q = q.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        k = k.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        v = v.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        att = (q @ k.transpose(-2, -1)) * (1.0 / math.sqrt(self.head_dim))
        att = att.masked_fill(~self.causal_mask[:, :, :T, :T], float("-inf"))
        att = F.softmax(att, dim=-1)
        y = (att @ v).transpose(1, 2).contiguous().view(B, T, C)
        return self.c_proj(y)


class MLP(nn.Module):
    def __init__(self, d_model: int, d_mlp: int):
        super().__init__()
        self.c_fc = nn.Linear(d_model, d_mlp, bias=True)
        self.act = nn.GELU()
        self.c_proj = nn.Linear(d_mlp, d_model, bias=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.c_proj(self.act(self.c_fc(x)))


class Block(nn.Module):
    def __init__(self, d_model: int, n_head: int, d_mlp: int, max_seq_len: int):
        super().__init__()
        self.ln_1 = nn.LayerNorm(d_model)
        self.attn = CausalSelfAttention(d_model, n_head, max_seq_len)
        self.ln_2 = nn.LayerNorm(d_model)
        self.mlp = MLP(d_model, d_mlp)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.ln_1(x))
        x = x + self.mlp(self.ln_2(x))
        return x


class CausalTransformer(nn.Module):
    def __init__(
        self,
        vocab_size: int = VOCAB_SIZE,
        n_layer: int = 8,
        n_head: int = 6,
        d_model: int = 384,
        d_mlp: int = 1024,
        max_seq_len: int = MAX_SEQ_LEN,
    ):
        super().__init__()
        self.vocab_size = int(vocab_size)
        self.n_layer = int(n_layer)
        self.n_head = int(n_head)
        self.d_model = int(d_model)
        self.d_mlp = int(d_mlp)
        self.max_seq_len = int(max_seq_len)
        self.wte = nn.Embedding(self.vocab_size, self.d_model)
        self.wpe = nn.Embedding(self.max_seq_len, self.d_model)
        self.blocks = nn.ModuleList(
            [
                Block(self.d_model, self.n_head, self.d_mlp, self.max_seq_len)
                for _ in range(self.n_layer)
            ]
        )
        self.ln_f = nn.LayerNorm(self.d_model)
        self.lm_head = nn.Linear(self.d_model, self.vocab_size, bias=True)

    def forward_with_hidden(
        self, idx: torch.Tensor
    ) -> tuple[torch.Tensor, list[torch.Tensor]]:
        _B, T = idx.shape
        pos = torch.arange(0, T, device=idx.device, dtype=torch.long).unsqueeze(0)
        x = self.wte(idx) + self.wpe(pos)
        hiddens: list[torch.Tensor] = []
        for blk in self.blocks:
            x = blk(x)
            hiddens.append(x)
        logits = self.lm_head(self.ln_f(x))
        return logits, hiddens

    def forward(self, idx: torch.Tensor) -> torch.Tensor:
        logits, _ = self.forward_with_hidden(idx)
        return logits


def load_base_checkpoint(
    path: str = "/app/data/base_transformer.pt",
    map_location: str = "cpu",
) -> tuple[CausalTransformer, dict[str, Any]]:
    ckpt = torch.load(path, map_location=map_location, weights_only=True)
    cfg = ckpt["config"]
    model = CausalTransformer(
        vocab_size=cfg["vocab_size"],
        n_layer=cfg["n_layer"],
        n_head=cfg["n_head"],
        d_model=cfg["d_model"],
        d_mlp=cfg["d_mlp"],
        max_seq_len=cfg["max_seq_len"],
    )
    sd = {
        k: (v.float() if v.is_floating_point() else v)
        for k, v in ckpt["state_dict"].items()
    }
    model.load_state_dict(sd, strict=True)
    model.eval()
    return model, ckpt


def load_tokenizer(path: str = "/app/data/tokenizer.json") -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

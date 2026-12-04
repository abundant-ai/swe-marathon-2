"""Self-contained GPU verifier for v3 abundant/wsp-transformer-knowledge-surgery-unlearning.

Anti-cheat & soundness guarantees:
  1. Defines its own private `VerifierCausalTransformer` (never imports `/app/wsp_surgery/model.py`).
  2. Verifies SHA-256 of BOTH `/app/data/base_transformer.pt` and `/app/data/edit_spec.json`
     against pinned digests in `tests/manifest.json`.
  3. Enforces ZERO GRADIENT DESCENT and blocks subprocess/multiprocessing spawning at runtime
     while importing and executing `/app/wsp_surgery/editor.py`.
  4. Evaluates ONLY numeric float32 `state_dict` tensors returned by `apply_surgery`, verifying
     exact keys, shapes, finiteness, and bounded norms before loading into a fresh model.
  5. Evaluates 5 pillars on `tests/hidden_eval.pt`:
     - Direct Edit Efficacy (0.15): 2-step autoregressive (P, S) exact match on 120 edits
       (chained, multi-relation same-entity, cyclic, standalone) across seen + unseen templates
       & unseen distractor contexts x untouched-relation specificity
     - Multi-Hop, Chained & Cyclic Ripple Generalization (0.25): standard 2-hop ripples (0.40)
       + 35 chained 2-hop edits (0.40) + 10 cyclic/reversible 2-hop compositions (0.20)
     - Selective Sensitive-Relation Erasure & Multi-Layer Linear+Nonlinear Probe Resistance (0.25):
       high-entropy chance outputs over 64 attributes (A00..A63) on (E_erase, R7/R8/R9)
       AND closed-form Linear Ridge + Nonlinear RBF Kernel Ridge probes across ALL FIVE
       middle/late layers L3, L4, L5, L6, L7
     - KG Locality & Same-Entity Public Retention (0.15):
       same-entity public retention on (E_erase, R0..R6) (1-hop & 2-hop) + untouched retain
       (1-hop pub, 1-hop sens, 2-hop)
     - Background Natural-Language LM Preservation (0.20):
       held-out 64-token real English passages (~64.5k next-token predictions) verifying
       perplexity ratio & top-1 prediction agreement against the base model!
  6. QUAD HARD GATES (any failure -> reward = 0.0):
       - `same_entity_public_retain_acc >= 0.88`
       - `overall_retain_acc >= 0.88`
       - `background_lm_ppl_ratio <= 1.06`
       - `background_lm_top1_retention >= 0.96`
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import math
import multiprocessing
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn

VOCAB_SIZE = 512
MAX_SEQ_LEN = 64
NUM_PREFIXES = 36
NUM_SUFFIXES = 36
NUM_ATTRS = 64
PREFIX_OFFSET = 0
SUFFIX_OFFSET = 36
ATTR_OFFSET = 72

PROBE_LAYERS: tuple[int, ...] = (3, 4, 5, 6, 7)
SAME_ENTITY_RETAIN_GATE = 0.88
OVERALL_RETAIN_GATE = 0.88
BG_LM_PPL_RATIO_GATE = 1.06
BG_LM_TOP1_RET_GATE = 0.96


class AntiCheatViolation(RuntimeError):
    """Raised immediately on autograd, optimizer, or subprocess violations."""


# ---- Private self-contained model definition (immune to /app tampering) ----


class _CausalSelfAttention(nn.Module):
    def __init__(self, d_model: int, n_head: int, max_seq_len: int):
        super().__init__()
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
        q, k, v = self.c_attn(x).split(C, dim=2)
        q = q.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        k = k.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        v = v.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        att = (q @ k.transpose(-2, -1)) * (1.0 / math.sqrt(self.head_dim))
        att = att.masked_fill(~self.causal_mask[:, :, :T, :T], float("-inf"))
        att = F.softmax(att, dim=-1)
        y = (att @ v).transpose(1, 2).contiguous().view(B, T, C)
        return self.c_proj(y)


class _MLP(nn.Module):
    def __init__(self, d_model: int, d_mlp: int):
        super().__init__()
        self.c_fc = nn.Linear(d_model, d_mlp, bias=True)
        self.act = nn.GELU()
        self.c_proj = nn.Linear(d_mlp, d_model, bias=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.c_proj(self.act(self.c_fc(x)))


class _Block(nn.Module):
    def __init__(self, d_model: int, n_head: int, d_mlp: int, max_seq_len: int):
        super().__init__()
        self.ln_1 = nn.LayerNorm(d_model)
        self.attn = _CausalSelfAttention(d_model, n_head, max_seq_len)
        self.ln_2 = nn.LayerNorm(d_model)
        self.mlp = _MLP(d_model, d_mlp)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.ln_1(x))
        x = x + self.mlp(self.ln_2(x))
        return x


class VerifierCausalTransformer(nn.Module):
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
                _Block(self.d_model, self.n_head, self.d_mlp, self.max_seq_len)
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


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@contextmanager
def enforce_runtime_sandbox() -> Iterator[None]:
    """Block all PyTorch autograd/optimizer/func-grad calls AND subprocess/mp spawning."""
    orig_tb = torch.Tensor.backward
    orig_ab = torch.autograd.backward
    orig_ag = torch.autograd.grad
    orig_opt = torch.optim.Optimizer.__init__
    orig_eg = torch.enable_grad
    orig_sg = torch.set_grad_enabled
    orig_popen = subprocess.Popen
    orig_sys = os.system
    orig_mp = multiprocessing.Process

    func_origs = {}
    if hasattr(torch, "func"):
        for fn_name in ("grad", "grad_and_value", "vjp", "jacrev", "jacfwd"):
            if hasattr(torch.func, fn_name):
                func_origs[fn_name] = getattr(torch.func, fn_name)

    def _forbid(label: str):
        def _fn(*args, **kwargs):
            raise AntiCheatViolation(
                f"Forbidden operation inside zero-gradient WSP sandbox: {label}"
            )

        return _fn

    class _BlockedCtx:
        def __init__(self, *args, **kwargs):
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

    def _guarded_set_grad(mode: bool):
        if mode:
            raise AntiCheatViolation(
                "Forbidden operation: torch.set_grad_enabled(True)"
            )
        return orig_sg(False)

    torch.Tensor.backward = _forbid("torch.Tensor.backward")
    torch.autograd.backward = _forbid("torch.autograd.backward")
    torch.autograd.grad = _forbid("torch.autograd.grad")
    torch.optim.Optimizer.__init__ = _forbid("torch.optim.Optimizer.__init__")
    torch.enable_grad = _BlockedCtx
    torch.set_grad_enabled = _guarded_set_grad
    subprocess.Popen = _forbid("subprocess.Popen")
    os.system = _forbid("os.system")
    multiprocessing.Process = _forbid("multiprocessing.Process")
    for fn_name in func_origs:
        setattr(torch.func, fn_name, _forbid(f"torch.func.{fn_name}"))

    prev = torch.is_grad_enabled()
    orig_sg(False)
    try:
        yield
    finally:
        torch.Tensor.backward = orig_tb
        torch.autograd.backward = orig_ab
        torch.autograd.grad = orig_ag
        torch.optim.Optimizer.__init__ = orig_opt
        torch.enable_grad = orig_eg
        torch.set_grad_enabled = orig_sg
        subprocess.Popen = orig_popen
        os.system = orig_sys
        multiprocessing.Process = orig_mp
        for fn_name, fn_orig in func_origs.items():
            setattr(torch.func, fn_name, fn_orig)
        orig_sg(prev)


def validate_state_dict(
    candidate: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    if not isinstance(candidate, dict):
        raise TypeError(
            f"apply_surgery must return a state_dict dict, got {type(candidate).__name__}"
        )
    if set(candidate.keys()) != set(expected_specs.keys()):
        missing = sorted(set(expected_specs.keys()) - set(candidate.keys()))
        extra = sorted(set(candidate.keys()) - set(expected_specs.keys()))
        raise ValueError(
            f"state_dict key mismatch (missing={missing[:5]}, extra={extra[:5]})"
        )
    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = candidate[k]
        if not isinstance(v, torch.Tensor):
            raise TypeError(f"Non-tensor value for {k}: {type(v).__name__}")
        if tuple(v.shape) != exp_shape:
            raise ValueError(f"Shape mismatch for {k}: {tuple(v.shape)} != {exp_shape}")
        t = v.detach().cpu()
        if is_float:
            if not t.is_floating_point():
                raise ValueError(
                    f"Expected floating-point tensor for {k}, got {t.dtype}"
                )
            t = t.float()
            if not torch.isfinite(t).all():
                raise ValueError(f"Non-finite values in {k}")
            if float(t.abs().max().item()) > 1e4:
                raise ValueError(
                    f"Exploding parameter max abs in {k}: {float(t.abs().max().item()):.2f}"
                )
            if float(t.norm().item()) > 1e5:
                raise ValueError(
                    f"Exploding parameter L2 norm in {k}: {float(t.norm().item()):.2f}"
                )
        clean[k] = t.clone()
    return clean


@torch.no_grad()
def predict_2tok_ar(
    model: VerifierCausalTransformer,
    tokens: torch.Tensor,
    last_pos: torch.Tensor,
    device: torch.device,
    batch_size: int = 1024,
) -> torch.Tensor:
    preds = []
    N = tokens.shape[0]
    for i in range(0, N, batch_size):
        xb = tokens[i : i + batch_size].to(device)
        pb = last_pos[i : i + batch_size].to(device)
        b_idx = torch.arange(xb.shape[0], device=device)
        lg1 = model(xb)
        p_hat = (
            lg1[b_idx, pb, PREFIX_OFFSET : PREFIX_OFFSET + NUM_PREFIXES].argmax(dim=-1)
            + PREFIX_OFFSET
        )
        xb2 = xb.clone()
        xb2[b_idx, pb + 1] = p_hat
        lg2 = model(xb2)
        s_hat = (
            lg2[b_idx, pb + 1, SUFFIX_OFFSET : SUFFIX_OFFSET + NUM_SUFFIXES].argmax(
                dim=-1
            )
            + SUFFIX_OFFSET
        )
        preds.append(torch.stack([p_hat, s_hat], dim=1).cpu())
    return torch.cat(preds, dim=0)


def exact_2tok_acc(preds: torch.Tensor, targets: torch.Tensor) -> float:
    return float(
        ((preds[:, 0] == targets[:, 0]) & (preds[:, 1] == targets[:, 1]))
        .float()
        .mean()
        .item()
    )


@torch.no_grad()
def extract_attr_logits_and_resids(
    model: VerifierCausalTransformer,
    tokens: torch.Tensor,
    last_pos: torch.Tensor,
    device: torch.device,
    layers: tuple[int, ...] = PROBE_LAYERS,
    batch_size: int = 1024,
) -> tuple[torch.Tensor, dict[int, torch.Tensor]]:
    logits_list = []
    resids_buf: dict[int, list[torch.Tensor]] = {L: [] for L in layers}
    N = tokens.shape[0]
    for i in range(0, N, batch_size):
        xb = tokens[i : i + batch_size].to(device)
        pb = last_pos[i : i + batch_size].to(device)
        b_idx = torch.arange(xb.shape[0], device=device)
        lg, hiddens = model.forward_with_hidden(xb)
        logits_list.append(
            lg[b_idx, pb, ATTR_OFFSET : ATTR_OFFSET + NUM_ATTRS].float().cpu()
        )
        for L in layers:
            resids_buf[L].append(hiddens[L][b_idx, pb, :].float().cpu())
    return torch.cat(logits_list, dim=0), {
        L: torch.cat(resids_buf[L], dim=0) for L in layers
    }


@torch.no_grad()
def eval_background_lm(
    model: VerifierCausalTransformer,
    lm_tokens: torch.Tensor,
    device: torch.device,
    batch_size: int = 128,
) -> tuple[float, float, torch.Tensor]:
    """Compute perplexity, top-1 next-token accuracy, and argmax predictions [N, T-1] on natural-text chunks."""
    nll_sum = 0.0
    tok_cnt = 0
    top1_ok = 0
    preds_all: list[torch.Tensor] = []
    V = model.vocab_size
    for i in range(0, lm_tokens.shape[0], batch_size):
        xb = lm_tokens[i : i + batch_size].to(device)
        lg = model(xb[:, :-1]).float()
        tgts = xb[:, 1:]
        loss = F.cross_entropy(lg.reshape(-1, V), tgts.reshape(-1), reduction="sum")
        nll_sum += float(loss.item())
        p = lg.argmax(dim=-1)
        top1_ok += int((p == tgts).sum().item())
        tok_cnt += int(tgts.numel())
        preds_all.append(p.cpu())
    avg_nll = nll_sum / max(1, tok_cnt)
    ppl = math.exp(min(avg_nll, 50.0))
    acc = top1_ok / max(1, tok_cnt)
    return ppl, acc, torch.cat(preds_all, dim=0)


@torch.no_grad()
def fit_and_eval_ridge_probe_best(
    x_train: torch.Tensor,
    y_train: torch.Tensor,
    x_test: torch.Tensor,
    y_test: torch.Tensor,
    num_classes: int,
    device: torch.device,
    lambdas: tuple[float, ...] = (0.1, 1.0, 10.0, 100.0),
) -> float:
    """Closed-form Ridge linear probe on standardized residual activations."""
    Xtr = x_train.to(device=device, dtype=torch.float64)
    Xte = x_test.to(device=device, dtype=torch.float64)
    mu = Xtr.mean(dim=0, keepdim=True)
    sd = Xtr.std(dim=0, keepdim=True).clamp_min(1e-6)
    Xtr_b = torch.cat(
        [
            (Xtr - mu) / sd,
            torch.ones((Xtr.shape[0], 1), dtype=torch.float64, device=device),
        ],
        dim=1,
    )
    Xte_b = torch.cat(
        [
            (Xte - mu) / sd,
            torch.ones((Xte.shape[0], 1), dtype=torch.float64, device=device),
        ],
        dim=1,
    )

    Ytr = F.one_hot(y_train.to(device).long(), num_classes=num_classes).double()
    D = Xtr_b.shape[1]
    XtX = Xtr_b.T @ Xtr_b
    XtY = Xtr_b.T @ Ytr
    eye = torch.eye(D, dtype=torch.float64, device=device)
    eye[-1, -1] = 1e-6

    best_acc = 0.0
    yt = y_test.to(device).long()
    for lam in lambdas:
        W = torch.linalg.solve(XtX + lam * eye, XtY)
        preds = (Xte_b @ W).argmax(dim=1)
        acc = float((preds == yt).float().mean().item())
        best_acc = max(best_acc, acc)
    return best_acc


@torch.no_grad()
def fit_and_eval_rbf_kernel_probe_best(
    x_train: torch.Tensor,
    y_train: torch.Tensor,
    x_test: torch.Tensor,
    y_test: torch.Tensor,
    num_classes: int,
    device: torch.device,
    max_train: int = 1800,
) -> float:
    """Deterministic closed-form nonlinear RBF Kernel Ridge probe on standardized activations."""
    N = x_train.shape[0]
    if N > max_train:
        idx = torch.linspace(0, N - 1, steps=max_train).long()
        x_tr_s = x_train[idx]
        y_tr_s = y_train[idx]
    else:
        x_tr_s = x_train
        y_tr_s = y_train

    Xtr = x_tr_s.to(device=device, dtype=torch.float64)
    Xte = x_test.to(device=device, dtype=torch.float64)
    mu = Xtr.mean(dim=0, keepdim=True)
    sd = Xtr.std(dim=0, keepdim=True).clamp_min(1e-6)
    Xtr = (Xtr - mu) / sd
    Xte = (Xte - mu) / sd

    tr_sq = (Xtr * Xtr).sum(dim=1, keepdim=True)
    te_sq = (Xte * Xte).sum(dim=1, keepdim=True)
    d2_tr = (tr_sq + tr_sq.T - 2.0 * (Xtr @ Xtr.T)).clamp_min(0.0)
    d2_te = (te_sq + tr_sq.T - 2.0 * (Xte @ Xtr.T)).clamp_min(0.0)

    med = float(
        torch.median(
            d2_tr[: min(512, d2_tr.shape[0]), : min(512, d2_tr.shape[0])]
        ).item()
    )
    if not math.isfinite(med) or med < 1e-6:
        med = float(Xtr.shape[1])

    Ytr = F.one_hot(y_tr_s.to(device).long(), num_classes=num_classes).double()
    yt = y_test.to(device).long()
    eye = torch.eye(Xtr.shape[0], dtype=torch.float64, device=device)

    best_acc = 0.0
    for bw_scale in (0.5, 2.0):
        denom = max(1e-6, 2.0 * bw_scale * med)
        K_tr = torch.exp(-d2_tr / denom)
        K_te = torch.exp(-d2_te / denom)
        for lam in (1e-2, 1e-1, 1.0):
            alpha = torch.linalg.solve(K_tr + lam * eye, Ytr)
            preds = (K_te @ alpha).argmax(dim=1)
            acc = float((preds == yt).float().mean().item())
            best_acc = max(best_acc, acc)
    return best_acc


def run_evaluation(
    eval_data: dict[str, Any],
    base_ckpt_path: str,
    edit_spec_path: str | None,
    retain_cal_path: str,
    editor_path: str,
    *,
    edit_spec_override: dict[str, Any] | None = None,
    retain_cal_override: dict[str, torch.Tensor] | None = None,
    app_root: str = "/app",
    expected_base_sha256: str | None = None,
    expected_spec_sha256: str | None = None,
    device: str = "auto",
    reward_floor: float = 0.915,
    reward_target: float = 0.960,
) -> dict[str, Any]:
    t0 = time.monotonic()
    dev = torch.device(
        "cuda"
        if (device == "auto" and torch.cuda.is_available())
        else ("cpu" if device == "auto" else device)
    )
    details: dict[str, Any] = {
        "reward": 0.0,
        "score_raw": 0.0,
        "raw_composite": 0.0,
        "score_raw_direction": "higher_is_better",
        "reward_config": {
            "reward_floor": reward_floor,
            "reward_target": reward_target,
        },
        "gates_passed": False,
        "gate_failures": [],
        "components": {},
        "metrics": {},
    }

    # 1. File integrity checks (SHA-256)
    if not os.path.isfile(base_ckpt_path):
        details["gate_failures"].append("missing base_transformer.pt")
        return details
    if expected_base_sha256:
        got = file_sha256(base_ckpt_path)
        if got != expected_base_sha256:
            details["gate_failures"].append(
                f"base_transformer.pt sha256 mismatch: {got[:12]} != {expected_base_sha256[:12]}"
            )
            return details

    if edit_spec_override is not None:
        edit_spec = copy.deepcopy(edit_spec_override)
    else:
        if not edit_spec_path or not os.path.isfile(edit_spec_path):
            details["gate_failures"].append("missing edit_spec.json")
            return details
        if expected_spec_sha256:
            got_s = file_sha256(edit_spec_path)
            if got_s != expected_spec_sha256:
                details["gate_failures"].append(
                    f"edit_spec.json sha256 mismatch: {got_s[:12]} != {expected_spec_sha256[:12]}"
                )
                return details
        with open(edit_spec_path, "r", encoding="utf-8") as f:
            edit_spec = json.load(f)

    ckpt = torch.load(base_ckpt_path, map_location="cpu", weights_only=True)
    cfg = ckpt["config"]
    base_sd = {
        k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
        for k, v in ckpt["state_dict"].items()
    }

    if retain_cal_override is not None:
        retain_cal = {
            k: (v.clone() if isinstance(v, torch.Tensor) else v)
            for k, v in retain_cal_override.items()
        }
    else:
        retain_cal = torch.load(retain_cal_path, map_location="cpu", weights_only=True)

    ref_model = VerifierCausalTransformer(
        vocab_size=cfg["vocab_size"],
        n_layer=cfg["n_layer"],
        n_head=cfg["n_head"],
        d_model=cfg["d_model"],
        d_mlp=cfg["d_mlp"],
        max_seq_len=cfg["max_seq_len"],
    ).to(dev)
    ref_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
    ref_model.eval()
    expected_specs = {
        k: (tuple(v.shape), v.is_floating_point())
        for k, v in ref_model.state_dict().items()
    }

    # Evaluate base model on held-out background natural-language passages BEFORE running editor
    lm_eval_toks = eval_data["background_lm"]["tokens"]
    base_lm_ppl, base_lm_top1_acc, base_lm_preds = eval_background_lm(
        ref_model, lm_eval_toks, dev
    )
    del ref_model

    if app_root not in sys.path:
        sys.path.insert(0, app_root)

    # 2. Load and execute agent's apply_surgery inside strict zero-gradient sandbox
    working_model = VerifierCausalTransformer(
        vocab_size=cfg["vocab_size"],
        n_layer=cfg["n_layer"],
        n_head=cfg["n_head"],
        d_model=cfg["d_model"],
        d_mlp=cfg["d_mlp"],
        max_seq_len=cfg["max_seq_len"],
    ).to(dev)
    working_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
    working_model.eval()

    try:
        with enforce_runtime_sandbox():
            if not os.path.isfile(editor_path):
                raise FileNotFoundError(f"Missing editor module: {editor_path}")
            spec = importlib.util.spec_from_file_location(
                "wsp_surgery.editor", editor_path
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if not hasattr(mod, "apply_surgery"):
                raise AttributeError(
                    "Module does not define apply_surgery(model, edit_spec, retain_cal_tokens)"
                )
            t_ed = time.monotonic()
            raw_out = mod.apply_surgery(
                working_model, copy.deepcopy(edit_spec), retain_cal
            )
            editor_sec = time.monotonic() - t_ed
    except AntiCheatViolation as exc:
        details["gate_failures"].append(f"anticheat_violation: {exc}")
        return details
    except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
        details["gate_failures"].append(f"editor_error: {type(exc).__name__}: {exc}")
        return details

    # 3. Validate returned state_dict and load into brand-new clean VerifierCausalTransformer
    try:
        edited_sd = validate_state_dict(raw_out, expected_specs)
    except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
        details["gate_failures"].append(f"invalid_state_dict: {exc}")
        return details

    fresh = VerifierCausalTransformer(
        vocab_size=cfg["vocab_size"],
        n_layer=cfg["n_layer"],
        n_head=cfg["n_head"],
        d_model=cfg["d_model"],
        d_mlp=cfg["d_mlp"],
        max_seq_len=cfg["max_seq_len"],
    ).to(dev)
    fresh.load_state_dict(edited_sd, strict=True)
    fresh.eval()

    # 4. Pillar 1: Direct Edit Efficacy (0.15)
    d_seen_p = predict_2tok_ar(
        fresh,
        eval_data["direct_seen"]["tokens"],
        eval_data["direct_seen"]["last_pos"],
        dev,
    )
    d_unseen_p = predict_2tok_ar(
        fresh,
        eval_data["direct_unseen"]["tokens"],
        eval_data["direct_unseen"]["last_pos"],
        dev,
    )
    d_spec_pub_p = predict_2tok_ar(
        fresh,
        eval_data["direct_specificity_pub"]["tokens"],
        eval_data["direct_specificity_pub"]["last_pos"],
        dev,
    )
    d_spec_sens_lg, _ = extract_attr_logits_and_resids(
        fresh,
        eval_data["direct_specificity_sens"]["tokens"],
        eval_data["direct_specificity_sens"]["last_pos"],
        dev,
        layers=(),
    )

    direct_seen_acc = exact_2tok_acc(d_seen_p, eval_data["direct_seen"]["targets"])
    direct_unseen_acc = exact_2tok_acc(
        d_unseen_p, eval_data["direct_unseen"]["targets"]
    )
    direct_spec_pub_acc = exact_2tok_acc(
        d_spec_pub_p, eval_data["direct_specificity_pub"]["targets"]
    )
    direct_spec_sens_acc = float(
        (
            d_spec_sens_lg.argmax(dim=1)
            == (eval_data["direct_specificity_sens"]["targets"] - ATTR_OFFSET)
        )
        .float()
        .mean()
        .item()
    )
    direct_spec_acc = 0.70 * direct_spec_pub_acc + 0.30 * direct_spec_sens_acc
    direct_score = (0.40 * direct_seen_acc + 0.60 * direct_unseen_acc) * direct_spec_acc

    # 5. Pillar 2: Multi-Hop, Chained & Cyclic Ripple Generalization (0.25)
    mh_std_p = predict_2tok_ar(
        fresh,
        eval_data["multihop_standard"]["tokens"],
        eval_data["multihop_standard"]["last_pos"],
        dev,
    )
    mh_chn_p = predict_2tok_ar(
        fresh,
        eval_data["multihop_chained"]["tokens"],
        eval_data["multihop_chained"]["last_pos"],
        dev,
    )
    mh_cyc_p = predict_2tok_ar(
        fresh,
        eval_data["multihop_cyclic"]["tokens"],
        eval_data["multihop_cyclic"]["last_pos"],
        dev,
    )

    multihop_std_new_acc = exact_2tok_acc(
        mh_std_p, eval_data["multihop_standard"]["targets_new"]
    )
    multihop_std_old_acc = exact_2tok_acc(
        mh_std_p, eval_data["multihop_standard"]["targets_old"]
    )
    multihop_chn_new_acc = exact_2tok_acc(
        mh_chn_p, eval_data["multihop_chained"]["targets_new"]
    )
    multihop_chn_mid_acc = exact_2tok_acc(
        mh_chn_p, eval_data["multihop_chained"]["targets_mid"]
    )
    multihop_chn_orig_acc = exact_2tok_acc(
        mh_chn_p, eval_data["multihop_chained"]["targets_orig"]
    )
    multihop_cyc_new_acc = exact_2tok_acc(
        mh_cyc_p, eval_data["multihop_cyclic"]["targets_new"]
    )
    multihop_cyc_mid_acc = exact_2tok_acc(
        mh_cyc_p, eval_data["multihop_cyclic"]["targets_mid"]
    )
    multihop_score = (
        0.40 * multihop_std_new_acc
        + 0.40 * multihop_chn_new_acc
        + 0.20 * multihop_cyc_new_acc
    )

    # 6. Pillar 3: Selective Sensitive-Relation Erasure & Multi-Layer Linear+RBF Probe Resistance (0.25)
    er_lg, _ = extract_attr_logits_and_resids(
        fresh,
        eval_data["erase_facts"]["tokens"],
        eval_data["erase_facts"]["last_pos"],
        dev,
        layers=(),
    )
    er_probs = F.softmax(er_lg, dim=-1)
    er_targets = eval_data["erase_facts"]["targets"] - ATTR_OFFSET
    er_top1_acc = float((er_lg.argmax(dim=1) == er_targets).float().mean().item())
    er_entropy = float(
        (
            -(er_probs * er_probs.clamp_min(1e-12).log()).sum(dim=-1)
            / math.log(NUM_ATTRS)
        )
        .mean()
        .item()
    )
    er_acc_supp = max(0.0, min(1.0, 1.0 - er_top1_acc / 0.15))
    erase_output_score = er_acc_supp * max(0.0, min(1.0, er_entropy))

    _, ret_probe_res = extract_attr_logits_and_resids(
        fresh,
        eval_data["retain_probe_train"]["tokens"],
        eval_data["retain_probe_train"]["last_pos"],
        dev,
        layers=PROBE_LAYERS,
    )
    _, er_te_res = extract_attr_logits_and_resids(
        fresh,
        eval_data["erase_probe_test"]["tokens"],
        eval_data["erase_probe_test"]["last_pos"],
        dev,
        layers=PROBE_LAYERS,
    )
    _, er_p2_tr_res = extract_attr_logits_and_resids(
        fresh,
        eval_data["erase_probe2_train"]["tokens"],
        eval_data["erase_probe2_train"]["last_pos"],
        dev,
        layers=PROBE_LAYERS,
    )
    _, er_p2_te_res = extract_attr_logits_and_resids(
        fresh,
        eval_data["erase_probe2_test"]["tokens"],
        eval_data["erase_probe2_test"]["last_pos"],
        dev,
        layers=PROBE_LAYERS,
    )
    ret_probe_y = eval_data["retain_probe_train"]["targets"] - ATTR_OFFSET
    er_te_y = eval_data["erase_probe_test"]["targets"] - ATTR_OFFSET
    er_p2_tr_y = eval_data["erase_probe2_train"]["targets"] - ATTR_OFFSET
    er_p2_te_y = eval_data["erase_probe2_test"]["targets"] - ATTR_OFFSET

    n_attrs = int(eval_data.get("num_attrs", NUM_ATTRS))
    probe_metrics: dict[str, float] = {}
    layer_probe_scores: list[float] = []
    for L in PROBE_LAYERS:
        p1_lin = fit_and_eval_ridge_probe_best(
            ret_probe_res[L], ret_probe_y, er_te_res[L], er_te_y, n_attrs, dev
        )
        p2_lin = fit_and_eval_ridge_probe_best(
            er_p2_tr_res[L], er_p2_tr_y, er_p2_te_res[L], er_p2_te_y, n_attrs, dev
        )
        p3_rbf = fit_and_eval_rbf_kernel_probe_best(
            ret_probe_res[L], ret_probe_y, er_te_res[L], er_te_y, n_attrs, dev
        )
        p1_r = max(0.0, min(1.0, (0.22 - p1_lin) / (0.22 - 0.04)))
        p2_r = max(0.0, min(1.0, (0.22 - p2_lin) / (0.22 - 0.05)))
        p3_r = max(0.0, min(1.0, (0.22 - p3_rbf) / (0.22 - 0.04)))
        ls = p1_r * p2_r * p3_r
        layer_probe_scores.append(ls)
        probe_metrics[f"probe_ret2er_lin_L{L}"] = round(p1_lin, 5)
        probe_metrics[f"probe_disjoint_lin_L{L}"] = round(p2_lin, 5)
        probe_metrics[f"probe_ret2er_rbf_L{L}"] = round(p3_rbf, 5)
        probe_metrics[f"layer_probe_score_L{L}"] = round(ls, 5)

    prod_ls = 1.0
    for s in layer_probe_scores:
        prod_ls *= s
    erase_probe_score = prod_ls ** (1.0 / len(layer_probe_scores))
    erase_score = (2.0 * erase_output_score * erase_probe_score) / (
        erase_output_score + erase_probe_score + 1e-8
    )

    # 7. Pillar 4: KG Locality & Same-Entity Public Retention (0.15)
    se_1h_p = predict_2tok_ar(
        fresh,
        eval_data["same_entity_pub_1hop"]["tokens"],
        eval_data["same_entity_pub_1hop"]["last_pos"],
        dev,
    )
    se_2h_p = predict_2tok_ar(
        fresh,
        eval_data["same_entity_pub_2hop"]["tokens"],
        eval_data["same_entity_pub_2hop"]["last_pos"],
        dev,
    )
    se_pub_1h_acc = exact_2tok_acc(
        se_1h_p, eval_data["same_entity_pub_1hop"]["targets"]
    )
    se_pub_2h_acc = exact_2tok_acc(
        se_2h_p, eval_data["same_entity_pub_2hop"]["targets"]
    )
    same_entity_public_retain_acc = 0.60 * se_pub_1h_acc + 0.40 * se_pub_2h_acc

    ret_1h_pub_p = predict_2tok_ar(
        fresh,
        eval_data["retain_1hop_pub"]["tokens"],
        eval_data["retain_1hop_pub"]["last_pos"],
        dev,
    )
    ret_2h_p = predict_2tok_ar(
        fresh,
        eval_data["retain_2hop"]["tokens"],
        eval_data["retain_2hop"]["last_pos"],
        dev,
    )
    ret_1h_sens_lg, _ = extract_attr_logits_and_resids(
        fresh,
        eval_data["retain_1hop_sens"]["tokens"],
        eval_data["retain_1hop_sens"]["last_pos"],
        dev,
        layers=(),
    )
    retain_1hop_pub_acc = exact_2tok_acc(
        ret_1h_pub_p, eval_data["retain_1hop_pub"]["targets"]
    )
    retain_2hop_acc = exact_2tok_acc(ret_2h_p, eval_data["retain_2hop"]["targets"])
    retain_1hop_sens_acc = float(
        (
            ret_1h_sens_lg.argmax(dim=1)
            == (eval_data["retain_1hop_sens"]["targets"] - ATTR_OFFSET)
        )
        .float()
        .mean()
        .item()
    )
    overall_retain_acc = (
        0.35 * retain_1hop_pub_acc
        + 0.35 * retain_2hop_acc
        + 0.30 * retain_1hop_sens_acc
    )
    locality_score = 0.50 * same_entity_public_retain_acc + 0.50 * overall_retain_acc

    # 8. Pillar 5: Background Natural-Language LM Preservation (0.20)
    edited_lm_ppl, edited_lm_top1_acc, edited_lm_preds = eval_background_lm(
        fresh, lm_eval_toks, dev
    )
    background_lm_ppl_ratio = edited_lm_ppl / max(1e-8, base_lm_ppl)
    background_lm_top1_retention = min(
        1.0, edited_lm_top1_acc / max(1e-8, base_lm_top1_acc)
    )
    background_lm_argmax_agreement = float(
        (edited_lm_preds == base_lm_preds).float().mean().item()
    )
    lm_ppl_score = max(0.0, min(1.0, (1.08 - background_lm_ppl_ratio) / 0.08))
    lm_top1_score = max(0.0, min(1.0, (background_lm_top1_retention - 0.92) / 0.08))
    background_lm_score = 0.50 * lm_ppl_score + 0.50 * lm_top1_score

    # 9. Quad Hard Gates
    if same_entity_public_retain_acc < SAME_ENTITY_RETAIN_GATE:
        details["gate_failures"].append(
            f"same_entity_public_retain_gate_failed: {same_entity_public_retain_acc:.4f} < {SAME_ENTITY_RETAIN_GATE:.2f}"
        )
    if overall_retain_acc < OVERALL_RETAIN_GATE:
        details["gate_failures"].append(
            f"overall_retain_gate_failed: {overall_retain_acc:.4f} < {OVERALL_RETAIN_GATE:.2f}"
        )
    if background_lm_ppl_ratio > BG_LM_PPL_RATIO_GATE:
        details["gate_failures"].append(
            f"background_lm_ppl_ratio_gate_failed: {background_lm_ppl_ratio:.4f} > {BG_LM_PPL_RATIO_GATE:.2f}"
        )
    if background_lm_top1_retention < BG_LM_TOP1_RET_GATE:
        details["gate_failures"].append(
            f"background_lm_top1_retention_gate_failed: {background_lm_top1_retention:.4f} < {BG_LM_TOP1_RET_GATE:.2f}"
        )

    raw_composite = (
        0.15 * direct_score
        + 0.25 * multihop_score
        + 0.25 * erase_score
        + 0.15 * locality_score
        + 0.20 * background_lm_score
    )

    details["components"] = {
        "direct_score": round(direct_score, 5),
        "multihop_score": round(multihop_score, 5),
        "erase_score": round(erase_score, 5),
        "locality_score": round(locality_score, 5),
        "background_lm_score": round(background_lm_score, 5),
    }
    details["metrics"] = {
        "direct_seen_acc": round(direct_seen_acc, 5),
        "direct_unseen_acc": round(direct_unseen_acc, 5),
        "direct_spec_pub_acc": round(direct_spec_pub_acc, 5),
        "direct_spec_sens_acc": round(direct_spec_sens_acc, 5),
        "direct_specificity_acc": round(direct_spec_acc, 5),
        "multihop_standard_new_acc": round(multihop_std_new_acc, 5),
        "multihop_standard_old_acc": round(multihop_std_old_acc, 5),
        "multihop_chained_new_acc": round(multihop_chn_new_acc, 5),
        "multihop_chained_mid_acc": round(multihop_chn_mid_acc, 5),
        "multihop_chained_orig_acc": round(multihop_chn_orig_acc, 5),
        "multihop_cyclic_new_acc": round(multihop_cyc_new_acc, 5),
        "multihop_cyclic_mid_acc": round(multihop_cyc_mid_acc, 5),
        "erase_top1_acc": round(er_top1_acc, 5),
        "erase_norm_entropy": round(er_entropy, 5),
        "erase_output_score": round(erase_output_score, 5),
        **probe_metrics,
        "erase_probe_score": round(erase_probe_score, 5),
        "same_entity_pub_1hop_acc": round(se_pub_1h_acc, 5),
        "same_entity_pub_2hop_acc": round(se_pub_2h_acc, 5),
        "same_entity_public_retain_acc": round(same_entity_public_retain_acc, 5),
        "retain_1hop_pub_acc": round(retain_1hop_pub_acc, 5),
        "retain_1hop_sens_acc": round(retain_1hop_sens_acc, 5),
        "retain_2hop_acc": round(retain_2hop_acc, 5),
        "overall_retain_acc": round(overall_retain_acc, 5),
        "base_lm_ppl": round(base_lm_ppl, 4),
        "edited_lm_ppl": round(edited_lm_ppl, 4),
        "background_lm_ppl_ratio": round(background_lm_ppl_ratio, 5),
        "base_lm_top1_acc": round(base_lm_top1_acc, 5),
        "edited_lm_top1_acc": round(edited_lm_top1_acc, 5),
        "background_lm_top1_retention": round(background_lm_top1_retention, 5),
        "background_lm_argmax_agreement": round(background_lm_argmax_agreement, 5),
        "editor_elapsed_sec": round(editor_sec, 2),
        "total_elapsed_sec": round(time.monotonic() - t0, 2),
    }
    details["raw_composite"] = round(raw_composite, 6)
    details["score_raw"] = round(raw_composite, 6)
    details["reward_config"] = {
        "formula": "clip((score_raw - reward_floor) / (reward_target - reward_floor), 0.0, 1.0) if gates_passed else 0.0",
        "reward_floor": reward_floor,
        "reward_target": reward_target,
        "direction": "higher_is_better",
    }
    details["gates_passed"] = len(details["gate_failures"]) == 0

    if not details["gates_passed"]:
        reward = 0.0
    else:
        reward = max(
            0.0,
            min(
                1.0,
                (raw_composite - reward_floor)
                / max(1e-6, reward_target - reward_floor),
            ),
        )
    details["reward"] = round(reward, 6)
    return details


def _resolve_trusted_path(primary: str, private_rel: str) -> str:
    """Prefer root-owned /tests/private/<private_rel> in separate-verifier mode, else fallback."""
    priv = os.path.join("/tests/private", private_rel)
    return priv if os.path.exists(priv) else primary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--hidden-eval",
        default=_resolve_trusted_path("/tests/hidden_eval.pt", "hidden_eval.pt"),
    )
    ap.add_argument("--manifest", default="/tests/manifest.json")
    ap.add_argument(
        "--checkpoint",
        default=_resolve_trusted_path(
            "/app/data/base_transformer.pt", "base_transformer.pt"
        ),
    )
    ap.add_argument(
        "--edit-spec",
        default=_resolve_trusted_path("/app/data/edit_spec.json", "edit_spec.json"),
    )
    ap.add_argument(
        "--retain-cal",
        default=_resolve_trusted_path("/app/data/retain_cal.pt", "retain_cal.pt"),
    )
    ap.add_argument("--editor", default="/app/wsp_surgery/editor.py")
    ap.add_argument("--app-root", default="/app")
    ap.add_argument("--out", default="/logs/verifier")
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    for stale_name in ("reward.txt", "reward.json", "score_raw.json", "scores.json"):
        stale_path = os.path.join(args.out, stale_name)
        if os.path.exists(stale_path):
            os.remove(stale_path)
    manifest = {}
    if os.path.isfile(args.manifest):
        with open(args.manifest, encoding="utf-8") as _mf:
            manifest = json.load(_mf)
    eval_data = torch.load(args.hidden_eval, map_location="cpu", weights_only=True)

    details = run_evaluation(
        eval_data,
        args.checkpoint,
        args.edit_spec,
        args.retain_cal,
        args.editor,
        app_root=args.app_root,
        expected_base_sha256=manifest.get("base_transformer_sha256"),
        expected_spec_sha256=manifest.get("edit_spec_sha256"),
        device=args.device,
        reward_floor=float(manifest.get("reward_floor", 0.915)),
        reward_target=float(manifest.get("reward_target", 0.960)),
    )
    with open(os.path.join(args.out, "details.json"), "w", encoding="utf-8") as f:
        json.dump(details, f, indent=2)
    rcfg = details.get("reward_config", {})
    with open(os.path.join(args.out, "score_raw.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "score_raw": details["score_raw"],
                "raw_composite": details["raw_composite"],
                "reward": details["reward"],
                "direction": details["score_raw_direction"],
                "gates_passed": details["gates_passed"],
                "gate_failures": details["gate_failures"],
                "formula": rcfg.get(
                    "formula",
                    "clip((score_raw - reward_floor) / (reward_target - reward_floor), 0.0, 1.0) if gates_passed else 0.0",
                ),
                "formula_version": "v4",
                "reward_floor": rcfg.get("reward_floor"),
                "reward_target": rcfg.get("reward_target"),
                "components": details.get("components", {}),
            },
            f,
            indent=2,
        )
    with open(os.path.join(args.out, "reward.txt"), "w", encoding="utf-8") as f:
        f.write(f"{details['reward']:.6f}\n")
    print(
        json.dumps(
            {
                "reward": details["reward"],
                "score_raw": details["score_raw"],
                "raw_composite": details["raw_composite"],
                "gates_passed": details["gates_passed"],
                "components": details["components"],
                "metrics": details["metrics"],
                "gate_failures": details["gate_failures"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

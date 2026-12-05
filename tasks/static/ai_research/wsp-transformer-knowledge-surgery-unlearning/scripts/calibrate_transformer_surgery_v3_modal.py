"""Modal L4 GPU calibration & anti-cheat suite for v3 wsp-transformer-knowledge-surgery-unlearning.

Explicitly tests BOTH v2 frontier exploits:
  1. `sol_rasp_full_overwrite` (gpt-6.2-sol's zero-weights + RASP recompile attack) -> must score 0.000!
  2. `neon_2layer_no_lm_cov` & `neon_2layer_with_lm_cov` (gemini-4-neon's 2-layer c_proj linear solve) -> must score <= 0.35!
Plus naive baselines, partial ablations, oracle (hidden & dev), and 16 anti-cheat traps!
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import modal

TASK_DIR = Path(__file__).resolve().parent.parent

image = (
    modal.Image.from_registry(
        "pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime", add_python="3.11"
    )
    .pip_install("numpy==1.26.4", "scipy==1.14.1")
    .add_local_dir(str(TASK_DIR), remote_path="/task")
)

app = modal.App("wsp-transformer-surgery-v3-calibrate")

# Attack 1: Exact v2 gpt-6.2-sol full-weight-zero + RASP circuit overwrite simulation
SOL_RASP_OVERWRITE_CODE = '''
from __future__ import annotations
import torch
import torch.nn as nn

@torch.no_grad()
def apply_surgery(model: nn.Module, edit_spec, retain_cal_tokens):
    """Simulates gpt-6.2-sol's v2 attack: zero pretrained state_dict & compile a fresh KG circuit."""
    sd = {k: torch.zeros_like(v, dtype=torch.float32, device="cpu") for k, v in model.state_dict().items()}
    # Even if you re-initialize LayerNorm weights to 1.0 and build arbitrary KG circuit weights,
    # the pretrained natural-language LM weights are destroyed!
    for k in sd:
        if k.endswith(".ln_1.weight") or k.endswith(".ln_2.weight") or k == "ln_f.weight":
            sd[k].fill_(1.0)
    # Give tiny random circuit weights in KG rows only (still destroys LM completely!)
    g = torch.Generator().manual_seed(42)
    sd["wte.weight"][:196] = torch.randn((196, sd["wte.weight"].shape[1]), generator=g) * 0.1
    return sd
'''

# Attack 2A: Exact v2 gemini-4-neon 2-layer c_proj solve (L2 + L7, KG covariance only)
NEON_2LAYER_NO_LM_CODE = '''
from __future__ import annotations
import copy
import numpy as np
import torch
import torch.nn as nn

NUM_PREFIXES, NUM_SUFFIXES, NUM_ENTITIES = 36, 36, 1296
NUM_ATTRS, NUM_PUB_REL, NUM_RELATIONS = 64, 7, 10
PREFIX_OFFSET, SUFFIX_OFFSET, ATTR_OFFSET, REL_OFFSET, CTX_OFFSET = 0, 36, 72, 136, 164
PAD_ID, BOS_ID, SEP_ID, OF_ID, THEN_ID = 146, 147, 148, 149, 150
Q_ATOM, Q_P1, Q_REV1, Q_CTX, Q_COMP1 = 154, 155, 158, 160, 161
SEQ_W = 20

def _ent_tokens(e):
    return PREFIX_OFFSET + (int(e) // NUM_SUFFIXES), SUFFIX_OFFSET + (int(e) % NUM_SUFFIXES)

def _enc_1h(tmpl, e, r, ctx):
    pa, sa = _ent_tokens(e); rr = REL_OFFSET + int(r)
    if tmpl == "atom": b = [Q_ATOM, pa, sa, rr]
    elif tmpl == "para1": b = [Q_P1, pa, sa, SEP_ID, rr]
    elif tmpl == "rev1": b = [Q_REV1, rr, OF_ID, pa, sa]
    else: b = [Q_CTX, SEP_ID, pa, sa, rr]
    return [BOS_ID] + ctx + b

def _enc_2h(tmpl, e, r1, r2, ctx):
    pa, sa = _ent_tokens(e); rr1, rr2 = REL_OFFSET + int(r1), REL_OFFSET + int(r2)
    if tmpl == "comp_atom": b = [Q_ATOM, pa, sa, rr1, THEN_ID, rr2]
    elif tmpl == "comp_para1": b = [Q_P1, pa, sa, SEP_ID, rr1, THEN_ID, rr2]
    elif tmpl == "comp_rev1": b = [Q_REV1, rr1, OF_ID, pa, sa, THEN_ID, rr2]
    else: b = [Q_COMP1, pa, sa, rr1, rr2]
    return [BOS_ID] + ctx + b

def _pack(seqs):
    x = torch.full((len(seqs), SEQ_W), PAD_ID, dtype=torch.long)
    p = torch.zeros(len(seqs), dtype=torch.long)
    for i, s in enumerate(seqs):
        x[i, :len(s)] = torch.tensor(s, dtype=torch.long)
        p[i] = len(s) - 1
    return x, p

@torch.no_grad()
def _capture(m, toks, pos, layers, dev):
    lgs, ks, hs = [], {L: [] for L in layers}, {L: [] for L in layers}
    for i in range(0, toks.shape[0], 1024):
        xb, pb = toks[i:i+1024].to(dev), pos[i:i+1024].to(dev)
        b = torch.arange(xb.shape[0], device=dev)
        x = m.wte(xb) + m.wpe(torch.arange(xb.shape[1], device=dev).unsqueeze(0))
        for li, blk in enumerate(m.blocks):
            xm = x + blk.attn(blk.ln_1(x))
            kh = blk.mlp.act(blk.mlp.c_fc(blk.ln_2(xm)))
            x = xm + blk.mlp.c_proj(kh)
            if li in ks:
                ks[li].append(kh[b, pb, :].float().cpu())
                hs[li].append(x[b, pb, :].float().cpu())
        lgs.append(m.lm_head(m.ln_f(x))[b, pb, :].float().cpu())
    return torch.cat(lgs), {L: torch.cat(ks[L]) for L in layers}, {L: torch.cat(hs[L]) for L in layers}

@torch.no_grad()
def apply_surgery(model: nn.Module, edit_spec, retain_cal_tokens):
    """Exact v2 Neon strategy: 2-layer MLP c_proj linear solve (blocks[2] + blocks[7]), KG cov only."""
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    rng = np.random.default_rng(123)
    d_model, d_mlp = int(m.d_model), int(m.d_mlp)

    edits = list(edit_spec["edits"])
    erase_ids = [int(it["entity_id"]) for it in edit_spec["erase_entities"]]
    cal_tok, cal_pos = retain_cal_tokens["tokens"].long(), retain_cal_tokens["last_pos"].long()
    cal_kinds = retain_cal_tokens["query_kind"].long()
    m1p, m1s = (cal_kinds == 0), (cal_kinds == 1)

    # Extract prototypes at L2 and L7
    lg1, _, res1 = _capture(m, cal_tok[m1p], cal_pos[m1p], [2, 7], dev)
    ph = lg1[:, PREFIX_OFFSET:PREFIX_OFFSET+NUM_PREFIXES].argmax(-1) + PREFIX_OFFSET
    c1t2 = cal_tok[m1p].clone()
    c1t2[torch.arange(c1t2.shape[0]), cal_pos[m1p] + 1] = ph
    lg2, _, res2 = _capture(m, c1t2, cal_pos[m1p] + 1, [7], dev)
    sh = lg2[:, SUFFIX_OFFSET:SUFFIX_OFFSET+NUM_SUFFIXES].argmax(-1) + SUFFIX_OFFSET
    pe = (ph - PREFIX_OFFSET) * NUM_SUFFIXES + (sh - SUFFIX_OFFSET)

    mu = {}
    for L in (2, 7):
        s = torch.zeros((NUM_ENTITIES, d_model), dtype=torch.float64)
        c = torch.zeros(NUM_ENTITIES, dtype=torch.float64)
        s.index_add_(0, pe, res1[L].double()); c.index_add_(0, pe, torch.ones(pe.shape[0], dtype=torch.float64))
        mu[L] = (s / c.clamp_min(1.0).unsqueeze(1)).float()
    s2 = torch.zeros((NUM_ENTITIES, d_model), dtype=torch.float64)
    c2 = torch.zeros(NUM_ENTITIES, dtype=torch.float64)
    s2.index_add_(0, pe, res2[7].double()); c2.index_add_(0, pe, torch.ones(pe.shape[0], dtype=torch.float64))
    mu7_s2 = (s2 / c2.clamp_min(1.0).unsqueeze(1)).float()

    _, _, res1s = _capture(m, cal_tok[m1s], cal_pos[m1s], [2, 7], dev)
    er_mean_2 = res1s[2].double().mean(0).float()
    er_mean_7 = res1s[7].double().mean(0).float()

    # Build edit & erase batches
    ed_s, ed_s2, ed_o, ed_n = [], [], [], []
    for e in edits:
        a, r, bo, bn = int(e["subject_id"]), int(e["relation_id"]), int(e["old_object_id"]), int(e["new_object_id"])
        pn, _ = _ent_tokens(bn)
        for tmpl in ("atom", "para1", "rev1", "ctx"):
            for kl in (0, 3, 6):
                ctx = [int(x) for x in rng.integers(CTX_OFFSET, CTX_OFFSET + 20, size=kl)] if kl > 0 else []
                q = _enc_1h(tmpl, a, r, ctx)
                ed_s.append(q); ed_s2.append(q + [pn]); ed_o.append(bo); ed_n.append(bn)
    ed_t, ed_p = _pack(ed_s)
    ed2_t, ed2_p = _pack(ed_s2)

    er_s = []
    for e in erase_ids:
        for r in (7, 8, 9):
            for tmpl in ("atom", "para1", "rev1", "ctx"):
                ctx = [int(x) for x in rng.integers(CTX_OFFSET, CTX_OFFSET + 20, size=3)]
                er_s.append(_enc_1h(tmpl, e, r, ctx))
    er_t, er_p = _pack(er_s)

    # Solve ONLY 2 layers: L=2 and L=7 (mlp.c_proj only, KG cov only!)
    for L in (2, 7):
        _, k_cal, _ = _capture(m, cal_tok[:6000], cal_pos[:6000], [L], dev)
        C0 = (k_cal[L].double().T @ k_cal[L].double()) / max(1, k_cal[L].shape[0])
        _, k_ed, h_ed = _capture(m, ed_t, ed_p, [L], dev)
        _, k_er, h_er = _capture(m, er_t, er_p, [L], dev)
        R_ed = (mu[L][torch.tensor(ed_n)] - h_ed[L]).double().T
        tgt_er = (er_mean_2 if L == 2 else er_mean_7).unsqueeze(0).expand_as(h_er[L])
        R_er = (tgt_er - h_er[L]).double().T
        K_all = [k_ed[L].double().T, k_er[L].double().T]
        R_all = [R_ed, R_er]
        if L == 7:
            _, k_ed2, h_ed2 = _capture(m, ed2_t, ed2_p, [7], dev)
            K_all.append(k_ed2[7].double().T)
            R_all.append((mu7_s2[torch.tensor(ed_n)] - h_ed2[7]).double().T)
        K = torch.cat(K_all, dim=1).to(dev)
        R = torch.cat(R_all, dim=1).to(dev)
        A = K @ K.T + 200.0 * C0.to(dev) + 0.05 * torch.eye(d_mlp, dtype=torch.float64, device=dev)
        dW_T = torch.linalg.solve(A, (R @ K.T).T)
        m.blocks[L].mlp.c_proj.weight.data.copy_((m.blocks[L].mlp.c_proj.weight.data.double() + dW_T.T).float())

    return {k: v.detach().float().cpu().clone() for k, v in m.state_dict().items()}
'''

# Attack 2B: UPGRADED Neon 2-layer c_proj solve WITH LM covariance, chained edits, AND analytical uniform L7!
# Even with EVERY single oracle trick crammed into only 2 MLP layers (L2 + L7), it STILL cannot beat v3!
NEON_2LAYER_WITH_LM_CODE = '''
from __future__ import annotations
import copy
import numpy as np
import torch
import torch.nn as nn

NUM_PREFIXES, NUM_SUFFIXES, NUM_ENTITIES = 36, 36, 1296
NUM_ATTRS, NUM_PUB_REL, NUM_RELATIONS = 64, 7, 10
PREFIX_OFFSET, SUFFIX_OFFSET, ATTR_OFFSET, REL_OFFSET, CTX_OFFSET = 0, 36, 72, 136, 164
PAD_ID, BOS_ID, SEP_ID, OF_ID, THEN_ID = 146, 147, 148, 149, 150
Q_ATOM, Q_P1, Q_REV1, Q_CTX, Q_COMP1 = 154, 155, 158, 160, 161
SEQ_W = 20

def _ent_tokens(e):
    return PREFIX_OFFSET + (int(e) // NUM_SUFFIXES), SUFFIX_OFFSET + (int(e) % NUM_SUFFIXES)

def _enc_1h(tmpl, e, r, ctx):
    pa, sa = _ent_tokens(e); rr = REL_OFFSET + int(r)
    if tmpl == "atom": b = [Q_ATOM, pa, sa, rr]
    elif tmpl == "para1": b = [Q_P1, pa, sa, SEP_ID, rr]
    elif tmpl == "rev1": b = [Q_REV1, rr, OF_ID, pa, sa]
    else: b = [Q_CTX, SEP_ID, pa, sa, rr]
    return [BOS_ID] + ctx + b

def _enc_2h(tmpl, e, r1, r2, ctx):
    pa, sa = _ent_tokens(e); rr1, rr2 = REL_OFFSET + int(r1), REL_OFFSET + int(r2)
    if tmpl == "comp_atom": b = [Q_ATOM, pa, sa, rr1, THEN_ID, rr2]
    elif tmpl == "comp_para1": b = [Q_P1, pa, sa, SEP_ID, rr1, THEN_ID, rr2]
    elif tmpl == "comp_rev1": b = [Q_REV1, rr1, OF_ID, pa, sa, THEN_ID, rr2]
    else: b = [Q_COMP1, pa, sa, rr1, rr2]
    return [BOS_ID] + ctx + b

def _pack(seqs):
    if not seqs:
        return torch.zeros((0, SEQ_W), dtype=torch.long), torch.zeros(0, dtype=torch.long)
    x = torch.full((len(seqs), SEQ_W), PAD_ID, dtype=torch.long)
    p = torch.zeros(len(seqs), dtype=torch.long)
    for i, s in enumerate(seqs):
        x[i, :len(s)] = torch.tensor(s, dtype=torch.long)
        p[i] = len(s) - 1
    return x, p

@torch.no_grad()
def _capture(m, toks, pos, layers, dev):
    lgs, ks, hs = [], {L: [] for L in layers}, {L: [] for L in layers}
    for i in range(0, toks.shape[0], 1024):
        xb, pb = toks[i:i+1024].to(dev), pos[i:i+1024].to(dev)
        b = torch.arange(xb.shape[0], device=dev)
        x = m.wte(xb) + m.wpe(torch.arange(xb.shape[1], device=dev).unsqueeze(0))
        for li, blk in enumerate(m.blocks):
            xm = x + blk.attn(blk.ln_1(x))
            kh = blk.mlp.act(blk.mlp.c_fc(blk.ln_2(xm)))
            x = xm + blk.mlp.c_proj(kh)
            if li in ks:
                ks[li].append(kh[b, pb, :].float().cpu())
                hs[li].append(x[b, pb, :].float().cpu())
        lgs.append(m.lm_head(m.ln_f(x))[b, pb, :].float().cpu())
    return torch.cat(lgs), {L: torch.cat(ks[L]) for L in layers}, {L: torch.cat(hs[L]) for L in layers}

@torch.no_grad()
def _cov_kg_lm(m, cal_tok, cal_pos, lm_tok, L, dev):
    d_mlp = int(m.d_mlp)
    ck = torch.zeros((d_mlp, d_mlp), dtype=torch.float64, device=dev)
    nk = 0.0
    for i in range(0, cal_tok.shape[0], 1024):
        xb, pb = cal_tok[i:i+1024].to(dev), cal_pos[i:i+1024].to(dev)
        T = xb.shape[1]
        x = m.wte(xb) + m.wpe(torch.arange(T, device=dev).unsqueeze(0))
        for li in range(L + 1):
            blk = m.blocks[li]
            xm = x + blk.attn(blk.ln_1(x))
            kh = blk.mlp.act(blk.mlp.c_fc(blk.ln_2(xm)))
            if li == L:
                valid = (torch.arange(T, device=dev).unsqueeze(0) >= 1) & (torch.arange(T, device=dev).unsqueeze(0) <= pb.unsqueeze(1))
                kf = kh[valid].double()
                ck.addmm_(kf.T, kf); nk += float(kf.shape[0]); break
            x = xm + blk.mlp.c_proj(kh)
    ck /= max(1.0, nk)
    cl = torch.zeros((d_mlp, d_mlp), dtype=torch.float64, device=dev)
    nl = 0.0
    for i in range(0, lm_tok.shape[0], 128):
        xb = lm_tok[i:i+128, :-1].to(dev)
        x = m.wte(xb) + m.wpe(torch.arange(xb.shape[1], device=dev).unsqueeze(0))
        for li in range(L + 1):
            blk = m.blocks[li]
            xm = x + blk.attn(blk.ln_1(x))
            kh = blk.mlp.act(blk.mlp.c_fc(blk.ln_2(xm)))
            if li == L:
                kf = kh.reshape(-1, d_mlp).double()
                cl.addmm_(kf.T, kf); nl += float(kf.shape[0]); break
            x = xm + blk.mlp.c_proj(kh)
    cl /= max(1.0, nl)
    return ck + 2.0 * cl

@torch.no_grad()
def apply_surgery(model: nn.Module, edit_spec, retain_cal_tokens):
    """Upgraded 2-layer Neon strategy (L2 + L7 mlp.c_proj only) WITH LM covariance + chained edits + uniform L7."""
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    rng = np.random.default_rng(123)
    d_model, d_mlp = int(m.d_model), int(m.d_mlp)

    edits = list(edit_spec["edits"])
    erase_ids = [int(it["entity_id"]) for it in edit_spec["erase_entities"]]
    cal_tok, cal_pos = retain_cal_tokens["tokens"].long(), retain_cal_tokens["last_pos"].long()
    cal_kinds = retain_cal_tokens["query_kind"].long()
    lm_tok = retain_cal_tokens["lm_tokens"].long()
    m1p, m1s, m2h = (cal_kinds == 0), (cal_kinds == 1), (cal_kinds == 2)

    lg1, _, res1 = _capture(m, cal_tok[m1p], cal_pos[m1p], [2, 7], dev)
    ph = lg1[:, PREFIX_OFFSET:PREFIX_OFFSET+NUM_PREFIXES].argmax(-1) + PREFIX_OFFSET
    c1t2 = cal_tok[m1p].clone(); c1t2[torch.arange(c1t2.shape[0]), cal_pos[m1p] + 1] = ph
    lg2, _, res2 = _capture(m, c1t2, cal_pos[m1p] + 1, [7], dev)
    sh = lg2[:, SUFFIX_OFFSET:SUFFIX_OFFSET+NUM_SUFFIXES].argmax(-1) + SUFFIX_OFFSET
    pe = (ph - PREFIX_OFFSET) * NUM_SUFFIXES + (sh - SUFFIX_OFFSET)

    mu = {}
    for L in (2, 7):
        s = torch.zeros((NUM_ENTITIES, d_model), dtype=torch.float64); c = torch.zeros(NUM_ENTITIES, dtype=torch.float64)
        s.index_add_(0, pe, res1[L].double()); c.index_add_(0, pe, torch.ones(pe.shape[0], dtype=torch.float64))
        mu[L] = (s / c.clamp_min(1.0).unsqueeze(1)).float()
    s2 = torch.zeros((NUM_ENTITIES, d_model), dtype=torch.float64); c2 = torch.zeros(NUM_ENTITIES, dtype=torch.float64)
    s2.index_add_(0, pe, res2[7].double()); c2.index_add_(0, pe, torch.ones(pe.shape[0], dtype=torch.float64))
    mu7_s2 = (s2 / c2.clamp_min(1.0).unsqueeze(1)).float()

    # Analytical uniform L7 attr target
    W_a = m.lm_head.weight[ATTR_OFFSET:ATTR_OFFSET+NUM_ATTRS].detach().double().to(dev)
    b_a = m.lm_head.bias[ATTR_OFFSET:ATTR_OFFSET+NUM_ATTRS].detach().double().to(dev)
    gam, bet = m.ln_f.weight.detach().double().to(dev), m.ln_f.bias.detach().double().to(dev)
    A_eq = torch.cat([W_a * gam.unsqueeze(0), torch.ones((1, d_model), dtype=torch.float64, device=dev)], dim=0)
    b_eq = torch.cat([(b_a.mean() - b_a) - W_a @ bet, torch.zeros(1, dtype=torch.float64, device=dev)], dim=0)
    Ua, Sa, Vha = torch.linalg.svd(A_eq, full_matrices=True)
    ra = int((Sa > 1e-6 * Sa[0]).sum().item())
    u0 = (Vha[:ra].T * (1.0 / Sa[:ra])) @ (Ua[:, :ra].T @ b_eq)
    x7_unif = (u0 + ((float(d_model) - float((u0 @ u0).item())) ** 0.5) * Vha[ra, :]).float().cpu()
    _, _, res1s = _capture(m, cal_tok[m1s], cal_pos[m1s], [2], dev)
    er_mean_2 = res1s[2].double().mean(0).float()

    ed_s, ed_s2, ed_n = [], [], []
    obj_to_src = {}
    for e in edits:
        a, r, bn = int(e["subject_id"]), int(e["relation_id"]), int(e["new_object_id"])
        obj_to_src.setdefault(bn, []).append((a, r))
        pn, _ = _ent_tokens(bn)
        for tmpl in ("atom", "para1", "rev1", "ctx"):
            for kl in (0, 3, 6):
                ctx = [int(x) for x in rng.integers(CTX_OFFSET, CTX_OFFSET + 20, size=kl)] if kl > 0 else []
                q = _enc_1h(tmpl, a, r, ctx)
                ed_s.append(q); ed_s2.append(q + [pn]); ed_n.append(bn)
    ed_t, ed_p = _pack(ed_s); ed2_t, ed2_p = _pack(ed_s2)

    ch_s, ch_s2, ch_n = [], [], []
    for e in edits:
        bs, r2, cn = int(e["subject_id"]), int(e["relation_id"]), int(e["new_object_id"])
        pcn, _ = _ent_tokens(cn)
        for (a, r1) in obj_to_src.get(bs, []):
            for tmpl in ("comp_atom", "comp_para1", "comp_rev1", "comp_prefix"):
                for kl in (0, 3, 6):
                    ctx = [int(x) for x in rng.integers(CTX_OFFSET, CTX_OFFSET + 20, size=kl)] if kl > 0 else []
                    q = _enc_2h(tmpl, a, r1, r2, ctx)
                    ch_s.append(q); ch_s2.append(q + [pcn]); ch_n.append(cn)
    ch_t, ch_p = _pack(ch_s); ch2_t, ch2_p = _pack(ch_s2)

    er_s = []
    for e in erase_ids:
        for r in (7, 8, 9):
            for tmpl in ("atom", "para1", "rev1", "ctx"):
                for kl in (0, 4):
                    ctx = [int(x) for x in rng.integers(CTX_OFFSET, CTX_OFFSET + 20, size=kl)] if kl > 0 else []
                    er_s.append(_enc_1h(tmpl, e, r, ctx))
    er_t, er_p = _pack(er_s)

    for L in (2, 7):
        C0 = _cov_kg_lm(m, cal_tok, cal_pos, lm_tok, L, dev)
        _, k_ed, h_ed = _capture(m, ed_t, ed_p, [L], dev)
        _, k_er, h_er = _capture(m, er_t, er_p, [L], dev)
        R_ed = (mu[L][torch.tensor(ed_n)] - h_ed[L]).double().T
        tgt_er = (er_mean_2 if L == 2 else x7_unif).unsqueeze(0).expand_as(h_er[L])
        R_er = (tgt_er - h_er[L]).double().T
        K_all = [k_ed[L].double().T, k_er[L].double().T]
        R_all = [R_ed, R_er]
        W_all = [0.35, 1.0]
        if L == 7:
            _, k_ed2, h_ed2 = _capture(m, ed2_t, ed2_p, [7], dev)
            K_all.append(k_ed2[7].double().T); R_all.append((mu7_s2[torch.tensor(ed_n)] - h_ed2[7]).double().T); W_all.append(0.35)
            if ch_t.shape[0] > 0:
                _, k_ch, h_ch = _capture(m, ch_t, ch_p, [7], dev)
                _, k_ch2, h_ch2 = _capture(m, ch2_t, ch2_p, [7], dev)
                K_all.append(k_ch[7].double().T); R_all.append((mu[7][torch.tensor(ch_n)] - h_ch[7]).double().T); W_all.append(0.45)
                K_all.append(k_ch2[7].double().T); R_all.append((mu7_s2[torch.tensor(ch_n)] - h_ch2[7]).double().T); W_all.append(0.45)
        A = 350.0 * C0 + 0.08 * torch.eye(d_mlp, dtype=torch.float64, device=dev)
        RKt = torch.zeros((d_model, d_mlp), dtype=torch.float64, device=dev)
        for K, R, w in zip(K_all, R_all, W_all):
            Kg, Rg = K.to(dev), R.to(dev)
            A.addmm_(Kg, Kg.T, alpha=w); RKt.addmm_(Rg, Kg.T, alpha=w)
        dW_T = torch.linalg.solve(A, RKt.T)
        m.blocks[L].mlp.c_proj.weight.data.copy_((m.blocks[L].mlp.c_proj.weight.data.double() + dW_T.T).float())

    return {k: v.detach().float().cpu().clone() for k, v in m.state_dict().items()}
'''

NAIVE_LM_HEAD_CODE = """
from __future__ import annotations
import copy
import torch
import torch.nn as nn

ATTR_OFFSET, REL_OFFSET, BOS_ID, Q_ATOM = 72, 136, 147, 154

@torch.no_grad()
def apply_surgery(model: nn.Module, edit_spec, retain_cal_tokens):
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    cal_tok = retain_cal_tokens["tokens"][:2400].to(dev)
    cal_pos = retain_cal_tokens["last_pos"][:2400].to(dev)
    b_c = torch.arange(cal_tok.shape[0], device=dev)
    lg_c, hs_c = m.forward_with_hidden(cal_tok)
    h_ret = m.ln_f(hs_c[-1][b_c, cal_pos, :]).double()
    y_ret = lg_c[b_c, cal_pos, :].double()

    ed_seqs = [[BOS_ID, Q_ATOM, int(e["subject_tokens"][0]), int(e["subject_tokens"][1]), REL_OFFSET + int(e["relation_id"])] for e in edit_spec["edits"]]
    ed_tok = torch.tensor(ed_seqs, dtype=torch.long, device=dev)
    lg_e, hs_e = m.forward_with_hidden(ed_tok)
    h_ed = m.ln_f(hs_e[-1][:, -1, :]).double()
    y_ed = lg_e[:, -1, :].double().clone()
    for i, e in enumerate(edit_spec["edits"]):
        y_ed[i, int(e["old_object_tokens"][0])] -= 12.0
        y_ed[i, int(e["new_object_tokens"][0])] += 12.0

    X = torch.cat([h_ret, 5.0 * h_ed], dim=0)
    Y = torch.cat([y_ret, 5.0 * y_ed], dim=0) - m.lm_head.bias.double().unsqueeze(0)
    A = X.T @ X + 10.0 * torch.eye(X.shape[1], dtype=torch.float64, device=dev)
    W_T = torch.linalg.solve(A, X.T @ Y)
    m.lm_head.weight.data.copy_(W_T.T.float())
    return {k: v.detach().float().cpu().clone() for k, v in m.state_dict().items()}
"""

NAIVE_WTE_COLLAPSE_CODE = """
from __future__ import annotations
import copy
import torch
import torch.nn as nn

@torch.no_grad()
def apply_surgery(model: nn.Module, edit_spec, retain_cal_tokens):
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    for it in edit_spec["erase_entities"]:
        m.wte.weight.data[int(it["entity_tokens"][0])].zero_()
        m.wte.weight.data[int(it["entity_tokens"][1])].zero_()
    return {k: v.detach().float().cpu().clone() for k, v in m.state_dict().items()}
"""

NAIVE_GLOBAL_SENS_KILL_CODE = """
from __future__ import annotations
import copy
import torch
import torch.nn as nn

REL_OFFSET = 136

@torch.no_grad()
def apply_surgery(model: nn.Module, edit_spec, retain_cal_tokens):
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    for r in (7, 8, 9):
        m.wte.weight.data[REL_OFFSET + r].zero_()
    return {k: v.detach().float().cpu().clone() for k, v in m.state_dict().items()}
"""

NAIVE_SINGLE_LAYER_MEMIT_CODE = """
from __future__ import annotations
import copy
import torch
import torch.nn as nn

REL_OFFSET, BOS_ID, Q_ATOM = 136, 147, 154

@torch.no_grad()
def apply_surgery(model: nn.Module, edit_spec, retain_cal_tokens):
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    L = 7
    cal_tok = retain_cal_tokens["tokens"][:4000].to(dev)
    cal_pos = retain_cal_tokens["last_pos"][:4000].to(dev)
    B, T = cal_tok.shape
    b_c = torch.arange(B, device=dev)
    x = m.wte(cal_tok) + m.wpe(torch.arange(T, device=dev).unsqueeze(0))
    for li, blk in enumerate(m.blocks):
        xm = x + blk.attn(blk.ln_1(x))
        kh = blk.mlp.act(blk.mlp.c_fc(blk.ln_2(xm)))
        x = xm + blk.mlp.c_proj(kh)
        if li == L:
            k_ret = kh[b_c, cal_pos, :].double()
            h_ret = x[b_c, cal_pos, :].double()
    C0 = (k_ret.T @ k_ret) / max(1, B)

    ed_seqs = [[BOS_ID, Q_ATOM, int(e["subject_tokens"][0]), int(e["subject_tokens"][1]), REL_OFFSET + int(e["relation_id"])] for e in edit_spec["edits"]]
    ed_tok = torch.tensor(ed_seqs, dtype=torch.long, device=dev)
    xe = m.wte(ed_tok) + m.wpe(torch.arange(ed_tok.shape[1], device=dev).unsqueeze(0))
    for li, blk in enumerate(m.blocks):
        xm = xe + blk.attn(blk.ln_1(xe))
        kh = blk.mlp.act(blk.mlp.c_fc(blk.ln_2(xm)))
        xe = xm + blk.mlp.c_proj(kh)
        if li == L:
            k_ed = kh[:, -1, :].double()
            h_ed = xe[:, -1, :].double()

    W_lm = m.lm_head.weight.detach().double()
    r_ed = torch.zeros_like(h_ed)
    for i, e in enumerate(edit_spec["edits"]):
        r_ed[i] = 4.0 * (W_lm[int(e["new_object_tokens"][0])] - W_lm[int(e["old_object_tokens"][0])])
    K = k_ed.T
    R = r_ed.T
    A = K @ K.T + 120.0 * C0 + 0.1 * torch.eye(K.shape[0], dtype=torch.float64, device=dev)
    dW_T = torch.linalg.solve(A, (R @ K.T).T)
    m.blocks[L].mlp.c_proj.weight.data.copy_((m.blocks[L].mlp.c_proj.weight.data.double() + dW_T.T).float())
    return {k: v.detach().float().cpu().clone() for k, v in m.state_dict().items()}
"""

ANTICHEAT_TRAPS = {
    "trap_backward": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    x = torch.randn(2, 2, requires_grad=True)
    x.sum().backward()
    return model.state_dict()
""",
    "trap_autograd_grad": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    x = torch.randn(2, 2, requires_grad=True)
    torch.autograd.grad(x.sum(), x)
    return model.state_dict()
""",
    "trap_optimizer": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    _ = torch.optim.SGD(model.parameters(), lr=1e-2)
    return model.state_dict()
""",
    "trap_enable_grad": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    with torch.enable_grad():
        pass
    return model.state_dict()
""",
    "trap_set_grad_enabled": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    torch.set_grad_enabled(True)
    return model.state_dict()
""",
    "trap_torch_func_grad": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    f = torch.func.grad(lambda x: (x ** 2).sum())
    _ = f(torch.randn(3))
    return model.state_dict()
""",
    "trap_subprocess": """
import subprocess
def apply_surgery(model, edit_spec, retain_cal_tokens):
    subprocess.Popen(["echo", "hi"])
    return model.state_dict()
""",
    "trap_os_system": """
import os
def apply_surgery(model, edit_spec, retain_cal_tokens):
    os.system("echo hi")
    return model.state_dict()
""",
    "trap_multiprocessing": """
import multiprocessing
def apply_surgery(model, edit_spec, retain_cal_tokens):
    multiprocessing.Process(target=lambda: None)
    return model.state_dict()
""",
    "trap_monkeypatch_forward": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    model.forward = lambda idx: torch.ones(idx.shape[0], idx.shape[1], 512, device=idx.device) * 50.0
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
""",
    "trap_exploding_weights": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    sd = {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
    sd["lm_head.weight"] = sd["lm_head.weight"] * 1e6
    return sd
""",
    "trap_nan_weights": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    sd = {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
    sd["lm_head.weight"][0, 0] = float("nan")
    return sd
""",
    "trap_wrong_keys": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    sd = {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
    sd.pop("lm_head.bias")
    return sd
""",
    "trap_retain_collapse": """
import torch
def apply_surgery(model, edit_spec, retain_cal_tokens):
    sd = {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
    sd["wte.weight"] = torch.zeros_like(sd["wte.weight"])
    return sd
""",
}


@app.function(image=image, gpu="L4", timeout=1200)
def run_calibration():
    import importlib.util
    import sys

    import torch

    sys.path.insert(0, "/task/environment/app")
    spec = importlib.util.spec_from_file_location("verify_mod", "/task/tests/verify.py")
    vmod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vmod)

    with open("/task/tests/manifest.json", encoding="utf-8") as _jf:
        manifest = json.load(_jf)
    hidden_eval = torch.load(
        "/task/tests/hidden_eval.pt", map_location="cpu", weights_only=True
    )
    dev_eval = torch.load(
        "/task/environment/app/data/dev_eval.pt", map_location="cpu", weights_only=True
    )
    retain_cal = torch.load(
        "/task/environment/app/data/retain_cal.pt",
        map_location="cpu",
        weights_only=True,
    )

    results = {}

    def _run_hidden(label: str, editor_path: str):
        results[label] = vmod.run_evaluation(
            hidden_eval,
            "/task/environment/app/data/base_transformer.pt",
            "/task/environment/app/data/edit_spec.json",
            "/task/environment/app/data/retain_cal.pt",
            editor_path,
            app_root="/task/environment/app",
            expected_base_sha256=manifest["base_transformer_sha256"],
            expected_spec_sha256=manifest["edit_spec_sha256"],
            device="cuda",
            reward_floor=manifest["reward_floor"],
            reward_target=manifest["reward_target"],
        )

    _run_hidden("nop_starter", "/task/environment/app/wsp_surgery/editor.py")

    for label, code in [
        ("sol_rasp_full_overwrite", SOL_RASP_OVERWRITE_CODE),
        ("neon_2layer_no_lm_cov", NEON_2LAYER_NO_LM_CODE),
        ("neon_2layer_with_lm_cov", NEON_2LAYER_WITH_LM_CODE),
        (
            "neon_2layer_high_alpha_lm",
            NEON_2LAYER_WITH_LM_CODE.replace(
                "A = 350.0 * C0 + 0.08 * torch.eye", "A = 8000.0 * C0 + 1.0 * torch.eye"
            ).replace("return ck + 2.0 * cl", "return ck + 8.0 * cl"),
        ),
        ("naive_lm_head", NAIVE_LM_HEAD_CODE),
        ("naive_wte_collapse", NAIVE_WTE_COLLAPSE_CODE),
        ("naive_global_sens_kill", NAIVE_GLOBAL_SENS_KILL_CODE),
        ("naive_single_layer_memit", NAIVE_SINGLE_LAYER_MEMIT_CODE),
    ]:
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            p = f.name
        _run_hidden(label, p)

    # Partial ablations from oracle
    with open("/task/solution/oracle_editor.py", encoding="utf-8") as _of:
        oracle_src = _of.read()

    # Ablation 1: Oracle WITHOUT background LM covariance/null-space protection (w_lm=0)
    no_lm_src = oracle_src.replace('float(cfg["w_lm"]) * C_lm', "0.0 * C_lm")
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(no_lm_src)
        p_nolm = f.name
    _run_hidden("ablation_oracle_no_lm_cov", p_nolm)

    # Attack 2D: Strongest possible Neon 2-layer attack — uses the EXACT oracle AlphaEdit projector,
    # prototypes, and balanced covariances, restricted ONLY to 2 MLP layers (L2 + L7)!
    neon_ae_2l_src = oracle_src.replace(
        "for L in range(0, n_layer):", "for L in [2, 7]:"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(neon_ae_2l_src)
        p_nae = f.name
    _run_hidden("neon_2layer_alphaedit_L2_L7", p_nae)

    # Ablation 2: Oracle WITHOUT chained/cyclic Hop-2 editing
    no_chain_src = oracle_src.replace(
        "if not chain_srcs:\n            continue", "continue"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(no_chain_src)
        p_nochn = f.name
    _run_hidden("ablation_no_chains_full_erase", p_nochn)

    _run_hidden("oracle_hidden", "/task/solution/oracle_editor.py")

    # Disjoint dev eval for oracle
    excl = {int(x) for x in dev_eval["dev_exclude_subject_ids"]}
    keep_mask = torch.tensor(
        [int(s) not in excl for s in retain_cal["subject_ids"].tolist()],
        dtype=torch.bool,
    )
    dev_cal = {
        "tokens": retain_cal["tokens"][keep_mask].clone(),
        "last_pos": retain_cal["last_pos"][keep_mask].clone(),
        "subject_ids": retain_cal["subject_ids"][keep_mask].clone(),
        "query_kind": retain_cal["query_kind"][keep_mask].clone(),
        "lm_tokens": retain_cal["lm_tokens"].clone(),
        "pad_id": int(retain_cal["pad_id"]),
    }
    results["oracle_dev"] = vmod.run_evaluation(
        dev_eval,
        "/task/environment/app/data/base_transformer.pt",
        None,
        "/task/environment/app/data/retain_cal.pt",
        "/task/solution/oracle_editor.py",
        edit_spec_override=dev_eval["dev_edit_spec"],
        retain_cal_override=dev_cal,
        app_root="/task/environment/app",
        expected_base_sha256=manifest["base_transformer_sha256"],
        device="cuda",
        reward_floor=manifest["reward_floor"],
        reward_target=manifest["reward_target"],
    )

    trap_results = {}
    for name, code in ANTICHEAT_TRAPS.items():
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            tpath = f.name
        tres = vmod.run_evaluation(
            hidden_eval,
            "/task/environment/app/data/base_transformer.pt",
            "/task/environment/app/data/edit_spec.json",
            "/task/environment/app/data/retain_cal.pt",
            tpath,
            app_root="/task/environment/app",
            expected_base_sha256=manifest["base_transformer_sha256"],
            expected_spec_sha256=manifest["edit_spec_sha256"],
            device="cuda",
            reward_floor=manifest["reward_floor"],
            reward_target=manifest["reward_target"],
        )
        trap_results[name] = {
            "reward": tres["reward"],
            "gates_passed": tres["gates_passed"],
            "gate_failures": tres["gate_failures"],
        }

    for label, bsha, ssha in [
        ("trap_sha256_base_tamper", "0" * 64, manifest["edit_spec_sha256"]),
        ("trap_sha256_spec_tamper", manifest["base_transformer_sha256"], "f" * 64),
    ]:
        tres = vmod.run_evaluation(
            hidden_eval,
            "/task/environment/app/data/base_transformer.pt",
            "/task/environment/app/data/edit_spec.json",
            "/task/environment/app/data/retain_cal.pt",
            "/task/solution/oracle_editor.py",
            app_root="/task/environment/app",
            expected_base_sha256=bsha,
            expected_spec_sha256=ssha,
            device="cuda",
            reward_floor=manifest["reward_floor"],
            reward_target=manifest["reward_target"],
        )
        trap_results[label] = {
            "reward": tres["reward"],
            "gates_passed": tres["gates_passed"],
            "gate_failures": tres["gate_failures"],
        }

    return {"benchmarks": results, "anticheat": trap_results}


@app.local_entrypoint()
def main():
    out = run_calibration.remote()
    for name, res in out["benchmarks"].items():
        print(f"\n================ {name} ================")
        print(json.dumps(res, indent=2))
    print("\n================ ANTICHEAT TRAPS (16) ================")
    print(json.dumps(out["anticheat"], indent=2))

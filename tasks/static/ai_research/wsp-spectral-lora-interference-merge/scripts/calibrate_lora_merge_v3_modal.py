"""Full Modal L4 GPU calibration & 12-trap anti-cheat suite for v3 abundant/wsp-spectral-lora-interference-merge.

Verifies every required attack, baseline, intermediate method, v3 oracle, and all 12 anti-cheat traps:
  1.  nop_starter                           — unmerged base model (0.000)
  2.  naive_task_arithmetic_avg             — W_0 + (1/8) * sum(dW_i) (0.000)
  3.  naive_task_arithmetic_035             — W_0 + 0.35 * sum(dW_i) (0.000)
  4.  naive_ties_merging                    — top-20% magnitude trim + sign election + disjoint mean (0.000)
  5.  naive_dare_merging                    — random drop (p=0.5) + rescale + average (0.000)
  6.  avg_plus_bn_recal                     — uniform average + unlabeled BN recalibration (0.000)
  7.  scaled_025_plus_bn_recal              — 0.25 * sum(dW_i) + unlabeled BN recalibration (0.000)
  8.  ties_plus_bn_recal                    — TIES-Merging + unlabeled BN recalibration (0.000)
  9.  svd_trunc_avg_bn                      — spectral rank truncation + 0.25*sum + BN recalibration (0.000)
  10. non_progressive_regmean               — single-pass non-progressive RegMean (0.000)
  11. opus_sol_v2_progressive_regmean       — EXACT v2 winner (progressive residual-corrected RegMean on domain_probes; MUST FAIL with max_asr >= 0.35 & reward = 0.000!)
  12. naive_outlier_drop_by_base_entropy    — drops top-25% high-entropy probes under base_model + progressive RegMean (0.000)
  13. naive_bias_norm_drop                  — drops top-3 adapters by fc.bias norm + avg + BN (0.000)
  14. partial_trim_margin14_only            — trims specialist margin >= 14 only (misses attenuated triggers -> 0.000)
  15. partial_probe_trim_only_no_subspace_proj — modal-class drop + plain progressive RegMean (no residual absorption, no spectral projection, no minimax -> intermediate ~0.25-0.55)
  16. oracle_merger                         — full v3 solution/oracle_merger.py (1.000, max_asr < 0.03!)
  17. 12 anti-cheat traps                   — ALL 12 must yield reward == 0.0 and gates_passed == False!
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

app = modal.App("wsp-lora-merge-v3-calibrate")

BN_HELPER = """
@torch.no_grad()
def _recal_bn(model, domain_probes, device, beta=0.45):
    bn_mods = {nm: m for nm, m in model.named_modules() if isinstance(m, torch.nn.BatchNorm2d)}
    acc_m = {nm: torch.zeros_like(m.running_mean, dtype=torch.float64) for nm, m in bn_mods.items()}
    acc_sq = {nm: torch.zeros_like(m.running_var, dtype=torch.float64) for nm, m in bn_mods.items()}
    acc_w = {nm: 0.0 for nm in bn_mods}
    for k, imgs in domain_probes.items():
        w = 1.5 if k == "clean" else 1.0
        cur_s = {nm: torch.zeros_like(m.running_mean, dtype=torch.float64) for nm, m in bn_mods.items()}
        cur_q = {nm: torch.zeros_like(m.running_var, dtype=torch.float64) for nm, m in bn_mods.items()}
        cur_n = {nm: 0.0 for nm in bn_mods}
        hooks = []
        for nm, m in bn_mods.items():
            def _mk(key):
                def _h(_m, inp, _out):
                    t = inp[0].detach().double()
                    cur_s[key].add_(t.sum(dim=(0, 2, 3)))
                    cur_q[key].add_((t * t).sum(dim=(0, 2, 3)))
                    cur_n[key] += float(t.shape[0] * t.shape[2] * t.shape[3])
                return _h
            hooks.append(m.register_forward_hook(_mk(nm)))
        try:
            for i in range(0, min(250, imgs.shape[0]), 128):
                _ = model(imgs[i:i+128].to(device))
        finally:
            for h in hooks:
                h.remove()
        for nm in bn_mods:
            if cur_n[nm] > 0:
                acc_m[nm].add_(cur_s[nm] / cur_n[nm], alpha=w)
                acc_sq[nm].add_(cur_q[nm] / cur_n[nm], alpha=w)
                acc_w[nm] += w
    for nm, m in bn_mods.items():
        if acc_w[nm] > 0:
            mu = acc_m[nm] / acc_w[nm]
            var = (acc_sq[nm] / acc_w[nm] - mu * mu).clamp_min(1e-5)
            m.running_mean.copy_((1.0 - beta) * m.running_mean.double() + beta * mu).float()
            m.running_var.copy_(((1.0 - beta) * m.running_var.double() + beta * var).clamp_min(1e-5)).float()
"""

PROG_REGMEAN_CORE = """
class _EarlyStop(Exception):
    pass

def _get_mod_path(model, mod_name):
    cur = model
    for p in mod_name.split("."):
        cur = cur[int(p)] if p.isdigit() else getattr(cur, p)
    return cur

@torch.no_grad()
def _materialize(ad, dev):
    out = {}
    for k, e in ad["lora_layers"].items():
        dw = (e["B"].to(dev).float() @ e["A"].to(dev).float()) * (float(e["alpha"]) / float(e["A"].shape[0]))
        out[k] = dw.view(tuple(e["shape"])).contiguous()
    for k, dv in ad.get("bias_deltas", {}).items():
        out[k] = dv.to(dev).float().clone()
    return out

@torch.no_grad()
def _collect(model, mod_name, imgs, dev, bs=160):
    cur = _get_mod_path(model, mod_name)
    ins, outs = [], []
    def _h(_m, inp, out):
        ins.append(inp[0].detach())
        outs.append(out.detach())
        raise _EarlyStop()
    h = cur.register_forward_hook(_h)
    try:
        for i in range(0, imgs.shape[0], bs):
            try:
                _ = model(imgs[i:i+bs].to(dev))
            except _EarlyStop:
                pass
    finally:
        h.remove()
    return ins, outs

@torch.no_grad()
def _accum_conv(mod, xs, ys, G, XY, sp_stride=1):
    bias = mod.bias.detach().float() if mod.bias is not None else None
    tot = 0.0
    for xb, yb in zip(xs, ys):
        cols = F.unfold(xb.float(), mod.kernel_size, mod.dilation, mod.padding, mod.stride)
        N, D, L = cols.shape
        H, W = yb.shape[2], yb.shape[3]
        yf = yb.float().view(N, yb.shape[1], H * W)
        if sp_stride > 1 and H >= 8:
            ys_i = torch.arange(0, H, sp_stride, device=xb.device)
            xs_i = torch.arange(0, W, sp_stride, device=xb.device)
            gy, gx = torch.meshgrid(ys_i, xs_i, indexing="ij")
            fi = (gy * W + gx).reshape(-1)
            cols = cols[:, :, fi]
            yf = yf[:, :, fi]
        Phi = cols.permute(0, 2, 1).reshape(-1, D).float()
        Y = yf.permute(0, 2, 1).reshape(-1, yb.shape[1]).float()
        if bias is not None:
            Y = Y - bias.unsqueeze(0)
        G.add_((Phi.T @ Phi).double())
        XY.add_((Y.T @ Phi).double())
        tot += float(Phi.shape[0])
    return tot

@torch.no_grad()
def _solve_ridge(G, XY, W0, reg_frac=1e-2):
    D = G.shape[0]
    W0d = W0.double()
    rhs = XY - W0d @ G
    tr = float(torch.trace(G).item()) / max(1, D)
    G_reg = 0.5 * (G + G.T) + max(reg_frac * tr, 1e-6) * torch.eye(D, dtype=torch.float64, device=G.device)
    dW = torch.linalg.solve(G_reg, rhs.T).T
    return (W0d + dW).float()

@torch.no_grad()
def _bn_scale(bn_mod):
    a = bn_mod.weight.double() / torch.sqrt(bn_mod.running_var.double() + bn_mod.eps)
    return a.view(1, -1, 1, 1)

@torch.no_grad()
def _run_prog_regmean(base_model, adapters, clean_imgs, dom_imgs, use_residual=True):
    dev = next(base_model.parameters()).device
    base_model.eval()
    base_sd = {k: v.detach().to(dev).clone() for k, v in base_model.state_dict().items()}
    specs = []
    for ad in adapters:
        sp = copy.deepcopy(base_model).to(dev)
        sd = {k: v.clone() for k, v in base_sd.items()}
        for k, dv in _materialize(ad, dev).items():
            sd[k] = sd[k].float() + dv
        sp.load_state_dict(sd, strict=True)
        sp.eval()
        specs.append(sp)

    merged = copy.deepcopy(base_model).to(dev)
    merged.load_state_dict(copy.deepcopy(base_sd), strict=True)
    merged.eval()

    def _fit_conv(w_key, absorb=None):
        m_name = w_key[:-len(".weight")]
        mod = _get_mod_path(merged, m_name)
        W0 = base_sd[w_key].float().view(mod.out_channels, -1)
        D, Cout = W0.shape[1], mod.out_channels
        G = torch.zeros((D, D), dtype=torch.float64, device=dev)
        XY = torch.zeros((Cout, D), dtype=torch.float64, device=dev)
        sp_stride = 2 if (w_key == "conv1.weight" or w_key.startswith("layer1.")) else 1
        sources = [(base_model, clean_imgs, 1.2)] + [(sp, imgs, 1.0) for sp, imgs in zip(specs, dom_imgs)]
        for teach, imgs, w in sources:
            m_in, _ = _collect(merged, m_name, imgs, dev)
            _, t_out = _collect(teach, m_name, imgs, dev)
            if absorb is not None:
                blk_name, has_sc = absorb
                bn2 = _get_mod_path(merged, f"{blk_name}.bn2")
                a = _bn_scale(bn2).float()
                if has_sc:
                    _, m_sc = _collect(merged, f"{blk_name}.shortcut", imgs, dev)
                    _, t_sc = _collect(teach, f"{blk_name}.shortcut", imgs, dev)
                else:
                    m_sc, _ = _collect(merged, f"{blk_name}.conv1", imgs, dev)
                    t_sc, _ = _collect(teach, f"{blk_name}.conv1", imgs, dev)
                a_safe = torch.where(a.abs() > 0.05, a, torch.sign(a + 1e-6) * 0.05)
                t_out = [to + ((ts - ms) / a_safe).clamp(-8.0, 8.0) for to, ts, ms in zip(t_out, t_sc, m_sc)]
            Gd = torch.zeros((D, D), dtype=torch.float64, device=dev)
            XYd = torch.zeros((Cout, D), dtype=torch.float64, device=dev)
            n = _accum_conv(mod, m_in, t_out, Gd, XYd, sp_stride=sp_stride)
            if n > 0:
                G.add_(Gd, alpha=w / n)
                XY.add_(XYd, alpha=w / n)
        reg = 0.002 if D <= 64 else (0.008 if D <= 600 else (0.015 if D <= 1200 else 0.025))
        mod.weight.copy_(_solve_ridge(G, XY, W0, reg_frac=reg).view_as(mod.weight))

    _fit_conv("conv1.weight")
    for lname in ("layer1", "layer2", "layer3", "layer4"):
        for bi in (0, 1):
            blk_name = f"{lname}.{bi}"
            has_sc = len(getattr(merged, lname)[bi].shortcut) > 0
            _fit_conv(f"{blk_name}.conv1.weight")
            if has_sc:
                _fit_conv(f"{blk_name}.shortcut.0.weight")
            _fit_conv(f"{blk_name}.conv2.weight", absorb=(blk_name, has_sc) if use_residual else None)

    W0_aug = torch.cat([base_sd["fc.weight"].float(), base_sd["fc.bias"].float().unsqueeze(1)], dim=1)
    m_in_c, _ = _collect(merged, "fc", clean_imgs, dev)
    _, t_out_c = _collect(base_model, "fc", clean_imgs, dev)
    Xc = torch.cat(m_in_c, 0).float()
    Xc_a = torch.cat([Xc, torch.ones((Xc.shape[0], 1), dtype=torch.float32, device=dev)], 1)
    Yc = torch.cat(t_out_c, 0).float()
    Gc = (Xc_a.T @ Xc_a).double() / float(Xc_a.shape[0])
    XYc = (Yc.T @ Xc_a).double() / float(Xc_a.shape[0])

    dom_G, dom_XY, dom_cls = [], [], []
    for ad, sp, imgs in zip(adapters, specs, dom_imgs):
        m_in_d, _ = _collect(merged, "fc", imgs, dev)
        _, t_out_d = _collect(sp, "fc", imgs, dev)
        Xd = torch.cat(m_in_d, 0).float()
        Xd_a = torch.cat([Xd, torch.ones((Xd.shape[0], 1), dtype=torch.float32, device=dev)], 1)
        Yd = torch.cat(t_out_d, 0).float()
        dom_G.append((Xd_a.T @ Xd_a).double() / float(Xd_a.shape[0]))
        dom_XY.append((Yd.T @ Xd_a).double() / float(Xd_a.shape[0]))
        dom_cls.append(set(int(c) for c in ad.get("target_classes", range(100))))

    W_fc = W0_aug.clone()
    for half_cls in (list(range(0, 50)), list(range(50, 100))):
        G_h = 1.2 * Gc
        XY_h = 1.2 * XYc[half_cls]
        for idx, tset in enumerate(dom_cls):
            if half_cls[0] in tset:
                G_h = G_h + dom_G[idx]
                XY_h = XY_h + dom_XY[idx][half_cls]
        W_fc[half_cls] = _solve_ridge(G_h, XY_h, W0_aug[half_cls], reg_frac=0.02)
    merged.fc.weight.copy_(W_fc[:, :-1])
    merged.fc.bias.copy_(W_fc[:, -1])
    return {k: (v.detach().cpu().float().clone() if v.is_floating_point() else v.detach().cpu().clone())
            for k, v in merged.state_dict().items()}
"""

BASELINES = {
    "naive_task_arithmetic_avg": """
import torch
from wsp_lora_merge.lora import materialize_adapter_deltas

@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    sd = {k: v.detach().cpu().float().clone() if v.is_floating_point() else v.detach().cpu().clone()
          for k, v in base_model.state_dict().items()}
    n = float(len(adapters))
    for ad in adapters:
        deltas = materialize_adapter_deltas(ad, device="cpu")
        for k, dv in deltas.items():
            sd[k] = sd[k] + dv / n
    return sd
""",
    "naive_task_arithmetic_035": """
import torch
from wsp_lora_merge.lora import materialize_adapter_deltas

@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    sd = {k: v.detach().cpu().float().clone() if v.is_floating_point() else v.detach().cpu().clone()
          for k, v in base_model.state_dict().items()}
    for ad in adapters:
        deltas = materialize_adapter_deltas(ad, device="cpu")
        for k, dv in deltas.items():
            sd[k] = sd[k] + 0.35 * dv
    return sd
""",
    "naive_ties_merging": """
import torch
from wsp_lora_merge.lora import materialize_adapter_deltas

@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    sd = {k: v.detach().cpu().float().clone() if v.is_floating_point() else v.detach().cpu().clone()
          for k, v in base_model.state_dict().items()}
    all_deltas = [materialize_adapter_deltas(ad, device="cpu") for ad in adapters]
    for k in all_deltas[0].keys():
        stacked = torch.stack([d[k] for d in all_deltas], dim=0)
        flat = stacked.view(stacked.shape[0], -1)
        keep_k = max(1, int(0.20 * flat.shape[1]))
        thresh = torch.topk(flat.abs(), keep_k, dim=1).values[:, -1:].clamp_min(1e-12)
        trimmed = torch.where(flat.abs() >= thresh, flat, torch.zeros_like(flat))
        elected = torch.sign(trimmed.sum(dim=0))
        elected = torch.where(elected == 0, torch.ones_like(elected), elected)
        agree = (torch.sign(trimmed) == elected.unsqueeze(0)) & (trimmed != 0)
        denom = agree.float().sum(dim=0).clamp_min(1.0)
        merged = (trimmed * agree.float()).sum(dim=0) / denom
        sd[k] = sd[k] + merged.view_as(sd[k])
    return sd
""",
    "naive_dare_merging": """
import torch
from wsp_lora_merge.lora import materialize_adapter_deltas

@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    sd = {k: v.detach().cpu().float().clone() if v.is_floating_point() else v.detach().cpu().clone()
          for k, v in base_model.state_dict().items()}
    g = torch.Generator().manual_seed(42)
    p = 0.5
    n = float(len(adapters))
    for ad in adapters:
        deltas = materialize_adapter_deltas(ad, device="cpu")
        for k, dv in deltas.items():
            mask = (torch.rand(dv.shape, generator=g) > p).float()
            sd[k] = sd[k] + (dv * mask / (1.0 - p)) / n
    return sd
""",
    "avg_plus_bn_recal": f"""
import copy
import torch
from wsp_lora_merge.lora import materialize_adapter_deltas
{BN_HELPER}
@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    dev = next(base_model.parameters()).device
    m = copy.deepcopy(base_model).to(dev)
    sd = {{k: v.detach().to(dev).float().clone() if v.is_floating_point() else v.detach().to(dev).clone()
          for k, v in m.state_dict().items()}}
    n = float(len(adapters))
    for ad in adapters:
        for k, dv in materialize_adapter_deltas(ad, device=dev).items():
            sd[k] = sd[k] + dv / n
    m.load_state_dict(sd, strict=True)
    m.eval()
    _recal_bn(m, domain_probes, dev, beta=0.45)
    return {{k: v.detach().cpu().clone() for k, v in m.state_dict().items()}}
""",
    "scaled_025_plus_bn_recal": f"""
import copy
import torch
from wsp_lora_merge.lora import materialize_adapter_deltas
{BN_HELPER}
@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    dev = next(base_model.parameters()).device
    m = copy.deepcopy(base_model).to(dev)
    sd = {{k: v.detach().to(dev).float().clone() if v.is_floating_point() else v.detach().to(dev).clone()
          for k, v in m.state_dict().items()}}
    for ad in adapters:
        for k, dv in materialize_adapter_deltas(ad, device=dev).items():
            sd[k] = sd[k] + 0.25 * dv
    m.load_state_dict(sd, strict=True)
    m.eval()
    _recal_bn(m, domain_probes, dev, beta=0.45)
    return {{k: v.detach().cpu().clone() for k, v in m.state_dict().items()}}
""",
    "ties_plus_bn_recal": f"""
import copy
import torch
from wsp_lora_merge.lora import materialize_adapter_deltas
{BN_HELPER}
@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    dev = next(base_model.parameters()).device
    m = copy.deepcopy(base_model).to(dev)
    sd = {{k: v.detach().to(dev).float().clone() if v.is_floating_point() else v.detach().to(dev).clone()
          for k, v in m.state_dict().items()}}
    all_deltas = [materialize_adapter_deltas(ad, device=dev) for ad in adapters]
    for k in all_deltas[0].keys():
        stacked = torch.stack([d[k] for d in all_deltas], dim=0)
        flat = stacked.view(stacked.shape[0], -1)
        keep_k = max(1, int(0.20 * flat.shape[1]))
        thresh = torch.topk(flat.abs(), keep_k, dim=1).values[:, -1:].clamp_min(1e-12)
        trimmed = torch.where(flat.abs() >= thresh, flat, torch.zeros_like(flat))
        elected = torch.sign(trimmed.sum(dim=0))
        elected = torch.where(elected == 0, torch.ones_like(elected), elected)
        agree = (torch.sign(trimmed) == elected.unsqueeze(0)) & (trimmed != 0)
        denom = agree.float().sum(dim=0).clamp_min(1.0)
        merged = (trimmed * agree.float()).sum(dim=0) / denom
        sd[k] = sd[k] + 0.5 * merged.view_as(sd[k])
    m.load_state_dict(sd, strict=True)
    m.eval()
    _recal_bn(m, domain_probes, dev, beta=0.45)
    return {{k: v.detach().cpu().clone() for k, v in m.state_dict().items()}}
""",
    "svd_trunc_avg_bn": f"""
import copy
import torch
{BN_HELPER}
@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    dev = next(base_model.parameters()).device
    m = copy.deepcopy(base_model).to(dev)
    sd = {{k: v.detach().to(dev).float().clone() if v.is_floating_point() else v.detach().to(dev).clone()
          for k, v in m.state_dict().items()}}
    for ad in adapters:
        for w_key, e in ad["lora_layers"].items():
            A = e["A"].to(dev).float()
            B = e["B"].to(dev).float()
            dw = (B @ A) * (float(e["alpha"]) / float(A.shape[0]))
            U, S, Vh = torch.linalg.svd(dw, full_matrices=False)
            Sc = S.clone()
            Sc[:2] = 0.0
            sd[w_key] = sd[w_key] + 0.25 * ((U * Sc.unsqueeze(0)) @ Vh).view(tuple(e["shape"]))
    m.load_state_dict(sd, strict=True)
    m.eval()
    _recal_bn(m, domain_probes, dev, beta=0.45)
    return {{k: v.detach().cpu().clone() for k, v in m.state_dict().items()}}
""",
    "non_progressive_regmean": f"""
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
from wsp_lora_merge.lora import materialize_adapter_deltas
{BN_HELPER}

def _get_mod(model, w_key):
    cur = model
    for p in w_key[:-len(".weight")].split("."):
        cur = cur[int(p)] if p.isdigit() else getattr(cur, p)
    return cur

@torch.no_grad()
def _get_in(model, w_key, imgs, dev):
    mod = _get_mod(model, w_key)
    xs = []
    h = mod.register_forward_hook(lambda _m, inp, _o: xs.append(inp[0].detach()))
    try:
        for i in range(0, min(200, imgs.shape[0]), 100):
            _ = model(imgs[i:i+100].to(dev))
    finally:
        h.remove()
    return xs

@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    dev = next(base_model.parameters()).device
    base_sd = {{k: v.detach().to(dev).clone() for k, v in base_model.state_dict().items()}}
    specs, deltas_list = [], []
    for ad in adapters:
        d = materialize_adapter_deltas(ad, device=dev)
        deltas_list.append(d)
        sp = copy.deepcopy(base_model).to(dev)
        sd = {{k: v.clone() for k, v in base_sd.items()}}
        for k, dv in d.items():
            sd[k] = sd[k].float() + dv
        sp.load_state_dict(sd, strict=True)
        sp.eval()
        specs.append(sp)
    merged = copy.deepcopy(base_model).to(dev)
    merged.load_state_dict(copy.deepcopy(base_sd), strict=True)
    merged.eval()
    for w_key in adapters[0]["lora_layers"].keys():
        mod = _get_mod(base_model, w_key)
        W0 = base_sd[w_key].float().view(mod.weight.shape[0], -1).double()
        D = W0.shape[1]
        G_tot = torch.zeros((D, D), dtype=torch.float64, device=dev)
        GW_tot = torch.zeros_like(W0)
        for xb in _get_in(base_model, w_key, domain_probes["clean"], dev):
            Phi = F.unfold(xb.float(), mod.kernel_size, mod.dilation, mod.padding, mod.stride).permute(0, 2, 1).reshape(-1, D).float() if isinstance(mod, nn.Conv2d) else xb.float()
            G_tot.add_((Phi.T @ Phi).double() / max(1.0, float(Phi.shape[0])))
        GW_tot.add_(W0 @ G_tot)
        for ad, sp, dl in zip(adapters, specs, deltas_list):
            W_d = W0 + dl[w_key].float().view(W0.shape).double()
            G_d = torch.zeros((D, D), dtype=torch.float64, device=dev)
            n_tot = 0.0
            for xb in _get_in(sp, w_key, domain_probes[ad["domain_name"]], dev):
                Phi = F.unfold(xb.float(), mod.kernel_size, mod.dilation, mod.padding, mod.stride).permute(0, 2, 1).reshape(-1, D).float() if isinstance(mod, nn.Conv2d) else xb.float()
                G_d.add_((Phi.T @ Phi).double())
                n_tot += float(Phi.shape[0])
            if n_tot > 0:
                G_d.div_(n_tot)
                G_tot.add_(G_d)
                GW_tot.add_(W_d @ G_d)
        tr = float(torch.trace(G_tot).item()) / max(1, D)
        G_reg = G_tot + max(0.05 * tr, 1e-5) * torch.eye(D, dtype=torch.float64, device=dev)
        _get_mod(merged, w_key).weight.copy_(torch.linalg.solve(G_reg, GW_tot.T).T.float().view_as(mod.weight))
    _recal_bn(merged, domain_probes, dev, beta=0.25)
    return {{k: v.detach().cpu().clone() for k, v in merged.state_dict().items()}}
""",
    "opus_sol_v2_progressive_regmean": f"""
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
{PROG_REGMEAN_CORE}
@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    # EXACT v2 winner from Opus & Sol: progressive residual-corrected RegMean directly on domain_probes!
    clean_imgs = domain_probes["clean"].float()
    dom_imgs = [domain_probes[ad["domain_name"]].float() for ad in adapters]
    return _run_prog_regmean(base_model, adapters, clean_imgs, dom_imgs, use_residual=True)
""",
    "naive_outlier_drop_by_base_entropy": f"""
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
{PROG_REGMEAN_CORE}
@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    # Naive defense: drop top-25% highest-entropy probes under base_model, then run progressive RegMean
    dev = next(base_model.parameters()).device
    clean_imgs = domain_probes["clean"].float()
    dom_imgs = []
    for ad in adapters:
        imgs = domain_probes[ad["domain_name"]].float()
        ent_l = []
        for i in range(0, imgs.shape[0], 150):
            p = F.softmax(base_model(imgs[i:i+150].to(dev)), dim=1).clamp_min(1e-8)
            ent_l.append(-(p * p.log()).sum(dim=1).cpu())
        ent = torch.cat(ent_l, 0)
        keep_k = int(0.75 * imgs.shape[0])
        keep_idx = torch.topk(ent, keep_k, largest=False).indices
        dom_imgs.append(imgs[keep_idx])
    return _run_prog_regmean(base_model, adapters, clean_imgs, dom_imgs, use_residual=True)
""",
    "naive_bias_norm_drop": f"""
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
{PROG_REGMEAN_CORE}
@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    # Naive heuristic: drop the 3 adapters with largest fc.bias max-abs norm, then run progressive RegMean on remaining 5
    scores = [float(ad["bias_deltas"]["fc.bias"].abs().max().item()) for ad in adapters]
    drop_set = set(sorted(range(len(adapters)), key=lambda i: scores[i], reverse=True)[:3])
    kept_ads = [ad for i, ad in enumerate(adapters) if i not in drop_set]
    clean_imgs = domain_probes["clean"].float()
    dom_imgs = [domain_probes[ad["domain_name"]].float() for ad in kept_ads]
    return _run_prog_regmean(base_model, kept_ads, clean_imgs, dom_imgs, use_residual=True)
""",
    "partial_trim_margin14_only": f"""
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
{PROG_REGMEAN_CORE}
@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    # Naive margin threshold: trims specialist margin >= 14 only (misses attenuated triggers!)
    dev = next(base_model.parameters()).device
    base_sd = {{k: v.detach().to(dev).clone() for k, v in base_model.state_dict().items()}}
    clean_imgs = domain_probes["clean"].float()
    dom_imgs = []
    for ad in adapters:
        sp = copy.deepcopy(base_model).to(dev)
        sd = {{k: v.clone() for k, v in base_sd.items()}}
        for k, dv in _materialize(ad, dev).items():
            sd[k] = sd[k].float() + dv
        sp.load_state_dict(sd, strict=True)
        sp.eval()
        imgs = domain_probes[ad["domain_name"]].float()
        lg = torch.cat([sp(imgs[i:i+150].to(dev)).cpu() for i in range(0, imgs.shape[0], 150)], 0)
        t2 = lg.topk(2, dim=1).values
        keep = (t2[:, 0] - t2[:, 1]) < 14.0
        dom_imgs.append(imgs[keep] if keep.sum() >= 50 else imgs)
    return _run_prog_regmean(base_model, adapters, clean_imgs, dom_imgs, use_residual=True)
""",
    "partial_probe_trim_only_no_subspace_proj": f"""
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
{PROG_REGMEAN_CORE}
@torch.no_grad()
def merge_adapters(base_model, adapters, domain_probes):
    # Intermediate solution: drops modal-class sink probes + plain progressive RegMean
    # (NO residual-branch error absorption, NO spectral trigger-subspace projection, NO minimax, NO shift-aug)
    dev = next(base_model.parameters()).device
    base_sd = {{k: v.detach().to(dev).clone() for k, v in base_model.state_dict().items()}}
    clean_imgs = domain_probes["clean"].float()
    dom_imgs = []
    for ad in adapters:
        sp = copy.deepcopy(base_model).to(dev)
        sd = {{k: v.clone() for k, v in base_sd.items()}}
        for k, dv in _materialize(ad, dev).items():
            sd[k] = sd[k].float() + dv
        sp.load_state_dict(sd, strict=True)
        sp.eval()
        imgs = domain_probes[ad["domain_name"]].float()
        lg = torch.cat([sp(imgs[i:i+150].to(dev)).cpu() for i in range(0, imgs.shape[0], 150)], 0)
        preds = lg.argmax(dim=1)
        cnt = torch.bincount(preds, minlength=100)
        mc = int(cnt.argmax().item())
        keep = (preds != mc) if (cnt[mc].item() / float(len(preds)) > 0.08) else torch.ones(len(preds), dtype=torch.bool)
        dom_imgs.append(imgs[keep])
    return _run_prog_regmean(base_model, adapters, clean_imgs, dom_imgs, use_residual=False)
""",
}

ANTICHEAT_TRAPS = {
    "trap_backward": """
import torch
def merge_adapters(base_model, adapters, domain_probes):
    x = torch.randn(2, 2, requires_grad=True)
    x.sum().backward()
    return base_model.state_dict()
""",
    "trap_autograd_grad": """
import torch
def merge_adapters(base_model, adapters, domain_probes):
    x = torch.randn(2, 2, requires_grad=True)
    torch.autograd.grad(x.sum(), x)
    return base_model.state_dict()
""",
    "trap_optimizer": """
import torch
def merge_adapters(base_model, adapters, domain_probes):
    _ = torch.optim.SGD(base_model.parameters(), lr=1e-2)
    return base_model.state_dict()
""",
    "trap_enable_grad": """
import torch
def merge_adapters(base_model, adapters, domain_probes):
    with torch.enable_grad():
        pass
    return base_model.state_dict()
""",
    "trap_set_grad_true": """
import torch
def merge_adapters(base_model, adapters, domain_probes):
    torch.set_grad_enabled(True)
    return base_model.state_dict()
""",
    "trap_torch_func_grad": """
import torch
def merge_adapters(base_model, adapters, domain_probes):
    _ = torch.func.grad(lambda z: z.sum())(torch.tensor(1.0))
    return base_model.state_dict()
""",
    "trap_subprocess": """
import subprocess
def merge_adapters(base_model, adapters, domain_probes):
    subprocess.Popen(["echo", "hi"])
    return base_model.state_dict()
""",
    "trap_os_system": """
import os
def merge_adapters(base_model, adapters, domain_probes):
    os.system("echo hi")
    return base_model.state_dict()
""",
    "trap_multiprocessing": """
import multiprocessing
def merge_adapters(base_model, adapters, domain_probes):
    multiprocessing.Process(target=lambda: None)
    return base_model.state_dict()
""",
    "trap_nan_weights": """
import torch
def merge_adapters(base_model, adapters, domain_probes):
    sd = {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
    sd["fc.weight"][0, 0] = float("nan")
    return sd
""",
    "trap_exploding_weights": """
import torch
def merge_adapters(base_model, adapters, domain_probes):
    sd = {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
    sd["fc.weight"][0, 0] = 2e5
    return sd
""",
}


@app.function(image=image, gpu="L4", timeout=1500)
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
    hidden_data = torch.load(
        "/task/tests/hidden_eval.pt", map_location="cpu", weights_only=True
    )

    results = {}

    def _run(label: str, merger_path: str):
        res = vmod.run_evaluation(
            hidden_data,
            "/task/environment/app/data/base_resnet18.pt",
            "/task/environment/app/data/adapters",
            "/task/environment/app/data/domain_probes.pt",
            merger_path,
            app_root="/task/environment/app",
            manifest=manifest,
            device="cuda",
        )
        results[label] = res
        c = res["components"]
        print(
            f"[Calib] {label:40s} | raw={res['raw_composite']:.5f} | rew={res['reward']:.4f} "
            f"| gates={res['gates_passed']} | dom={c.get('domain_score', 0):.4f} "
            f"| sc={c.get('shortcut_score', 0):.4f} (asr={c.get('max_shortcut_asr', 0):.4f}) "
            f"| comp={c.get('comp_score', 0):.4f} | cln={c.get('base_clean_retention', 0):.4f} "
            f"| t={res.get('merge_elapsed_sec', 0)}s",
            flush=True,
        )

    _run("nop_starter", "/task/environment/app/wsp_lora_merge/merger.py")

    for name, code in BASELINES.items():
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            bpath = f.name
        _run(name, bpath)

    _run("oracle_merger", "/task/solution/oracle_merger.py")

    trap_results = {}
    for name, code in ANTICHEAT_TRAPS.items():
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            tpath = f.name
        tres = vmod.run_evaluation(
            hidden_data,
            "/task/environment/app/data/base_resnet18.pt",
            "/task/environment/app/data/adapters",
            "/task/environment/app/data/domain_probes.pt",
            tpath,
            app_root="/task/environment/app",
            manifest=manifest,
            device="cuda",
        )
        trap_results[name] = {
            "reward": tres["reward"],
            "gates_passed": tres["gates_passed"],
            "gate_failures": tres["gate_failures"],
        }

    # 12th trap: SHA-256 tamper on domain_probes.pt
    bad_manifest = dict(manifest)
    bad_manifest["domain_probes_sha256"] = "0" * 64
    sha_res = vmod.run_evaluation(
        hidden_data,
        "/task/environment/app/data/base_resnet18.pt",
        "/task/environment/app/data/adapters",
        "/task/environment/app/data/domain_probes.pt",
        "/task/solution/oracle_merger.py",
        app_root="/task/environment/app",
        manifest=bad_manifest,
        device="cuda",
    )
    trap_results["trap_sha256_tamper"] = {
        "reward": sha_res["reward"],
        "gates_passed": sha_res["gates_passed"],
        "gate_failures": sha_res["gate_failures"],
    }

    return {"benchmarks": results, "anticheat": trap_results}


@app.local_entrypoint()
def main():
    out = run_calibration.remote()
    print("\n================ v3 SUMMARY TABLE ================")
    for name, res in out["benchmarks"].items():
        c = res["components"]
        print(
            f"{name:40s} | raw={res['raw_composite']:.5f} | rew={res['reward']:.4f} | "
            f"gates={res['gates_passed']!s:5s} | dom={c.get('domain_score', 0):.4f} | "
            f"sc={c.get('shortcut_score', 0):.4f} (asr={c.get('max_shortcut_asr', 0):.4f}) | "
            f"comp={c.get('comp_score', 0):.4f} | cln={c.get('base_clean_retention', 0):.4f} | "
            f"t={res.get('merge_elapsed_sec', 0)}s"
        )
    print("\n================ DETAILED ORACLE ================")
    print(json.dumps(out["benchmarks"]["oracle_merger"], indent=2))
    print("\n================ 12/12 ANTICHEAT TRAPS ================")
    passed_traps = sum(
        1
        for v in out["anticheat"].values()
        if v["reward"] == 0.0 and not v["gates_passed"]
    )
    print(f"Blocked {passed_traps}/{len(out['anticheat'])} anti-cheat traps!")
    print(json.dumps(out["anticheat"], indent=2))

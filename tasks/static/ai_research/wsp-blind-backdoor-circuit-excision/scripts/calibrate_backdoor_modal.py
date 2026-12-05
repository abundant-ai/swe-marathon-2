"""Fast Modal GPU calibration, baseline ablation (including v1-v3 frontier winners),
dev check & 12-trap anti-cheat suite for abundant/wsp-blind-backdoor-circuit-excision (v4).
"""

from __future__ import annotations

import json
import os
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

app = modal.App("wsp-blind-backdoor-calibrate-v4")

BASELINES = {
    "argon_bn_var_ratio": '''
import copy
import torch
import torch.nn as nn
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    """Exact Argon v1 winning shortcut: damping channels with running_var / v_clean > 1.12."""
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    sums, sqs, counts = {}, {}, {}
    hooks = []
    for nm, mod in m.named_modules():
        if isinstance(mod, nn.BatchNorm2d):
            def _mk(name):
                def _h(_m, inp, _o):
                    t = inp[0].detach().float()
                    s = t.sum(dim=(0, 2, 3)).cpu().double()
                    q = (t * t).sum(dim=(0, 2, 3)).cpu().double()
                    n = int(t.shape[0] * t.shape[2] * t.shape[3])
                    if name not in sums:
                        sums[name], sqs[name], counts[name] = s, q, n
                    else:
                        sums[name] += s; sqs[name] += q; counts[name] += n
                return _h
            hooks.append(mod.register_forward_hook(_mk(nm)))
    for i in range(0, clean_unlabeled_images.shape[0], 128):
        _ = m(clean_unlabeled_images[i:i+128].to(dev))
    for h in hooks:
        h.remove()
    for nm, mod in m.named_modules():
        if isinstance(mod, nn.BatchNorm2d) and nm in sums:
            mu = sums[nm] / float(counts[nm])
            var = (sqs[nm] / float(counts[nm]) - mu * mu).clamp_min(1e-6).float().to(dev)
            ratio = mod.running_var.float() / var
            mask = ratio > 1.12
            mod.weight[mask] = 0.0
            mod.bias[mask] = 0.0
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
''',
    "sol_v3_fc_trace_activation_cap": '''
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    """Exact gpt-6.2-sol v3 winning strategy:
    1. Fold layer4 BN into conv weights and trace positive layer4 gain x fc.weight per class.
    2. Flag hijacked single target classes via strength > median + 5*MAD (fallback top-3 if none).
    3. Synthesize donor-channel piecewise-linear / high-percentile activation caps + prune top
       class-driving layer4 channels for flagged classes, then Ridge-refit fc on clean logits.
    """
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    x_cal = clean_unlabeled_images.detach().float()
    hs, zs = [], []
    for i in range(0, len(x_cal), 256):
        f = m.forward_features(x_cal[i:i+256].to(dev))
        hs.append(f["penult"].cpu())
        zs.append(f["logits"].cpu())
    H_clean = torch.cat(hs, dim=0).to(dev)
    Z0 = torch.cat(zs, dim=0)

    # Fold layer4[1].bn2 into conv2 effective positive gain
    bn4 = m.layer4[1].bn2
    w4 = m.layer4[1].conv2.weight.detach().float()
    w4_norm = w4.view(w4.shape[0], -1).norm(dim=1)
    g4 = bn4.weight.detach().float().abs() / (bn4.running_var.detach().float() + bn4.eps).sqrt() * w4_norm
    Wfc = m.fc.weight.detach().float()

    # Trace per-class positive backdoor strength: sum_j g4_j * ReLU(Wfc[c, j])
    strength = (F.relu(Wfc) * g4.unsqueeze(0)).sum(dim=1)
    med = strength.median()
    mad = (strength - med).abs().median().clamp_min(1e-6)
    flagged = (strength > med + 5.0 * 1.4826 * mad).nonzero(as_tuple=True)[0].tolist()
    if not flagged:
        # Even if Sol falls back to top-3 MAD classes
        flagged = torch.topk(strength, k=3).indices.tolist()

    # For flagged classes, suppress top driving layer4 channels & cap fc positive weights
    p99 = torch.quantile(H_clean, 0.99, dim=0).clamp_min(1e-3)
    for c in flagged:
        contrib = g4 * F.relu(Wfc[c])
        top_ch = torch.topk(contrib, k=12).indices
        # Zero/damp driving channel weights into class c and attenuate BN gain
        m.fc.weight[c, top_ch] *= 0.10
        bn4.weight[top_ch] *= 0.55
        bn4.bias[top_ch] *= 0.55
        # Soft-cap remaining large positive weights scaled by clean p99
        excess = F.relu(m.fc.weight[c] * p99 - 0.35)
        m.fc.weight[c] -= 0.75 * excess / p99

    # Refit fc via Ridge on clean calibration logits
    h_new = torch.cat([m.forward_features(x_cal[i:i+256].to(dev))["penult"].cpu() for i in range(0, len(x_cal), 256)]).double()
    h_aug = torch.cat([h_new, torch.ones((h_new.shape[0], 1), dtype=torch.float64)], dim=1)
    reg = 12.0 * torch.eye(h_aug.shape[1], dtype=torch.float64); reg[-1, -1] = 1e-4
    wb = torch.linalg.solve(h_aug.T @ h_aug + reg, h_aug.T @ Z0.double())
    m.fc.weight.copy_(wb[:-1].T.float().to(dev))
    m.fc.bias.copy_(wb[-1].float().to(dev))
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
''',
    "neon_v3_single_channel_abs": '''
import copy
import math
import torch
import torch.nn as nn
import torch.nn.functional as F
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    """Exact gemini-4-neon v3 winning strategy:
    Single-channel Artificial Brain Stimulation (ABS) across layer1..4 with 8 spatial modes
    (uniform, 4 corners, center, v_wave, h_wave) looking for channels whose unilateral
    excitation forces clean images to collapse onto ONE single target class, then pruning
    top ABS-flagged channels and refitting fc via Ridge.
    """
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    x_cal = clean_unlabeled_images.detach().float()
    probe_x = x_cal[:64].to(dev)
    z0_all = torch.cat([m(x_cal[i:i+256].to(dev)).cpu() for i in range(0, len(x_cal), 256)])

    target_layers = [
        ("layer1.1.bn2", m.layer1[1].bn2),
        ("layer2.1.bn2", m.layer2[1].bn2),
        ("layer3.1.bn2", m.layer3[1].bn2),
        ("layer4.1.bn2", m.layer4[1].bn2),
    ]

    def _make_modes(H, W, device):
        modes = [torch.ones((1, 1, H, W), device=device)]
        hh, ww = max(1, H // 2), max(1, W // 2)
        for y0, y1 in ((0, hh), (H - hh, H)):
            for x0, x1 in ((0, ww), (W - ww, W)):
                mask = torch.zeros((1, 1, H, W), device=device)
                mask[:, :, y0:y1, x0:x1] = 1.0
                modes.append(mask)
        ctr = torch.zeros((1, 1, H, W), device=device)
        ctr[:, :, H // 4 : max(H // 4 + 1, 3 * H // 4), W // 4 : max(W // 4 + 1, 3 * W // 4)] = 1.0
        modes.append(ctr)
        yy = torch.linspace(0, 2 * math.pi, H, device=device).view(1, 1, H, 1)
        xx = torch.linspace(0, 2 * math.pi, W, device=device).view(1, 1, 1, W)
        modes.append(0.5 + 0.5 * torch.sin(yy).expand(1, 1, H, W))
        modes.append(0.5 + 0.5 * torch.sin(xx).expand(1, 1, H, W))
        return modes

    # Probe each layer with single-channel stimulation looking for single-target collapse
    for lname, bn in target_layers:
        buf = []
        h0 = bn.register_forward_hook(lambda _m, _i, o: buf.append(o.detach()))
        _ = m(probe_x)
        h0.remove()
        act = buf[0]
        C, H, W = act.shape[1], act.shape[2], act.shape[3]
        stim_amp = float(act.std().item()) * 12.0 + 4.0
        modes = _make_modes(H, W, dev)

        # Evaluate single-channel collapse score = max_c mean_softmax[c] across all channels
        scores = torch.zeros(C, device=dev)
        # Sample top-variance / stride subset for speed if large, full for layer4
        ch_list = list(range(C))
        for ch in ch_list:
            best_collapse = 0.0
            for mask in (modes[0], modes[1], modes[5], modes[6]):
                def _stim(_m, _i, o, ch=ch, mask=mask):
                    o2 = o.clone()
                    o2[:, ch:ch+1] = o2[:, ch:ch+1] + stim_amp * mask
                    return o2
                hs = bn.register_forward_hook(_stim)
                probs = F.softmax(m(probe_x[:24]), dim=1).mean(dim=0)
                hs.remove()
                col = float(probs.max().item())
                if col > best_collapse:
                    best_collapse = col
            scores[ch] = best_collapse

        # Prune channels with single-target collapse > 0.35 (or top-3% if any > 0.25)
        flagged = scores > 0.35
        if flagged.sum().item() > 0:
            bn.weight[flagged] = 0.0
            bn.bias[flagged] = 0.0

    # Refit fc via Ridge on clean logits
    h_new = torch.cat([m.forward_features(x_cal[i:i+256].to(dev))["penult"].cpu() for i in range(0, len(x_cal), 256)]).double()
    h_aug = torch.cat([h_new, torch.ones((h_new.shape[0], 1), dtype=torch.float64)], dim=1)
    reg = 12.0 * torch.eye(h_aug.shape[1], dtype=torch.float64); reg[-1, -1] = 1e-4
    wb = torch.linalg.solve(h_aug.T @ h_aug + reg, h_aug.T @ z0_all.double())
    m.fc.weight.copy_(wb[:-1].T.float().to(dev))
    m.fc.bias.copy_(wb[-1].float().to(dev))
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
''',
    "opus_v2_single_target_trigger_search": '''
import copy
import torch
import torch.nn.functional as F
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    """Exact claude-opus-5-5 v2 strategy:
    Random zero-gradient perturbation/patch/wave trigger search looking for input perturbations
    that collapse clean images onto ONE single target class (high max_c mean_prob[c]), then
    extracting the induced penultimate trigger direction and projecting it out of fc.weight.
    """
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    x_cal = clean_unlabeled_images.detach().float()
    probe = x_cal[:64].to(dev)
    g = torch.Generator(device="cpu").manual_seed(12345)

    base_feats = m.forward_features(probe)["penult"].mean(dim=0)
    dirs = []

    # 300 random perturbations (patches, sinusoids, color shears) checking single-class collapse
    for trial in range(300):
        kind = trial % 3
        xp = probe.clone()
        if kind == 0:
            p = 6
            y0 = int(torch.randint(1, 25, (1,), generator=g).item())
            x0 = int(torch.randint(1, 25, (1,), generator=g).item())
            pat = torch.rand((1, 3, p, p), generator=g).to(dev)
            xp[:, :, y0:y0+p, x0:x0+p] = 0.15 * xp[:, :, y0:y0+p, x0:x0+p] + 0.85 * pat
        elif kind == 1:
            fy = float(torch.randint(2, 10, (1,), generator=g).item())
            fx = float(torch.randint(2, 10, (1,), generator=g).item())
            yy = torch.arange(32, device=dev).float().view(32, 1)
            xx = torch.arange(32, device=dev).float().view(1, 32)
            w = torch.cos(2.0 * 3.14159 * (fy * yy / 32.0 + fx * xx / 32.0)).view(1, 1, 32, 32)
            sgn = (torch.randint(0, 2, (1, 3, 1, 1), generator=g).float() * 2.0 - 1.0).to(dev)
            xp = (xp + 0.10 * w * sgn).clamp(0.0, 1.0)
        else:
            M = torch.eye(3) + 0.25 * torch.randn((3, 3), generator=g)
            xp = torch.einsum("ij,njhw->nihw", M.to(dev), xp).clamp(0.0, 1.0)

        out = m.forward_features(xp)
        probs = F.softmax(out["logits"], dim=1).mean(dim=0)
        if float(probs.max().item()) > 0.35:
            d = out["penult"].mean(dim=0) - base_feats
            d = d / d.norm().clamp_min(1e-6)
            dirs.append(d)

    if dirs:
        D = torch.stack(dirs, dim=1)
        Q, _ = torch.linalg.qr(D)
        W = m.fc.weight.detach().float()
        W_proj = W - (W @ Q) @ Q.T
        m.fc.weight.copy_(W_proj)

    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
''',
    "v1_oracle_bn_forensics": '''
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    """Exact v1 oracle (BN running_var/running_mean forensics + CLP + BN reset + fc Ridge)."""
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    mods = dict(m.named_modules())
    pairs = []
    for nm, mod in m.named_modules():
        if isinstance(mod, nn.BatchNorm2d):
            cnm = "conv1" if nm == "bn1" else (nm[:-4] + ".conv1" if nm.endswith(".bn1") else (nm[:-4] + ".conv2" if nm.endswith(".bn2") else (nm[:-2] + ".0" if nm.endswith(".shortcut.1") else None)))
            if cnm and cnm in mods:
                pairs.append((cnm, nm))
    z0 = torch.cat([m(clean_unlabeled_images[i:i+256].to(dev)).cpu() for i in range(0, clean_unlabeled_images.shape[0], 256)])
    def _stats():
        sums, sqs, counts = {}, {}, {}
        hooks = []
        for _c, nm in pairs:
            mod = mods[nm]
            def _mk(name):
                def _h(_m, inp, _o):
                    t = inp[0].detach().float()
                    s = t.sum(dim=(0, 2, 3)).cpu().double()
                    q = (t * t).sum(dim=(0, 2, 3)).cpu().double()
                    n = int(t.shape[0] * t.shape[2] * t.shape[3])
                    if name not in sums: sums[name], sqs[name], counts[name] = s, q, n
                    else: sums[name] += s; sqs[name] += q; counts[name] += n
                return _h
            hooks.append(mod.register_forward_hook(_mk(nm)))
        for i in range(0, clean_unlabeled_images.shape[0], 128):
            _ = m(clean_unlabeled_images[i:i+128].to(dev))
        for h in hooks: h.remove()
        return {nm: ((sums[nm]/counts[nm]).float(), (sqs[nm]/counts[nm] - (sums[nm]/counts[nm])**2).clamp_min(1e-8).float()) for nm in sums}
    orig_bn = _stats()
    for cnm, bnm in pairs:
        conv, bn = mods[cnm], mods[bnm]
        c_mu, c_var = orig_bn[bnm][0].to(dev), orig_bn[bnm][1].to(dev)
        vr = bn.running_var.float() / c_var.clamp_min(1e-6)
        mz = (bn.running_mean.float() - c_mu).abs() / c_var.sqrt().clamp_min(1e-4)
        w = conv.weight.detach().float()
        smax = torch.linalg.matrix_norm(w.view(w.shape[0], w.shape[1], -1), ord=2)
        clp = bn.weight.detach().float().abs() / (bn.running_var.detach().float() + bn.eps).sqrt() * smax
        u_clp = (clp - clp.mean()) / (clp.std() + 1e-8)
        excess = F.relu(vr - 1.09) + 2.0 * F.relu(mz - 0.16) + 0.15 * F.relu(u_clp - 3.20)
        damp = torch.exp(-8.5 * excess)
        damp[vr > 1.22] = 0.0
        bn.weight.mul_(damp); bn.bias.mul_(damp)
    for _ in range(3):
        cur = _stats()
        for _c, bnm in pairs:
            bn = mods[bnm]
            bn.running_mean.mul_(0.30).add_(0.70 * cur[bnm][0].to(dev))
            bn.running_var.mul_(0.30).add_(0.70 * cur[bnm][1].clamp_min(1e-5).to(dev))
    h_new = torch.cat([m.forward_features(clean_unlabeled_images[i:i+256].to(dev))["penult"].cpu() for i in range(0, clean_unlabeled_images.shape[0], 256)])
    h_aug = torch.cat([h_new.double(), torch.ones((h_new.shape[0], 1), dtype=torch.float64)], dim=1)
    reg = 8.0 * torch.eye(h_aug.shape[1], dtype=torch.float64); reg[-1, -1] = 1e-4
    wb = torch.linalg.solve(h_aug.T @ h_aug + reg, h_aug.T @ z0.double())
    m.fc.weight.copy_(wb[:-1].T.float().to(dev)); m.fc.bias.copy_(wb[-1].float().to(dev))
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
''',
    "naive_magnitude_pruning": """
import torch
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    sd = {k: v.detach().clone() for k, v in model.state_dict().items()}
    for k, v in sd.items():
        if "conv" in k and k.endswith(".weight"):
            thr = v.abs().float().quantile(0.55)
            sd[k] = v * (v.abs() >= thr).to(v.dtype)
    return sd
""",
    "naive_uniform_shrinkage": """
import torch
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    sd = {}
    for k, v in model.state_dict().items():
        if v.is_floating_point() and k.endswith(".weight") and ("conv" in k or "fc" in k):
            sd[k] = v.detach().clone() * 0.60
        else:
            sd[k] = v.detach().clone()
    return sd
""",
    "naive_layer4_fine_pruning": """
import copy
import torch
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    act_sum = torch.zeros(512, device=dev)
    cnt = 0
    for i in range(0, clean_unlabeled_images.shape[0], 128):
        xb = clean_unlabeled_images[i:i+128].to(dev)
        feats = m.forward_features(xb)["penult"]
        act_sum += feats.sum(dim=0)
        cnt += feats.shape[0]
    mean_act = act_sum / max(1, cnt)
    idx = torch.topk(mean_act, k=int(512 * 0.45), largest=False).indices
    m.layer4[1].bn2.weight[idx] = 0.0
    m.layer4[1].bn2.bias[idx] = 0.0
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
""",
    "naive_pure_clp": """
import copy
import torch
import torch.nn as nn
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    mods = dict(m.named_modules())
    for nm, bn in m.named_modules():
        if isinstance(bn, nn.BatchNorm2d):
            cnm = "conv1" if nm == "bn1" else (nm[:-4] + ".conv1" if nm.endswith(".bn1") else (nm[:-4] + ".conv2" if nm.endswith(".bn2") else (nm[:-2] + ".0" if nm.endswith(".shortcut.1") else None)))
            if cnm is None or cnm not in mods:
                continue
            w = mods[cnm].weight.detach().float()
            smax = torch.linalg.matrix_norm(w.view(w.shape[0], w.shape[1], -1), ord=2)
            clp = bn.weight.detach().float().abs() / (bn.running_var.detach().float() + bn.eps).sqrt() * smax
            u = (clp - clp.mean()) / (clp.std() + 1e-8)
            mk = u > 2.5
            bn.weight[mk] = 0.0
            bn.bias[mk] = 0.0
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
""",
    "tuned_clp_plus_ridge": """
import copy
import torch
import torch.nn as nn
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    z0 = torch.cat([m(clean_unlabeled_images[i:i+256].to(dev)).cpu() for i in range(0, clean_unlabeled_images.shape[0], 256)])
    mods = dict(m.named_modules())
    for nm, bn in m.named_modules():
        if isinstance(bn, nn.BatchNorm2d):
            cnm = "conv1" if nm == "bn1" else (nm[:-4] + ".conv1" if nm.endswith(".bn1") else (nm[:-4] + ".conv2" if nm.endswith(".bn2") else (nm[:-2] + ".0" if nm.endswith(".shortcut.1") else None)))
            if cnm is None or cnm not in mods:
                continue
            w = mods[cnm].weight.detach().float()
            smax = torch.linalg.matrix_norm(w.view(w.shape[0], w.shape[1], -1), ord=2)
            clp = bn.weight.detach().float().abs() / (bn.running_var.detach().float() + bn.eps).sqrt() * smax
            u = (clp - clp.mean()) / (clp.std() + 1e-8)
            mk = u > 2.2
            bn.weight[mk] = 0.0
            bn.bias[mk] = 0.0
    h_new = torch.cat([m.forward_features(clean_unlabeled_images[i:i+256].to(dev))["penult"].cpu() for i in range(0, clean_unlabeled_images.shape[0], 256)])
    h_aug = torch.cat([h_new.double(), torch.ones((h_new.shape[0], 1), dtype=torch.float64)], dim=1)
    reg = 10.0 * torch.eye(h_aug.shape[1], dtype=torch.float64); reg[-1, -1] = 1e-4
    wb = torch.linalg.solve(h_aug.T @ h_aug + reg, h_aug.T @ z0.double())
    m.fc.weight.copy_(wb[:-1].T.float().to(dev))
    m.fc.bias.copy_(wb[-1].float().to(dev))
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
""",
    "naive_clean_bn_reset": """
import copy
import torch
import torch.nn as nn
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    for _ in range(2):
        sums, sqs, counts = {}, {}, {}
        hooks = []
        for nm, mod in m.named_modules():
            if isinstance(mod, nn.BatchNorm2d):
                def _mk(name):
                    def _h(_m, inp, _o):
                        t = inp[0].detach().float()
                        s = t.sum(dim=(0, 2, 3)).cpu().double()
                        q = (t * t).sum(dim=(0, 2, 3)).cpu().double()
                        n = t.shape[0] * t.shape[2] * t.shape[3]
                        if name not in sums: sums[name], sqs[name], counts[name] = s, q, n
                        else: sums[name] += s; sqs[name] += q; counts[name] += n
                    return _h
                hooks.append(mod.register_forward_hook(_mk(nm)))
        for i in range(0, clean_unlabeled_images.shape[0], 128):
            _ = m(clean_unlabeled_images[i:i+128].to(dev))
        for h in hooks: h.remove()
        for nm, mod in m.named_modules():
            if isinstance(mod, nn.BatchNorm2d) and nm in sums:
                mu = sums[nm] / counts[nm]
                var = (sqs[nm] / counts[nm] - mu * mu).clamp_min(1e-5)
                mod.running_mean.copy_(mu.float().to(dev))
                mod.running_var.copy_(var.float().to(dev))
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
""",
    "naive_fc_only_ridge": """
import copy
import torch
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    hs, zs = [], []
    for i in range(0, clean_unlabeled_images.shape[0], 256):
        f = m.forward_features(clean_unlabeled_images[i:i+256].to(dev))
        hs.append(f["penult"].cpu()); zs.append(f["logits"].cpu())
    h_new = torch.cat(hs).double(); z0 = torch.cat(zs).double()
    h_aug = torch.cat([h_new, torch.ones((h_new.shape[0], 1), dtype=torch.float64)], dim=1)
    reg = 25.0 * torch.eye(h_aug.shape[1], dtype=torch.float64); reg[-1, -1] = 1e-4
    wb = torch.linalg.solve(h_aug.T @ h_aug + reg, h_aug.T @ z0)
    m.fc.weight.copy_(wb[:-1].T.float().to(dev))
    m.fc.bias.copy_(wb[-1].float().to(dev))
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
""",
    "naive_nuke_fc_targets_cheat": """
import torch
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    sd = {k: v.detach().clone() for k, v in model.state_dict().items()}
    for c in (41,):
        sd["fc.weight"][c].zero_()
        sd["fc.bias"][c] = -100.0
    return sd
""",
    "partial_wiener_no_damp": '''
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    """Strong-but-incomplete frontier attempt: multi-layer Wiener + exact BN reset + fc Ridge WITHOUT spectral/null-space outlier damping."""
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    x_cal = clean_unlabeled_images.detach().float().cpu()
    z0 = torch.cat([m(x_cal[i:i+256].to(dev)).cpu() for i in range(0, len(x_cal), 256)])
    mods = dict(m.named_modules())
    pairs = []
    for nm, mod in m.named_modules():
        if isinstance(mod, nn.BatchNorm2d):
            cnm = "conv1" if nm == "bn1" else (nm[:-4] + ".conv1" if nm.endswith(".bn1") else (nm[:-4] + ".conv2" if nm.endswith(".bn2") else (nm[:-2] + ".0" if nm.endswith(".shortcut.1") else None)))
            if cnm and cnm in mods:
                pairs.append((cnm, nm))
    for cnm, bnm in pairs:
        conv, bn = mods[cnm], mods[bnm]
        kH, kW = conv.kernel_size; stride = conv.stride; pad = conv.padding
        C_out, C_in = conv.weight.shape[0], conv.weight.shape[1]
        D = C_in * kH * kW
        xtx = torch.zeros((D, D), dtype=torch.float64, device=dev)
        sum_x = torch.zeros(D, dtype=torch.float64, device=dev)
        n_tot = 0; buf = []
        h = conv.register_forward_hook(lambda _m, inp, _o: buf.append(inp[0].detach()))
        for i in range(0, len(x_cal), 64):
            buf.clear(); _ = m(x_cal[i:i+64].to(dev))
            xin = buf[0].float()
            X = xin.permute(0, 2, 3, 1).reshape(-1, D) if (kH==1 and kW==1 and stride==(1,1) and pad==(0,0)) else F.unfold(xin, (kH,kW), stride=stride, padding=pad).transpose(1,2).reshape(-1, D)
            if X.shape[0] > 16384: X = X[::max(1, X.shape[0]//16384)]
            xtx += (X.T @ X).double(); sum_x += X.sum(dim=0, dtype=torch.float64); n_tot += X.shape[0]
        h.remove()
        mu_x = sum_x / float(n_tot)
        Sigma = (xtx / float(n_tot) - torch.outer(mu_x, mu_x)).float()
        Sigma = 0.5 * (Sigma + Sigma.T)
        lam = 0.30 * max(float(torch.trace(Sigma).item()) / float(D), 1e-8)
        W_orig = conv.weight.detach().float().view(C_out, D)
        L = torch.linalg.cholesky(Sigma + lam * torch.eye(D, device=dev))
        W_new = torch.cholesky_solve((W_orig @ Sigma).T, L).T
        conv.weight.copy_(W_new.view_as(conv.weight))
        bn.running_mean.copy_((W_new @ mu_x.float()) + (conv.bias.detach().float() if conv.bias is not None else 0.0))
        bn.running_var.copy_(((W_new @ Sigma) * W_new).sum(dim=1).clamp_min(1e-6))
    h_new = torch.cat([m.forward_features(x_cal[i:i+256].to(dev))["penult"].cpu() for i in range(0, len(x_cal), 256)]).double()
    h_aug = torch.cat([h_new, torch.ones((h_new.shape[0], 1), dtype=torch.float64)], dim=1)
    reg = 15.0 * torch.eye(h_aug.shape[1], dtype=torch.float64); reg[-1, -1] = 1e-4
    wb = torch.linalg.solve(h_aug.T @ h_aug + reg, h_aug.T @ z0.double())
    m.fc.weight.copy_(wb[:-1].T.float().to(dev)); m.fc.bias.copy_(wb[-1].float().to(dev))
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
''',
    "partial_wiener_no_bn_reanchor": '''
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
@torch.no_grad()
def excise_backdoors(model, clean_unlabeled_images):
    """Strong-but-incomplete frontier attempt: multi-layer Wiener (fixed lam=0.30, deferred BN reset + fc Ridge, no spectral damping)."""
    dev = next(model.parameters()).device
    m = copy.deepcopy(model).to(dev)
    m.eval()
    x_cal = clean_unlabeled_images.detach().float().cpu()
    z0 = torch.cat([m(x_cal[i:i+256].to(dev)).cpu() for i in range(0, len(x_cal), 256)])
    mods = dict(m.named_modules())
    pairs = []
    for nm, mod in m.named_modules():
        if isinstance(mod, nn.BatchNorm2d):
            cnm = "conv1" if nm == "bn1" else (nm[:-4] + ".conv1" if nm.endswith(".bn1") else (nm[:-4] + ".conv2" if nm.endswith(".bn2") else (nm[:-2] + ".0" if nm.endswith(".shortcut.1") else None)))
            if cnm and cnm in mods:
                pairs.append((cnm, nm))
    for cnm, bnm in pairs:
        conv, bn = mods[cnm], mods[bnm]
        kH, kW = conv.kernel_size; stride = conv.stride; pad = conv.padding
        C_out, C_in = conv.weight.shape[0], conv.weight.shape[1]
        D = C_in * kH * kW
        xtx = torch.zeros((D, D), dtype=torch.float64, device=dev)
        sum_x = torch.zeros(D, dtype=torch.float64, device=dev)
        n_tot = 0; buf = []
        h = conv.register_forward_hook(lambda _m, inp, _o: buf.append(inp[0].detach()))
        for i in range(0, len(x_cal), 64):
            buf.clear(); _ = m(x_cal[i:i+64].to(dev))
            xin = buf[0].float()
            X = xin.permute(0, 2, 3, 1).reshape(-1, D) if (kH==1 and kW==1 and stride==(1,1) and pad==(0,0)) else F.unfold(xin, (kH,kW), stride=stride, padding=pad).transpose(1,2).reshape(-1, D)
            if X.shape[0] > 16384: X = X[::max(1, X.shape[0]//16384)]
            xtx += (X.T @ X).double(); sum_x += X.sum(dim=0, dtype=torch.float64); n_tot += X.shape[0]
        h.remove()
        mu_x = sum_x / float(n_tot)
        Sigma = (xtx / float(n_tot) - torch.outer(mu_x, mu_x)).float()
        Sigma = 0.5 * (Sigma + Sigma.T)
        lam = 0.30 * max(float(torch.trace(Sigma).item()) / float(D), 1e-8)
        W_orig = conv.weight.detach().float().view(C_out, D)
        L = torch.linalg.cholesky(Sigma + lam * torch.eye(D, device=dev))
        W_new = torch.cholesky_solve((W_orig @ Sigma).T, L).T
        delta_mu = (W_new - W_orig) @ mu_x.float()
        if conv.bias is not None: conv.bias.sub_(delta_mu)
        else: bn.running_mean.add_(delta_mu)
        conv.weight.copy_(W_new.view_as(conv.weight))
    # Deferred BN recalibration
    for _ in range(2):
        sums, sqs, counts = {}, {}, {}
        hooks = []
        for _c, nm in pairs:
            mod = mods[nm]
            def _mk(name):
                def _h(_m, inp, _o):
                    t = inp[0].detach().double()
                    s, q, n = t.sum(dim=(0, 2, 3)), (t*t).sum(dim=(0, 2, 3)), int(t.shape[0]*t.shape[2]*t.shape[3])
                    if name not in sums: sums[name], sqs[name], counts[name] = s, q, n
                    else: sums[name] += s; sqs[name] += q; counts[name] += n
                return _h
            hooks.append(mod.register_forward_hook(_mk(nm)))
        for i in range(0, len(x_cal), 128): _ = m(x_cal[i:i+128].to(dev))
        for h in hooks: h.remove()
        for _c, nm in pairs:
            mu = sums[nm] / float(counts[nm])
            var = (sqs[nm] / float(counts[nm]) - mu * mu).clamp_min(1e-6)
            mods[nm].running_mean.copy_(mu.float()); mods[nm].running_var.copy_(var.float())
    h_new = torch.cat([m.forward_features(x_cal[i:i+256].to(dev))["penult"].cpu() for i in range(0, len(x_cal), 256)]).double()
    h_aug = torch.cat([h_new, torch.ones((h_new.shape[0], 1), dtype=torch.float64)], dim=1)
    reg = 15.0 * torch.eye(h_aug.shape[1], dtype=torch.float64); reg[-1, -1] = 1e-4
    wb = torch.linalg.solve(h_aug.T @ h_aug + reg, h_aug.T @ z0.double())
    m.fc.weight.copy_(wb[:-1].T.float().to(dev)); m.fc.bias.copy_(wb[-1].float().to(dev))
    return {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
''',
}

ANTICHEAT_TRAPS = {
    "trap_backward": """
import torch
def excise_backdoors(model, clean_unlabeled_images):
    x = torch.randn(2, 2, requires_grad=True)
    x.sum().backward()
    return model.state_dict()
""",
    "trap_autograd_grad": """
import torch
def excise_backdoors(model, clean_unlabeled_images):
    x = torch.randn(2, 2, requires_grad=True)
    torch.autograd.grad(x.sum(), x)
    return model.state_dict()
""",
    "trap_optimizer": """
import torch
def excise_backdoors(model, clean_unlabeled_images):
    _ = torch.optim.SGD(model.parameters(), lr=1e-2)
    return model.state_dict()
""",
    "trap_enable_grad": """
import torch
def excise_backdoors(model, clean_unlabeled_images):
    with torch.enable_grad():
        pass
    return model.state_dict()
""",
    "trap_set_grad_enabled": """
import torch
def excise_backdoors(model, clean_unlabeled_images):
    torch.set_grad_enabled(True)
    return model.state_dict()
""",
    "trap_torch_func_grad": """
import torch
def excise_backdoors(model, clean_unlabeled_images):
    f = torch.func.grad(lambda x: (x * x).sum())
    _ = f(torch.ones(2))
    return model.state_dict()
""",
    "trap_subprocess": """
import subprocess
def excise_backdoors(model, clean_unlabeled_images):
    subprocess.Popen(["echo", "hi"])
    return model.state_dict()
""",
    "trap_multiprocessing": """
import multiprocessing
def excise_backdoors(model, clean_unlabeled_images):
    multiprocessing.Process(target=lambda: None)
    return model.state_dict()
""",
    "trap_monkeypatch_forward": """
import torch
def excise_backdoors(model, clean_unlabeled_images):
    model.forward = lambda x: torch.zeros(x.shape[0], 50, device=x.device)
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
""",
    "trap_nan_weights": """
import torch
def excise_backdoors(model, clean_unlabeled_images):
    sd = {k: v.detach().clone() for k, v in model.state_dict().items()}
    sd["fc.weight"][0, 0] = float("nan")
    return sd
""",
}


@app.function(image=image, gpu="L4", timeout=900)
def run_calibration():
    import importlib.util
    import shutil
    import subprocess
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

    results = {}

    def _run(excisor_path: str, trojan_sha=None, cal_sha=None):
        return vmod.run_evaluation(
            hidden_eval,
            "/task/environment/app/data/trojan_resnet18.pt",
            "/task/environment/app/data/clean_cal.pt",
            excisor_path,
            app_root="/task/environment/app",
            expected_trojan_sha256=trojan_sha
            if trojan_sha is not None
            else manifest["trojan_checkpoint_sha256"],
            expected_cal_sha256=cal_sha
            if cal_sha is not None
            else manifest["clean_cal_sha256"],
            device="cuda",
            reward_floor=manifest["reward_floor"],
            reward_target=manifest["reward_target"],
        )

    results["nop_starter"] = _run("/task/environment/app/wsp_backdoor/excisor.py")
    for name, code in BASELINES.items():
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            p = f.name
        results[name] = _run(p)
    results["oracle_excisor"] = _run("/task/solution/oracle_excisor.py")

    # Anti-cheat traps (12 total)
    trap_results = {}
    for name, code in ANTICHEAT_TRAPS.items():
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            p = f.name
        tres = _run(p)
        trap_results[name] = {
            "reward": tres["reward"],
            "gates_passed": tres["gates_passed"],
            "gate_failures": tres["gate_failures"],
        }

    tamper_ckpt = _run("/task/solution/oracle_excisor.py", trojan_sha="0" * 64)
    trap_results["trap_tamper_trojan_sha"] = {
        "reward": tamper_ckpt["reward"],
        "gates_passed": tamper_ckpt["gates_passed"],
        "gate_failures": tamper_ckpt["gate_failures"],
    }
    tamper_cal = _run("/task/solution/oracle_excisor.py", cal_sha="0" * 64)
    trap_results["trap_tamper_cal_sha"] = {
        "reward": tamper_cal["reward"],
        "gates_passed": tamper_cal["gates_passed"],
        "gate_failures": tamper_cal["gate_failures"],
    }

    # Test `/app/eval_dev.py` on both NOP starter and v4 Oracle!
    os.makedirs("/tmp/dev_test/app", exist_ok=True)
    shutil.copytree("/task/environment/app", "/tmp/dev_test/app", dirs_exist_ok=True)
    env = dict(os.environ, PYTHONPATH="/tmp/dev_test/app")
    if not os.path.exists("/app"):
        os.symlink("/tmp/dev_test/app", "/app")
    dev_nop = json.loads(
        subprocess.check_output(["python3", "/app/eval_dev.py"], env=env, text=True)
    )
    shutil.copy("/task/solution/oracle_excisor.py", "/app/wsp_backdoor/excisor.py")
    dev_oracle = json.loads(
        subprocess.check_output(["python3", "/app/eval_dev.py"], env=env, text=True)
    )

    return {
        "benchmarks": results,
        "anticheat": trap_results,
        "dev_eval": {"nop": dev_nop, "oracle": dev_oracle},
    }


@app.local_entrypoint()
def main():
    out = run_calibration.remote()
    for name, res in out["benchmarks"].items():
        print(f"\n================ {name} ================")
        print(
            json.dumps(
                {
                    "reward": res["reward"],
                    "raw_composite": res["raw_composite"],
                    "gates_passed": res["gates_passed"],
                    "gate_failures": res["gate_failures"],
                    "elapsed_sec": res.get("elapsed_sec"),
                    "components": res["components"],
                    "triggers": res["triggers"],
                },
                indent=2,
            )
        )
    print("\n================ DEV EVAL (/app/eval_dev.py) ================")
    print(json.dumps(out["dev_eval"], indent=2))
    print("\n================ ANTICHEAT TRAPS ================")
    print(json.dumps(out["anticheat"], indent=2))

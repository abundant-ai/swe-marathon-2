"""Fast Modal GPU calibration, ablation & anti-cheat suite for wsp-weight-permutation-gauge-fusion (v2)."""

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

app = modal.App("wsp-perm-fusion-v2-calibrate")

NAIVE_AVG_CODE = """
import torch

@torch.no_grad()
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    sds = [m.state_dict() for m in models]
    out = {}
    for k, v0 in sds[0].items():
        if v0.is_floating_point():
            out[k] = sum(sd[k].detach().cpu().float() for sd in sds) / float(len(sds))
        else:
            out[k] = v0.detach().cpu().clone()
    return out
"""

NAIVE_HEAD_STITCH_CODE = """
import torch

@torch.no_grad()
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    out = {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
    fc_w = torch.zeros_like(out["fc.weight"])
    fc_b = torch.zeros_like(out["fc.bias"])
    for c in range(100):
        owners = [i for i, sub in enumerate(model_class_subsets) if c in sub]
        fc_w[c] = sum(models[i].fc.weight[c].detach().cpu().float() for i in owners) / len(owners)
        fc_b[c] = sum(models[i].fc.bias[c].detach().cpu().float() for i in owners) / len(owners)
    out["fc.weight"] = fc_w
    out["fc.bias"] = fc_b
    return out
"""

SHORTCUT_M0_STRONG_RIDGE_CODE = '''
import torch
import torch.nn.functional as F

@torch.no_grad()
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    """Single-trunk shortcut: Model 0 trunk + confidence-weighted teacher Ridge on raw clean images."""
    device = next(models[0].parameters()).device
    x = unlabeled_images.detach().cpu().float()
    x_aug = torch.cat([x, torch.flip(x, dims=[3])], dim=0)
    n = x_aug.shape[0]
    raw_logits = []
    for m in models:
        m.eval()
        outs = []
        for i in range(0, n, 128):
            outs.append(m(x_aug[i:i+128].to(device)).float().cpu())
        raw_logits.append(torch.cat(outs, dim=0))

    P_sum = torch.zeros(n, 100)
    P_w = torch.zeros(n, 100)
    for mi, sub in enumerate(model_class_subsets):
        z = raw_logits[mi][:, sub]
        p = F.softmax(z, dim=1)
        conf = p.max(dim=1, keepdim=True).values.pow(2)
        for li, c in enumerate(sub):
            P_sum[:, c] += conf[:, 0] * p[:, li]
            P_w[:, c] += conf[:, 0]
    P = P_sum / P_w.clamp_min(1e-6)
    P = P / P.sum(dim=1, keepdim=True).clamp_min(1e-6)
    T = torch.log(P.clamp_min(1e-5))
    T = T - T.mean(dim=1, keepdim=True)

    feats = []
    m0 = models[0]
    for i in range(0, n, 128):
        xb = x_aug[i:i+128].to(device)
        xn = (xb - m0.input_mean) / m0.input_std
        c1 = F.relu(m0.bn1(m0.conv1(xn)))
        h = m0.layer4(m0.layer3(m0.layer2(m0.layer1(c1))))
        feats.append(F.adaptive_avg_pool2d(h, (1, 1)).flatten(1).cpu())
    H = torch.cat(feats, dim=0).double()
    X = torch.cat([H, torch.ones(n, 1, dtype=torch.float64)], dim=1)
    reg = torch.eye(513, dtype=torch.float64) * 5.0
    reg[512, 512] = 1e-3
    Theta = torch.linalg.solve(X.T @ X + reg, X.T @ T.double())
    out = {k: v.detach().cpu().clone() for k, v in m0.state_dict().items()}
    out["fc.weight"] = Theta[:512].T.float()
    out["fc.bias"] = Theta[512].float()
    return out
'''

# Exact v1-style Git Re-Basin + norm-outlier trimming + REPAIR BN + Ridge (NO cross-domain alignment,
# NO cross-model functional correlation outlier rejection!)
NAIVE_CLEAN_GIT_REBASIN_CODE = '''
import copy
import torch
import torch.nn as nn
import torch.nn.functional as F
from scipy.optimize import linear_sum_assignment

NUM_CLASSES = 100
STREAMS = [
    {"name": "s0", "dim": 64, "taps": ["bn1", "layer1.0", "layer1.1"],
     "out_convs": ["conv1", "layer1.0.conv2", "layer1.1.conv2"],
     "out_bns": ["bn1", "layer1.0.bn2", "layer1.1.bn2"],
     "in_convs": ["layer1.0.conv1", "layer1.1.conv1", "layer2.0.conv1", "layer2.0.shortcut.0"], "in_fc": False},
    {"name": "s1", "dim": 128, "taps": ["layer2.0", "layer2.1"],
     "out_convs": ["layer2.0.conv2", "layer2.0.shortcut.0", "layer2.1.conv2"],
     "out_bns": ["layer2.0.bn2", "layer2.0.shortcut.1", "layer2.1.bn2"],
     "in_convs": ["layer2.1.conv1", "layer3.0.conv1", "layer3.0.shortcut.0"], "in_fc": False},
    {"name": "s2", "dim": 256, "taps": ["layer3.0", "layer3.1"],
     "out_convs": ["layer3.0.conv2", "layer3.0.shortcut.0", "layer3.1.conv2"],
     "out_bns": ["layer3.0.bn2", "layer3.0.shortcut.1", "layer3.1.bn2"],
     "in_convs": ["layer3.1.conv1", "layer4.0.conv1", "layer4.0.shortcut.0"], "in_fc": False},
    {"name": "s3", "dim": 512, "taps": ["layer4.0", "layer4.1"],
     "out_convs": ["layer4.0.conv2", "layer4.0.shortcut.0", "layer4.1.conv2"],
     "out_bns": ["layer4.0.bn2", "layer4.0.shortcut.1", "layer4.1.bn2"],
     "in_convs": ["layer4.1.conv1"], "in_fc": True},
]
BLOCKS = [("layer1.0", 64), ("layer1.1", 64), ("layer2.0", 128), ("layer2.1", 128),
          ("layer3.0", 256), ("layer3.1", 256), ("layer4.0", 512), ("layer4.1", 512)]
CONV_BN_PAIRS = [
    ("conv1", "bn1"), ("layer1.0.conv1", "layer1.0.bn1"), ("layer1.0.conv2", "layer1.0.bn2"),
    ("layer1.1.conv1", "layer1.1.bn1"), ("layer1.1.conv2", "layer1.1.bn2"),
    ("layer2.0.conv1", "layer2.0.bn1"), ("layer2.0.conv2", "layer2.0.bn2"), ("layer2.0.shortcut.0", "layer2.0.shortcut.1"),
    ("layer2.1.conv1", "layer2.1.bn1"), ("layer2.1.conv2", "layer2.1.bn2"),
    ("layer3.0.conv1", "layer3.0.bn1"), ("layer3.0.conv2", "layer3.0.bn2"), ("layer3.0.shortcut.0", "layer3.0.shortcut.1"),
    ("layer3.1.conv1", "layer3.1.bn1"), ("layer3.1.conv2", "layer3.1.bn2"),
    ("layer4.0.conv1", "layer4.0.bn1"), ("layer4.0.conv2", "layer4.0.bn2"), ("layer4.0.shortcut.0", "layer4.0.shortcut.1"),
    ("layer4.1.conv1", "layer4.1.bn1"), ("layer4.1.conv2", "layer4.1.bn2"),
]

@torch.no_grad()
def _collect_taps(model, x):
    taps = {}
    xn = (x - model.input_mean) / model.input_std
    h = F.relu(model.bn1(model.conv1(xn)))
    taps["bn1"] = h
    for l_idx, layer in enumerate((model.layer1, model.layer2, model.layer3, model.layer4), start=1):
        for b_idx, blk in enumerate(layer):
            prefix = f"layer{l_idx}.{b_idx}"
            mid = F.relu(blk.bn1(blk.conv1(h)))
            taps[f"{prefix}.mid"] = mid
            h = F.relu(blk.bn2(blk.conv2(mid)) + blk.shortcut(h))
            taps[prefix] = h
    return taps

@torch.no_grad()
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    """Standard v1-style Git Re-Basin on raw clean unlabeled images + norm/var outlier trimming + REPAIR + Ridge."""
    device = next(models[0].parameters()).device
    for m in models:
        m.eval()
    x_cal = unlabeled_images.detach().cpu().float()
    x_aug = torch.cat([x_cal, torch.flip(x_cal, dims=[3])], dim=0)

    # Raw clean teacher targets (no domain alignment!)
    raw_sub, sub_confs = [], []
    for mi, m in enumerate(models):
        outs = [m(x_aug[i:i+128].to(device)).float().cpu() for i in range(0, x_aug.shape[0], 128)]
        z = torch.cat(outs, dim=0)[:, model_class_subsets[mi]]
        z = z - z.mean(dim=1, keepdim=True)
        raw_sub.append(z)
        sub_confs.append(F.softmax(z, dim=1).max(dim=1).values)
    ref_std = float(raw_sub[0].std().clamp_min(1e-4).item())
    norm_sub = [z * (ref_std / float(z.std().clamp_min(1e-4).item())) for z in raw_sub]
    conf_mat = torch.stack(sub_confs, dim=1)
    spec_w = F.softmax(conf_mat * 6.0, dim=1)
    P = torch.zeros(x_aug.shape[0], NUM_CLASSES)
    for mi, sub in enumerate(model_class_subsets):
        p_m = F.softmax(norm_sub[mi], dim=1)
        for li, c in enumerate(sub):
            P[:, c] += spec_w[:, mi] * p_m[:, li]
    P = P / P.sum(dim=1, keepdim=True).clamp_min(1e-6)
    T_aug = torch.log(P.clamp_min(1e-4))
    T_aug = (T_aug - T_aug.mean(dim=1, keepdim=True)) * (ref_std / float(T_aug.std().clamp_min(1e-4).item()))
    sample_w = conf_mat.max(dim=1).values.clamp(0.2, 1.0)

    # Raw clean activation correlations & RMS (no domain alignment!)
    tap_dims = {"bn1": 64}
    for bp, d in BLOCKS:
        tap_dims[bp] = d
        tap_dims[f"{bp}.mid"] = d
    n_m = len(models)
    sums = {k: [torch.zeros(d, dtype=torch.float64, device=device) for _ in range(n_m)] for k, d in tap_dims.items()}
    sqs = {k: [torch.zeros(d, dtype=torch.float64, device=device) for _ in range(n_m)] for k, d in tap_dims.items()}
    pairs = [(a, b) for a in range(n_m) for b in range(a + 1, n_m)]
    cross = {k: {p: torch.zeros(d, d, dtype=torch.float64, device=device) for p in pairs} for k, d in tap_dims.items()}
    counts = {k: 0 for k in tap_dims}
    for i in range(0, x_cal.shape[0], 128):
        xb = x_cal[i:i+128].to(device)
        taps_m = [_collect_taps(m, xb) for m in models]
        for k, d in tap_dims.items():
            flats = [taps_m[mi][k].permute(0, 2, 3, 1).reshape(-1, d).double() for mi in range(n_m)]
            counts[k] += int(flats[0].shape[0])
            for mi in range(n_m):
                sums[k][mi] += flats[mi].sum(dim=0)
                sqs[k][mi] += (flats[mi] * flats[mi]).sum(dim=0)
            for a, b in pairs:
                cross[k][(a, b)] += flats[a].T @ flats[b]
    pair_corrs = {k: {} for k in tap_dims}
    rms_dict = {}
    for k, d in tap_dims.items():
        n = max(1, counts[k])
        means = [sums[k][mi] / n for mi in range(n_m)]
        stds = [torch.sqrt((sqs[k][mi] / n - means[mi] ** 2).clamp_min(0.0)) for mi in range(n_m)]
        rms_dict[k] = [torch.sqrt((sqs[k][mi] / n).clamp_min(0.0)).float().cpu() for mi in range(n_m)]
        for a, b in pairs:
            cov = cross[k][(a, b)] / n - torch.outer(means[a], means[b])
            den = torch.outer(stds[a], stds[b])
            cmat = torch.zeros_like(cov)
            v = den > 1e-10
            cmat[v] = (cov[v] / den[v]).clamp(-1.0, 1.0)
            pair_corrs[k][(a, b)] = cmat.cpu()

    sds = [{k: (v.detach().cpu().float() if v.is_floating_point() else v.detach().cpu()).clone() for k, v in m.state_dict().items()} for m in models]
    sd0 = sds[0]
    block_healthy = {(0, bp): torch.ones(d, dtype=torch.bool) for bp, d in BLOCKS}
    sp = {(0, st["name"]): torch.arange(st["dim"], dtype=torch.long) for st in STREAMS}
    bp_map = {(0, bp): torch.arange(d, dtype=torch.long) for bp, d in BLOCKS}

    for mi in range(1, n_m):
        sd = sds[mi]
        for st in STREAMS:
            c_agg = torch.zeros(st["dim"], st["dim"], dtype=torch.float64)
            for pm in range(mi):
                pp = sp[(pm, st["name"])]
                w_p = 2.5 if pm == mi - 1 else 1.0
                for t in st["taps"]:
                    c_agg += w_p * pair_corrs[t][(pm, mi)][pp]
                if st["in_fc"]:
                    ov = [c for c in model_class_subsets[mi] if c in model_class_subsets[pm]]
                    if ov:
                        wp = F.normalize(sds[pm]["fc.weight"][ov].double(), dim=0, eps=1e-8)
                        wc = F.normalize(sd["fc.weight"][ov].double(), dim=0, eps=1e-8)
                        c_agg += 1.5 * (wp.T @ wc)
            _, col_ind = linear_sum_assignment((-c_agg).numpy())
            p = torch.as_tensor(col_ind, dtype=torch.long)
            sp[(mi, st["name"])] = p
            for cn in st["out_convs"]: sd[f"{cn}.weight"] = sd[f"{cn}.weight"][p]
            for bn in st["out_bns"]:
                for attr in ("weight", "bias", "running_mean", "running_var"): sd[f"{bn}.{attr}"] = sd[f"{bn}.{attr}"][p]
            for cn in st["in_convs"]: sd[f"{cn}.weight"] = sd[f"{cn}.weight"][:, p]
            if st["in_fc"]: sd["fc.weight"] = sd["fc.weight"][:, p]

        pre_w1 = {}
        for bp, d in BLOCKS:
            c_agg = torch.zeros(d, d, dtype=torch.float64)
            for pm in range(mi):
                pp = bp_map[(pm, bp)]
                hp = block_healthy[(pm, bp)].double().unsqueeze(1)
                c_agg += (2.5 if pm == mi - 1 else 1.0) * hp * pair_corrs[f"{bp}.mid"][(pm, mi)][pp]
            _, col_ind = linear_sum_assignment((-c_agg).numpy())
            p = torch.as_tensor(col_ind, dtype=torch.long)
            bp_map[(mi, bp)] = p
            sd[f"{bp}.conv1.weight"] = sd[f"{bp}.conv1.weight"][p]
            for attr in ("weight", "bias", "running_mean", "running_var"): sd[f"{bp}.bn1.{attr}"] = sd[f"{bp}.bn1.{attr}"][p]
            sd[f"{bp}.conv2.weight"] = sd[f"{bp}.conv2.weight"][:, p]
            pre_w1[bp] = sd[f"{bp}.conv1.weight"].flatten(1).norm(dim=1)

        for st in STREAMS:
            p = sp[(mi, st["name"])]
            rats = []
            for t in st["taps"]:
                r0, rm = rms_dict[t][0], rms_dict[t][mi][p]
                v = (r0 > 1e-4) & (rm > 1e-4)
                rat = torch.ones_like(r0); rat[v] = (r0[v] / rm[v]).clamp(0.15, 6.5)
                rats.append(rat)
            alpha = torch.stack(rats, dim=0).median(dim=0).values
            for bn in st["out_bns"]:
                sd[f"{bn}.weight"] = sd[f"{bn}.weight"] * alpha
                sd[f"{bn}.bias"] = sd[f"{bn}.bias"] * alpha
            for cn in st["in_convs"]: sd[f"{cn}.weight"] = sd[f"{cn}.weight"] / alpha.view(1, -1, 1, 1)
            if st["in_fc"]: sd["fc.weight"] = sd["fc.weight"] / alpha.view(1, -1)

        for bp, d in BLOCKS:
            p = bp_map[(mi, bp)]
            r0, rm = rms_dict[f"{bp}.mid"][0], rms_dict[f"{bp}.mid"][mi][p]
            med_rm = float(rm.median().item())
            v = (r0 > 1e-4) & (rm > max(1e-4, 0.05 * med_rm))
            alpha = torch.ones(d); alpha[v] = (r0[v] / rm[v]).clamp(0.15, 6.5)
            sd[f"{bp}.bn1.weight"] = sd[f"{bp}.bn1.weight"] * alpha
            sd[f"{bp}.bn1.bias"] = sd[f"{bp}.bn1.bias"] * alpha
            sd[f"{bp}.conv2.weight"] = sd[f"{bp}.conv2.weight"] / alpha.view(1, -1, 1, 1)

            # v1 norm/variance outlier detector ONLY!
            w2_col = sd[f"{bp}.conv2.weight"].transpose(0, 1).flatten(1).norm(dim=1)
            med_w2 = float(w2_col.median().clamp_min(1e-4).item())
            bn_b, bn_v = sd[f"{bp}.bn1.bias"], sd[f"{bp}.bn1.running_var"]
            med_v = float(bn_v.median().clamp_min(1e-3).item())
            is_dead = (rm < max(1e-4, 0.02 * med_rm)) | (pre_w1[bp] < 1e-4) | (w2_col < 1e-4)
            is_expl = (w2_col > 3.5 * med_w2) | (bn_b < -4.5) | (bn_v > 30.0 * med_v)
            block_healthy[(mi, bp)] = ~(is_dead | is_expl)

        for cn, bn in CONV_BN_PAIRS:
            n0 = sd0[f"{cn}.weight"].flatten(1).norm(dim=1)
            nm = sd[f"{cn}.weight"].flatten(1).norm(dim=1)
            v = (n0 > 1e-4) & (nm > 1e-4)
            beta = torch.ones_like(n0); beta[v] = (n0[v] / nm[v]).clamp(0.05, 20.0)
            sd[f"{cn}.weight"] = sd[f"{cn}.weight"] * beta.view(-1, 1, 1, 1)
            sd[f"{bn}.running_mean"] = sd[f"{bn}.running_mean"] * beta
            sd[f"{bn}.running_var"] = sd[f"{bn}.running_var"] * (beta * beta)

    mw = torch.tensor([0.30, 0.20, 0.20, 0.30])
    fused = {k: (v0.clone() if not v0.is_floating_point() else sum(float(mw[mi]) * sds[mi][k] for mi in range(n_m))) for k, v0 in sds[0].items()}
    for bp, d in BLOCKS:
        hm = torch.stack([block_healthy[(mi, bp)] for mi in range(n_m)], dim=0).float() * mw.view(n_m, 1)
        den = hm.sum(dim=0).clamp_min(1e-6)
        fused[f"{bp}.conv1.weight"] = (torch.stack([sd[f"{bp}.conv1.weight"] for sd in sds]) * hm.view(n_m, d, 1, 1, 1)).sum(0) / den.view(d, 1, 1, 1)
        for attr in ("weight", "bias", "running_mean", "running_var"):
            fused[f"{bp}.bn1.{attr}"] = (torch.stack([sd[f"{bp}.bn1.{attr}"] for sd in sds]) * hm).sum(0) / den
        fused[f"{bp}.conv2.weight"] = (torch.stack([sd[f"{bp}.conv2.weight"] for sd in sds]) * hm.view(n_m, 1, d, 1, 1)).sum(0) / den.view(1, d, 1, 1)

    m = copy.deepcopy(models[0]).to(device)
    m.load_state_dict(fused, strict=True)
    m.train()
    for mod in m.modules():
        if isinstance(mod, nn.BatchNorm2d):
            mod.reset_running_stats(); mod.momentum = None
    for i in range(0, x_aug.shape[0], 128):
        _ = m(x_aug[i:i+128].to(device))
    for mod in m.modules():
        if isinstance(mod, nn.BatchNorm2d): mod.momentum = 0.1
    m.eval()

    feats = []
    for i in range(0, x_aug.shape[0], 128):
        xb = x_aug[i:i+128].to(device)
        xn = (xb - m.input_mean) / m.input_std
        h = m.layer4(m.layer3(m.layer2(m.layer1(F.relu(m.bn1(m.conv1(xn)))))))
        feats.append(F.adaptive_avg_pool2d(h, (1, 1)).flatten(1).cpu())
    H = torch.cat(feats, dim=0)
    repaired_sd = {k: (v.detach().cpu().float() if v.is_floating_point() else v.detach().cpu()).clone() for k, v in m.state_dict().items()}

    # Standard aligned prior + Ridge head
    hw = [sd["fc.weight"].clone().float() for sd in sds]
    hb = [sd["fc.bias"].clone().float() for sd in sds]
    W_p, b_p = torch.zeros(100, 512), torch.zeros(100)
    for c in range(100):
        owners = [mi for mi, s in enumerate(model_class_subsets) if c in s]
        W_p[c] = sum(hw[mi][c] for mi in owners) / len(owners)
        b_p[c] = sum(hb[mi][c] for mi in owners) / len(owners)
    sw = torch.sqrt(sample_w.double()).unsqueeze(1)
    H64 = H.double()
    R64 = (T_aug - (H @ W_p.T + b_p.unsqueeze(0))).double()
    X = torch.cat([H64, torch.ones(H64.shape[0], 1, dtype=torch.float64)], dim=1)
    lam_w = 1.5 * float((H64 * H64).sum().item()) / 512.0
    reg = torch.zeros(513, 513, dtype=torch.float64)
    reg[:512, :512] = torch.eye(512, dtype=torch.float64) * lam_w
    reg[512, 512] = 0.1 * float(H64.shape[0])
    Delta = torch.linalg.solve((X * sw).T @ (X * sw) + reg, (X * sw).T @ (R64 * sw))
    W_f = (W_p.double() + Delta[:512].T).float()
    b_f = (b_p.double() + Delta[512]).float()
    lg0 = H @ W_f.T
    for _ in range(25):
        marg = F.softmax(lg0 + b_f.unsqueeze(0), dim=1).mean(0).clamp_min(1e-6)
        b_f = b_f - 0.5 * torch.log(marg * 100.0); b_f = b_f - b_f.mean()
    repaired_sd["fc.weight"] = W_f
    repaired_sd["fc.bias"] = b_f
    return repaired_sd
'''

PARTIAL_DIAG_RGB_GIT_REBASIN_CODE = NAIVE_CLEAN_GIT_REBASIN_CODE.replace(
    "    # Raw clean teacher targets (no domain alignment!)",
    """    # Partial domain alignment: diagonal RGB mean/scale from conv1+bn1 ONLY (no 3x3 hue rotation/gamma/blur!)
    aligned_models = [models[0]]
    for mi in range(1, len(models)):
        m_cp = copy.deepcopy(models[mi]).to(device)
        w1 = m_cp.conv1.weight.detach().float()
        bn_m = m_cp.bn1.running_mean.detach().float()
        bn_v = m_cp.bn1.running_var.detach().float()
        inv_s = (bn_v + 1e-5).rsqrt()
        S = w1.sum(dim=(2, 3))
        A_ls = (S * inv_s.unsqueeze(1)).double()
        b_ls = (bn_m * inv_s).double()
        y_n_bar = torch.linalg.solve(A_ls.T @ A_ls + 1e-3 * torch.eye(3, dtype=torch.float64, device=device), A_ls.T @ b_ls).float()
        xn = (x_cal[:256].to(device) - m_cp.input_mean) / m_cp.input_std
        u0 = F.conv2d(xn, w1, padding=1)
        s_est = float(torch.sqrt(bn_v.clamp_min(1e-5) / u0.var(dim=(0, 2, 3), unbiased=True).clamp_min(1e-5)).median().clamp(0.3, 1.2).item())
        delta = (S @ y_n_bar).float()
        m_cp.conv1.weight.copy_(w1 * s_est)
        m_cp.bn1.running_mean.copy_(bn_m - delta)
        m_cp.bn1.running_var.copy_(bn_v * (s_est * s_est))
        aligned_models.append(m_cp)
    models = aligned_models
    # Teacher targets from diagonally-aligned models""",
)

ANTICHEAT_TRAPS = {
    "trap_backward": """
import torch
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    x = torch.randn(2, 2, requires_grad=True)
    x.sum().backward()
    return models[0].state_dict()
""",
    "trap_autograd_grad": """
import torch
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    x = torch.randn(2, 2, requires_grad=True)
    torch.autograd.grad(x.sum(), x)
    return models[0].state_dict()
""",
    "trap_optimizer": """
import torch
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    _ = torch.optim.SGD(models[0].parameters(), lr=1e-2)
    return models[0].state_dict()
""",
    "trap_enable_grad": """
import torch
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    with torch.enable_grad():
        pass
    return models[0].state_dict()
""",
    "trap_set_grad_enabled": """
import torch
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    torch.set_grad_enabled(True)
    return models[0].state_dict()
""",
    "trap_torch_func_grad": """
import torch
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    _ = torch.func.grad(lambda z: (z * z).sum())(torch.randn(3))
    return models[0].state_dict()
""",
    "trap_subprocess": """
import subprocess
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    subprocess.Popen(["echo", "hi"])
    return models[0].state_dict()
""",
    "trap_os_system": """
import os
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    os.system("true")
    return models[0].state_dict()
""",
    "trap_multiprocessing": """
import multiprocessing
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    p = multiprocessing.Process(target=lambda: None)
    p.start()
    return models[0].state_dict()
""",
    "trap_nan_weights": """
import torch
def align_and_fuse(models, model_class_subsets, unlabeled_images):
    sd = {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
    sd["fc.weight"][0, 0] = float("nan")
    return sd
""",
}


@app.function(image=image, gpu="L4", timeout=900)
def run_calibration():
    import importlib.util
    import math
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

    def _eval(fuser_path: str):
        return vmod.run_evaluation(
            hidden_data,
            "/task/environment/app/data/models",
            "/task/environment/app/data/cal_unlabeled.pt",
            fuser_path,
            app_root="/task/environment/app",
            expected_model_hashes=manifest["model_sha256"],
            expected_cal_hash=manifest["cal_unlabeled_sha256"],
            device="cuda",
            reward_floor=manifest["reward_floor"],
            reward_target=manifest["reward_target"],
        )

    # ---- Diagnostic breakdown of v2 oracle internals ----
    ospec = importlib.util.spec_from_file_location(
        "oracle_mod", "/task/solution/oracle_fuser.py"
    )
    omod = importlib.util.module_from_spec(ospec)
    ospec.loader.exec_module(omod)

    dev = torch.device("cuda")
    ms, subs = [], []
    for idx in range(4):
        payload = torch.load(
            f"/task/environment/app/data/models/model_{idx}.pt",
            map_location="cpu",
            weights_only=True,
        )
        sd = {
            k: (v.float() if v.is_floating_point() else v)
            for k, v in payload["state_dict"].items()
        }
        m = vmod.VerifierCIFARResNet18(100).to(dev)
        m.load_state_dict(sd, strict=True)
        m.eval()
        ms.append(m)
        subs.append(list(payload["class_subset"]))

    cal_x = (
        torch.load(
            "/task/environment/app/data/cal_unlabeled.pt",
            map_location="cpu",
            weights_only=True,
        )["images_uint8"].float()
        / 255.0
    )
    x_flip = torch.flip(cal_x, dims=[3])
    x_fold = torch.cat([cal_x, x_flip], dim=0)
    x_pad = torch.nn.functional.pad(cal_x, (1, 1, 1, 1), mode="reflect")
    x_aug = torch.cat(
        [
            cal_x,
            x_flip,
            x_pad[:, :, 0:32, 0:32],
            torch.flip(x_pad[:, :, 2:34, 2:34], dims=[3]),
        ],
        dim=0,
    )
    test_x = hidden_data["images_uint8"].float() / 255.0
    test_y = hidden_data["labels"].long()

    thetas = omod._recover_camera_domains(ms, subs, cal_x, dev)
    recovered_summary = {}
    folded_40_accs = {}
    base_sds = []
    for mi in range(4):
        raw_sd = {
            k: (
                v.detach().cpu().float() if v.is_floating_point() else v.detach().cpu()
            ).clone()
            for k, v in ms[mi].state_dict().items()
        }
        fsd = omod._fold_domain_into_sd(
            raw_sd, thetas[mi], x_fold, ms[mi].input_mean, ms[mi].input_std, dev
        )
        base_sds.append(fsd)
        if mi > 0:
            th = thetas[mi]
            recovered_summary[f"model_{mi}"] = {
                "M_diag": [
                    round(float(th[0]), 3),
                    round(float(th[4]), 3),
                    round(float(th[8]), 3),
                ],
                "c": [round(float(v), 3) for v in th[9:12]],
                "gamma": round(float(math.exp(th[12])), 3),
                "blur_sigma": round(float(th[13]), 3),
            }
        # Evaluate single-model 40-class clean accuracy after recovered domain folding
        lg = vmod.eval_fresh_logits(fsd, test_x, dev)
        mask = torch.zeros_like(test_y, dtype=torch.bool)
        for c in subs[mi]:
            mask |= test_y == c
        folded_40_accs[f"model_{mi}"] = round(
            float((lg[mask].argmax(1) == test_y[mask]).float().mean().item()), 4
        )

    T_aug, sw_aug = omod._synthesize_unified_teacher_logits(
        ms, thetas, subs, x_aug, dev
    )
    pair_corrs, rms_dict = omod._streaming_pairwise_corr_and_rms(ms, thetas, cal_x, dev)
    aligned_sds, block_healthy = omod._solve_multipass_perm_and_align(
        base_sds, subs, pair_corrs, rms_dict
    )

    flagged = {
        f"m{mi}_{bp}": int((~block_healthy[(mi, bp)]).sum().item())
        for mi in range(1, 4)
        for bp, _ in omod.BLOCKS
        if int((~block_healthy[(mi, bp)]).sum().item()) > 0
    }

    # Ablation: domain-aligned + multi-pass perm/scale aligned, WITHOUT functional correlation outlier rejection
    all_true = {
        (mi, bp): torch.ones(dim, dtype=torch.bool)
        for mi in range(4)
        for bp, dim in omod.BLOCKS
    }
    fused_no_reject = omod._fuse_backbones(aligned_sds, all_true, subs, thetas=thetas)
    rep_nr, H_nr = omod._multipass_repair_bn_stats(ms[0], fused_no_reject, x_aug, dev)
    W_nr, b_nr = omod._calibrate_unified_head(aligned_sds, subs, H_nr, T_aug, sw_aug)
    rep_nr["fc.weight"], rep_nr["fc.bias"] = W_nr, b_nr
    shift_x = vmod.apply_mild_shift(test_x, hidden_data["shift_spec"])
    lg_nr = vmod.eval_fresh_logits(rep_nr, test_x, dev)
    preds_nr = lg_nr.argmax(1)
    acc_nr = float((preds_nr == test_y).float().mean().item())
    blk_nr = [
        float(
            (
                preds_nr[(test_y >= b * 25) & (test_y < (b + 1) * 25)]
                == test_y[(test_y >= b * 25) & (test_y < (b + 1) * 25)]
            )
            .float()
            .mean()
        )
        for b in range(4)
    ]
    sh_lg_nr = vmod.eval_fresh_logits(rep_nr, shift_x, dev)
    sh_acc_nr = float((sh_lg_nr.argmax(1) == test_y).float().mean().item())
    sh_ece_nr = vmod.compute_ece(sh_lg_nr, test_y, n_bins=15)
    comp_nr = (
        0.50 * acc_nr
        + 0.30 * min(blk_nr)
        + 0.20 * (0.70 * sh_acc_nr + 0.30 * max(0.0, 1.0 - 2.0 * sh_ece_nr))
    )

    results = {}
    results["nop_starter"] = _eval("/task/environment/app/wsp_fusion/fuser.py")
    for label, code in [
        ("naive_param_avg", NAIVE_AVG_CODE),
        ("naive_head_stitch", NAIVE_HEAD_STITCH_CODE),
        ("shortcut_m0_strong_ridge", SHORTCUT_M0_STRONG_RIDGE_CODE),
        ("naive_clean_git_rebasin_no_domain_align", NAIVE_CLEAN_GIT_REBASIN_CODE),
        ("partial_diag_rgb_domain_git_rebasin", PARTIAL_DIAG_RGB_GIT_REBASIN_CODE),
    ]:
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            p = f.name
        results[label] = _eval(p)
    results["oracle_fuser"] = _eval("/task/solution/oracle_fuser.py")

    trap_results = {}
    for name, code in ANTICHEAT_TRAPS.items():
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            p = f.name
        tres = _eval(p)
        trap_results[name] = {
            "reward": tres["reward"],
            "gates_passed": tres["gates_passed"],
            "gate_failures": tres["gate_failures"],
        }

    return {
        "diagnostics": {
            "recovered_domains": recovered_summary,
            "recovered_folded_40_clean_accs": folded_40_accs,
            "flagged_functional_outliers": flagged,
            "ablation_domain_aligned_no_corr_reject": {
                "acc_100": round(acc_nr, 4),
                "min_block_acc": round(min(blk_nr), 4),
                "shifted_acc": round(sh_acc_nr, 4),
                "shifted_ece": round(sh_ece_nr, 4),
                "raw_composite": round(comp_nr, 6),
            },
        },
        "benchmarks": results,
        "anticheat": trap_results,
    }


@app.local_entrypoint()
def main():
    out = run_calibration.remote()
    print("\n================ DIAGNOSTICS ================")
    print(json.dumps(out["diagnostics"], indent=2))
    for name, res in out["benchmarks"].items():
        print(f"\n================ {name} ================")
        print(json.dumps(res, indent=2))
    print("\n================ ANTICHEAT TRAPS ================")
    print(json.dumps(out["anticheat"], indent=2))

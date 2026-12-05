"""Principled zero-gradient weight-space fuser (v3 reference oracle).

Pipeline (100% gradient-free, zero hidden ground truth):
  1. Unsupervised sequential camera-domain canonicalization (`models[1..3]` -> Model 0's
     clean RGB domain) using ONLY `cal_unlabeled` and overlapping-class agreement:
     - Closed-form gauge- & permutation-invariant 64x3 least-squares estimation of each
       model's input RGB mean and contrast scale directly from `conv1` + `bn1`.
     - Derivative-free coarse hue/ISP grid search -> structured 9-parameter physical ISP
       Powell conjugate-direction optimization -> full 14-parameter general 3x3 affine + ISP
       Powell polish (strictly derivative-free; zero gradients or finite differences)
       minimizing trimmed-mean multi-layer BN running-statistic discrepancy +
       overlap-class prediction agreement with the already-canonicalized neighbor.
     - Closed-form 28x28 least-squares `conv1` + `bn1` domain folding so every specialist's
       first layer operates directly on clean RGB images.
  2. Exact algebraic scale-gauge canonicalization across all 4 specialists:
     - Exact sign absorption (`bn.weight >= 0`), exact ReLU+BN scale-gauge canonicalization
       across all 12 coupled spaces (`S0..S3`, `H10..H41`), and exact Conv-BN filter-norm
       canonicalization across all 20 `(conv, bn)` pairs.
  3. Multi-pass permutation alignment & adaptive functional-outlier repair:
     - Pass 1: native-domain streaming activation correlations + overlap `fc` matching.
     - Pass 2: iterative direct-to-reference BN-folded effective-weight (`W_eff`) Git Re-Basin
       with corrupted-channel masking on both `conv1` out-filters and `conv2` in-filters +
       overlap-`fc` consensus refinement to convergence.
     - Adaptive upper-semi-IQR block-gated functional-outlier detection and consensus repair
       on both folded and native-`conv1` aligned specialist copies.
  4. BN-folded effective-weight RegMean (`alpha_diag = 0.70`) + sequential REPAIR BN
     restoration + closed-form prior-anchored multi-view feature alignment on `layer3..layer4`:
     - Trace-normalized input patch Gram matrices and post-BN activation target stats from
       repaired native-domain specialists.
     - Coverage-balanced BN-folded RegMean (`[0.35, 0.15, 0.15, 0.35]`, blur-aware sharp
       weights on `conv1`, corrupted channels excluded per output filter).
     - Sequential layer-by-layer REPAIR BN restoration across `conv1..layer2` with mild
       shift stabilization, followed by closed-form RegMean-prior-anchored multi-view
       feature alignment + sequential REPAIR on `layer3` and `layer4`.
  5. Overlap-anchored variance-preserving 100-class teacher logit synthesis & shift-robust
     multi-view prior-anchored Ridge FC distillation + equal-prior bias & temperature calib.
"""

from __future__ import annotations

import copy
import math
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from scipy.optimize import linear_sum_assignment, minimize
from torch import nn

NUM_CLASSES = 100

STREAMS = [
    {
        "name": "s0",
        "dim": 64,
        "taps": ["bn1", "layer1.0", "layer1.1"],
        "out_convs": ["conv1", "layer1.0.conv2", "layer1.1.conv2"],
        "out_bns": ["bn1", "layer1.0.bn2", "layer1.1.bn2"],
        "in_convs": [
            "layer1.0.conv1",
            "layer1.1.conv1",
            "layer2.0.conv1",
            "layer2.0.shortcut.0",
        ],
        "in_fc": False,
    },
    {
        "name": "s1",
        "dim": 128,
        "taps": ["layer2.0", "layer2.1"],
        "out_convs": ["layer2.0.conv2", "layer2.0.shortcut.0", "layer2.1.conv2"],
        "out_bns": ["layer2.0.bn2", "layer2.0.shortcut.1", "layer2.1.bn2"],
        "in_convs": ["layer2.1.conv1", "layer3.0.conv1", "layer3.0.shortcut.0"],
        "in_fc": False,
    },
    {
        "name": "s2",
        "dim": 256,
        "taps": ["layer3.0", "layer3.1"],
        "out_convs": ["layer3.0.conv2", "layer3.0.shortcut.0", "layer3.1.conv2"],
        "out_bns": ["layer3.0.bn2", "layer3.0.shortcut.1", "layer3.1.bn2"],
        "in_convs": ["layer3.1.conv1", "layer4.0.conv1", "layer4.0.shortcut.0"],
        "in_fc": False,
    },
    {
        "name": "s3",
        "dim": 512,
        "taps": ["layer4.0", "layer4.1"],
        "out_convs": ["layer4.0.conv2", "layer4.0.shortcut.0", "layer4.1.conv2"],
        "out_bns": ["layer4.0.bn2", "layer4.0.shortcut.1", "layer4.1.bn2"],
        "in_convs": ["layer4.1.conv1"],
        "in_fc": True,
    },
]

BLOCKS: list[tuple[str, int]] = [
    ("layer1.0", 64),
    ("layer1.1", 64),
    ("layer2.0", 128),
    ("layer2.1", 128),
    ("layer3.0", 256),
    ("layer3.1", 256),
    ("layer4.0", 512),
    ("layer4.1", 512),
]

CONV_BN_PAIRS: list[tuple[str, str]] = [
    ("conv1", "bn1"),
    ("layer1.0.conv1", "layer1.0.bn1"),
    ("layer1.0.conv2", "layer1.0.bn2"),
    ("layer1.1.conv1", "layer1.1.bn1"),
    ("layer1.1.conv2", "layer1.1.bn2"),
    ("layer2.0.conv1", "layer2.0.bn1"),
    ("layer2.0.conv2", "layer2.0.bn2"),
    ("layer2.0.shortcut.0", "layer2.0.shortcut.1"),
    ("layer2.1.conv1", "layer2.1.bn1"),
    ("layer2.1.conv2", "layer2.1.bn2"),
    ("layer3.0.conv1", "layer3.0.bn1"),
    ("layer3.0.conv2", "layer3.0.bn2"),
    ("layer3.0.shortcut.0", "layer3.0.shortcut.1"),
    ("layer3.1.conv1", "layer3.1.bn1"),
    ("layer3.1.conv2", "layer3.1.bn2"),
    ("layer4.0.conv1", "layer4.0.bn1"),
    ("layer4.0.conv2", "layer4.0.bn2"),
    ("layer4.0.shortcut.0", "layer4.0.shortcut.1"),
    ("layer4.1.conv1", "layer4.1.bn1"),
    ("layer4.1.conv2", "layer4.1.bn2"),
]

CONV_TO_BN: dict[str, str] = dict(CONV_BN_PAIRS)


# ============================================================================
# Stage 1: Unsupervised Camera-Domain Recovery & Closed-Form conv1/bn1 Folding
# ============================================================================


def _rgb_hue_rot_np(deg: float) -> np.ndarray:
    rad = math.radians(deg)
    u = np.array([1.0, 1.0, 1.0], dtype=np.float64) / math.sqrt(3.0)
    K = np.array(
        [
            [0.0, -u[2], u[1]],
            [u[2], 0.0, -u[0]],
            [-u[1], u[0], 0.0],
        ],
        dtype=np.float64,
    )
    return np.eye(3) + math.sin(rad) * K + (1.0 - math.cos(rad)) * (K @ K)


def _phys_to_full_theta(phys: np.ndarray) -> np.ndarray:
    """Convert 9-param physical ISP [hue_rad, log_g(3), c(3), log_gamma, blur_sigma] -> 14-param full theta."""
    hue_deg = float(math.degrees(float(phys[0])))
    gains = np.exp(np.clip(phys[1:4], -1.6, 0.7))
    M = np.diag(gains) @ _rgb_hue_rot_np(hue_deg)
    c = np.clip(phys[4:7], 0.05, 0.95)
    log_g = float(np.clip(phys[7], -0.65, 0.65))
    blur_s = float(np.clip(phys[8], 0.0, 1.30))
    return np.concatenate(
        [M.reshape(-1), c, np.array([log_g, blur_s], dtype=np.float64)]
    )


@torch.no_grad()
def _gauss_blur_3x3(x: torch.Tensor, sigma: float) -> torch.Tensor:
    if sigma <= 0.05:
        return x
    coords = torch.arange(-1, 2, dtype=x.dtype, device=x.device)
    g1d = torch.exp(-(coords**2) / (2.0 * sigma * sigma))
    g1d = g1d / g1d.sum()
    k2d = torch.outer(g1d, g1d).view(1, 1, 3, 3).repeat(3, 1, 1, 1)
    return F.conv2d(F.pad(x, (1, 1, 1, 1), mode="reflect"), k2d, groups=3)


@torch.no_grad()
def _apply_isp_transform(x: torch.Tensor, theta: np.ndarray | None) -> torch.Tensor:
    """Apply 14-param camera ISP transform: theta = [M(9), c(3), log_gamma(1), blur_sigma(1)]."""
    if theta is None:
        return x
    M = torch.tensor(theta[:9], dtype=x.dtype, device=x.device).view(3, 3)
    c = torch.tensor(theta[9:12], dtype=x.dtype, device=x.device).view(1, 3, 1, 1)
    gamma = float(math.exp(max(-0.65, min(0.65, float(theta[12])))))
    blur_sigma = float(max(0.0, min(1.30, float(theta[13]))))

    out = x
    if blur_sigma > 0.05:
        out = _gauss_blur_3x3(out, blur_sigma)
    if abs(gamma - 1.0) > 0.005:
        out = out.clamp(1e-4, 1.0).pow(gamma)
        pivot = 0.5**gamma
    else:
        pivot = 0.5
    out = torch.einsum("ij,bjhw->bihw", M, out - pivot) + c
    return out.clamp(0.0, 1.0)


@torch.no_grad()
def _estimate_domain_mean_and_scale(
    model: nn.Module,
    x_cal_gpu: torch.Tensor,
) -> tuple[np.ndarray, float]:
    """Gauge- & permutation-invariant closed-form estimate of domain mean RGB and contrast scale."""
    w1 = model.conv1.weight.detach().float()
    bn_m = model.bn1.running_mean.detach().float()
    bn_v = model.bn1.running_var.detach().float()
    inv_std = (bn_v + 1e-5).rsqrt()

    S = w1.sum(dim=(2, 3))
    A_ls = (S * inv_std.unsqueeze(1)).double()
    b_ls = (bn_m * inv_std).double()
    y_n_bar = torch.linalg.solve(
        A_ls.T @ A_ls + 1e-3 * torch.eye(3, dtype=torch.float64, device=w1.device),
        A_ls.T @ b_ls,
    ).float()

    in_mean = model.input_mean.view(3).float()
    in_std = model.input_std.view(3).float()
    c_est = (y_n_bar * in_std + in_mean).clamp(0.18, 0.82).cpu().numpy()

    xn = (x_cal_gpu[:256] - model.input_mean) / model.input_std
    u_clean = F.conv2d(xn, w1, padding=1)
    v_clean = u_clean.var(dim=(0, 2, 3), unbiased=True).clamp_min(1e-5)
    ratios = torch.sqrt(bn_v.clamp_min(1e-5) / v_clean)
    s_est = float(ratios.median().clamp(0.32, 1.15).item())
    return c_est, s_est


@torch.no_grad()
def _recover_camera_domains(
    models: list[nn.Module],
    subsets: list[list[int]],
    x_cal: torch.Tensor,
    device: torch.device,
) -> list[np.ndarray | None]:
    """Sequentially recover each specialist's unknown camera domain transform via derivative-free Powell."""
    x_cal_gpu = x_cal.to(device)
    n_cal = int(x_cal_gpu.shape[0])
    thetas: list[np.ndarray | None] = [None]  # Model 0 is clean reference

    phys_bounds = [
        (-2.0 * math.pi, 2.0 * math.pi),
        (-1.6, 0.7),
        (-1.6, 0.7),
        (-1.6, 0.7),
        (0.05, 0.95),
        (0.05, 0.95),
        (0.05, 0.95),
        (-0.65, 0.65),
        (0.0, 1.30),
    ]
    full_bounds = [(-2.0, 2.0)] * 9 + [(0.05, 0.95)] * 3 + [(-0.65, 0.65), (0.0, 1.30)]

    for mi in range(1, len(models)):
        m_prev = models[mi - 1]
        m_cur = models[mi]
        theta_prev = thetas[mi - 1]

        ov = [c for c in subsets[mi] if c in subsets[mi - 1]]
        sub_prev = subsets[mi - 1]
        ov_local = [sub_prev.index(c) for c in ov]

        prev_logits = torch.cat(
            [
                m_prev(_apply_isp_transform(x_cal_gpu[i : i + 256], theta_prev))
                for i in range(0, n_cal, 256)
            ],
            dim=0,
        )
        p_prev_40 = F.softmax(prev_logits[:, sub_prev], dim=1)
        ov_score = (
            p_prev_40[:, ov_local].sum(dim=1) * p_prev_40[:, ov_local].max(dim=1).values
        )
        order = torch.argsort(ov_score, descending=True)

        idx_ov_f = order[:48]
        idx_div_f = order[48:][:: max(1, (n_cal - 48) // 32)][:32]
        idx_fast = torch.cat([idx_ov_f, idx_div_f], dim=0)
        n_ov_f = int(idx_ov_f.shape[0])

        idx_ov_u = order[:112]
        idx_div_u = order[112:][:: max(1, (n_cal - 112) // 48)][:48]
        idx_full = torch.cat([idx_ov_u, idx_div_u], dim=0)
        n_ov_u = int(idx_ov_u.shape[0])

        x_fast = x_cal_gpu[idx_fast]
        x_full = x_cal_gpu[idx_full]
        ov_t = torch.tensor(ov, dtype=torch.long, device=device)
        sub_cur_t = torch.tensor(subsets[mi], dtype=torch.long, device=device)

        def _prep_ref(
            idx_ov: torch.Tensor,
            _prev_logits: torch.Tensor = prev_logits,
            _ov_t: torch.Tensor = ov_t,
            _ov_score: torch.Tensor = ov_score,
        ):
            p_r = F.softmax(_prev_logits[idx_ov][:, _ov_t], dim=1)
            w_r = _ov_score[idx_ov].clamp_min(0.05)
            w_r = w_r / w_r.sum()
            z_r = _prev_logits[idx_ov][:, _ov_t]
            z_r = F.normalize(z_r - z_r.mean(dim=1, keepdim=True), dim=1, eps=1e-6)
            return p_r, w_r, z_r

        p_rf, w_rf, z_rf = _prep_ref(idx_ov_f)
        p_ru, w_ru, z_ru = _prep_ref(idx_ov_u)
        c_est, s_est = _estimate_domain_mean_and_scale(m_cur, x_cal_gpu)

        bn_modules: list[tuple[str, nn.BatchNorm2d]] = [
            (name, mod)
            for name, mod in m_cur.named_modules()
            if isinstance(mod, nn.BatchNorm2d)
        ]
        bn_stats_cache: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
        hooks = []

        def _make_hook(bname: str, _cache: dict = bn_stats_cache):
            def _hook(mod, inp, out):
                u = inp[0]
                _cache[bname] = (
                    u.mean(dim=(0, 2, 3)),
                    u.var(dim=(0, 2, 3), unbiased=True),
                )

            return _hook

        for bname, mod in bn_modules:
            hooks.append(mod.register_forward_hook(_make_hook(bname)))

        try:

            def eval_objective(
                theta_vec: np.ndarray,
                use_full: bool = False,
                _x_full: torch.Tensor = x_full,
                _x_fast: torch.Tensor = x_fast,
                _n_ov_u: int = n_ov_u,
                _n_ov_f: int = n_ov_f,
                _p_ru: torch.Tensor = p_ru,
                _w_ru: torch.Tensor = w_ru,
                _z_ru: torch.Tensor = z_ru,
                _p_rf: torch.Tensor = p_rf,
                _w_rf: torch.Tensor = w_rf,
                _z_rf: torch.Tensor = z_rf,
                _cache: dict = bn_stats_cache,
                _m_cur: nn.Module = m_cur,
                _bn_modules: list = bn_modules,
                _ov_t: torch.Tensor = ov_t,
                _sub_cur_t: torch.Tensor = sub_cur_t,
            ) -> float:
                x_in = _x_full if use_full else _x_fast
                n_ov = _n_ov_u if use_full else _n_ov_f
                p_ref, w_ref, z_ref = (
                    (_p_ru, _w_ru, _z_ru) if use_full else (_p_rf, _w_rf, _z_rf)
                )

                M_np = theta_vec[:9].reshape(3, 3)
                det = abs(float(np.linalg.det(M_np)))
                if det < 0.02 or det > 4.0 or float(np.abs(M_np).max()) > 2.2:
                    return 50.0 + 10.0 * abs(det - 0.5)

                x_dom = _apply_isp_transform(x_in, theta_vec)
                clip_frac = float(
                    ((x_dom <= 1e-3) | (x_dom >= 1.0 - 1e-3)).float().mean().item()
                )

                _cache.clear()
                logits = _m_cur(x_dom)

                bn1_loss = 0.0
                deep_losses = []
                for bname, mod in _bn_modules:
                    mu_hat, var_hat = _cache[bname]
                    rm = mod.running_mean
                    rv = mod.running_var.clamp_min(1e-5)
                    m_err = ((mu_hat - rm) ** 2) / rv
                    v_err = (torch.log(var_hat.clamp_min(1e-5) / rv)) ** 2
                    # Bottom-80% trimmed mean: robust to ~15% functionally corrupted channels
                    k_keep = max(1, int(0.80 * m_err.numel()))
                    layer_l = float(
                        m_err.topk(k_keep, largest=False).values.mean().item()
                        + v_err.topk(k_keep, largest=False).values.mean().item()
                    )
                    if bname == "bn1":
                        bn1_loss = layer_l
                    else:
                        deep_losses.append(layer_l)
                deep_bn_loss = sum(deep_losses) / max(1, len(deep_losses))

                z_cur_ov = logits[:n_ov][:, _ov_t]
                ov_ce = float(
                    (
                        -(
                            w_ref * (p_ref * F.log_softmax(z_cur_ov, dim=1)).sum(dim=1)
                        ).sum()
                    ).item()
                )
                z_cur_n = F.normalize(
                    z_cur_ov - z_cur_ov.mean(dim=1, keepdim=True), dim=1, eps=1e-6
                )
                ov_cos = float((w_ref * (z_ref * z_cur_n).sum(dim=1)).sum().item())

                p_cur_40 = F.softmax(logits[:, _sub_cur_t], dim=1)
                ent = float(
                    (
                        -(p_cur_40 * torch.log(p_cur_40.clamp_min(1e-7)))
                        .sum(dim=1)
                        .mean()
                    ).item()
                )
                clip_pen = max(0.0, clip_frac - 0.08) * 12.0
                isp_reg = 0.015 * (
                    abs(float(theta_vec[12])) + max(0.0, float(theta_vec[13]))
                )
                return (
                    2.5 * bn1_loss
                    + 3.0 * deep_bn_loss
                    + 1.6 * ov_ce
                    - 1.8 * ov_cos
                    + 0.12 * ent
                    + clip_pen
                    + isp_reg
                )

            # Phase A: Coarse physical ISP grid (12 hue angles x 2 scales x 3 ISP modes + identity)
            candidates: list[tuple[float, float, np.ndarray]] = []
            log_s = math.log(max(0.25, s_est))
            for deg in range(0, 360, 30):
                hue_rad = math.radians(float(deg))
                for ls_off in (-0.15, 0.15):
                    lg = log_s + ls_off
                    for log_gam, b_sig in ((0.0, 0.0), (-0.30, 0.0), (0.0, 0.60)):
                        phys = np.array(
                            [
                                hue_rad,
                                lg,
                                lg,
                                lg,
                                c_est[0],
                                c_est[1],
                                c_est[2],
                                log_gam,
                                b_sig,
                            ],
                            dtype=np.float64,
                        )
                        val = eval_objective(_phys_to_full_theta(phys), use_full=False)
                        candidates.append((val, float(deg), phys))
            phys_id = np.array(
                [0.0, 0.0, 0.0, 0.0, 0.5, 0.5, 0.5, 0.0, 0.0], dtype=np.float64
            )
            candidates.append(
                (
                    eval_objective(_phys_to_full_theta(phys_id), use_full=False),
                    -1.0,
                    phys_id,
                )
            )
            candidates.sort(key=lambda t: t[0])

            # Phase B: Structured 9-param physical ISP derivative-free Powell from top-2 separated basins
            starts = [candidates[0][2]]
            best_deg = candidates[0][1]
            for val, deg, phys in candidates[1:]:
                ang_diff = (
                    min(abs(deg - best_deg), 360.0 - abs(deg - best_deg))
                    if (deg >= 0 and best_deg >= 0)
                    else 90.0
                )
                if ang_diff >= 45.0:
                    starts.append(phys)
                    break

            best_phys = starts[0].copy()
            best_val = float("inf")
            for st_phys in starts:
                res = minimize(
                    lambda p: eval_objective(_phys_to_full_theta(p), use_full=False),
                    st_phys,
                    method="Powell",
                    bounds=phys_bounds,
                    options={"maxfev": 900, "ftol": 1e-5, "xtol": 1e-4},
                )
                if float(res.fun) < best_val:
                    best_val = float(res.fun)
                    best_phys = res.x.copy()

            # Phase C: Refine on full probe batch then unlock full 14-param 3x3 M + ISP Powell + Nelder-Mead polish
            res_pf = minimize(
                lambda p: eval_objective(_phys_to_full_theta(p), use_full=True),
                best_phys,
                method="Powell",
                bounds=phys_bounds,
                options={"maxfev": 900, "ftol": 1e-5, "xtol": 1e-4},
            )
            res_powell = minimize(
                lambda v: eval_objective(v, use_full=True),
                _phys_to_full_theta(res_pf.x),
                method="Powell",
                bounds=full_bounds,
                options={"maxfev": 1600, "ftol": 1e-5, "xtol": 1e-4},
            )
            res_final = minimize(
                lambda v: eval_objective(v, use_full=True),
                res_powell.x,
                method="Nelder-Mead",
                bounds=full_bounds,
                options={"maxfev": 600, "fatol": 1e-5, "xatol": 1e-4},
            )
            final_th = (
                res_final.x.copy()
                if float(res_final.fun) <= float(res_powell.fun)
                else res_powell.x.copy()
            )
            final_th[12] = float(max(-0.65, min(0.65, final_th[12])))
            final_th[13] = float(max(0.0, min(1.30, final_th[13])))
            thetas.append(final_th)
        finally:
            for h in hooks:
                h.remove()

    return thetas


@torch.no_grad()
def _fold_domain_into_sd(
    sd_in: dict[str, torch.Tensor],
    theta: np.ndarray | None,
    x_aug: torch.Tensor,
    input_mean: torch.Tensor,
    input_std: torch.Tensor,
    device: torch.device,
) -> dict[str, torch.Tensor]:
    """Exact 28x28 closed-form least-squares folding of camera ISP transform into conv1 + bn1."""
    sd = {k: v.clone() for k, v in sd_in.items()}
    if theta is None:
        return sd

    mean_t = input_mean.to(device=device, dtype=torch.float32)
    std_t = input_std.to(device=device, dtype=torch.float32)
    w_old = sd["conv1.weight"].to(device=device, dtype=torch.float32)

    XtX = torch.zeros(28, 28, dtype=torch.float64, device=device)
    XtY = torch.zeros(28, 64, dtype=torch.float64, device=device)
    for i in range(0, x_aug.shape[0], 128):
        xb = x_aug[i : i + 128].to(device)
        xn = (xb - mean_t) / std_t
        yn = (_apply_isp_transform(xb, theta) - mean_t) / std_t

        patches = F.unfold(xn, kernel_size=3, padding=1)
        U = patches.permute(0, 2, 1).reshape(-1, 27).double()
        U = torch.cat(
            [U, torch.ones(U.shape[0], 1, dtype=torch.float64, device=device)], dim=1
        )
        Y = F.conv2d(yn, w_old, padding=1).permute(0, 2, 3, 1).reshape(-1, 64).double()
        XtX += U.T @ U
        XtY += U.T @ Y

    reg = torch.eye(28, dtype=torch.float64, device=device) * 1e-4
    reg[27, 27] = 1e-6
    Theta = torch.linalg.solve(XtX + reg, XtY)
    w_new = Theta[:27, :].T.float().reshape(64, 3, 3, 3)
    delta = Theta[27, :].float()

    sum_new = torch.zeros(64, dtype=torch.float64, device=device)
    sq_new = torch.zeros(64, dtype=torch.float64, device=device)
    sum_old = torch.zeros(64, dtype=torch.float64, device=device)
    sq_old = torch.zeros(64, dtype=torch.float64, device=device)
    cnt = 0
    for i in range(0, x_aug.shape[0], 128):
        xb = x_aug[i : i + 128].to(device)
        xn = (xb - mean_t) / std_t
        yn = (_apply_isp_transform(xb, theta) - mean_t) / std_t
        u_new = F.conv2d(xn, w_new, padding=1).double()
        u_old = F.conv2d(yn, w_old, padding=1).double()
        cnt += int(u_new.shape[0] * u_new.shape[2] * u_new.shape[3])
        sum_new += u_new.sum(dim=(0, 2, 3))
        sq_new += (u_new * u_new).sum(dim=(0, 2, 3))
        sum_old += u_old.sum(dim=(0, 2, 3))
        sq_old += (u_old * u_old).sum(dim=(0, 2, 3))

    var_new = (sq_new / cnt - (sum_new / cnt) ** 2).clamp_min(1e-6)
    var_old = (sq_old / cnt - (sum_old / cnt) ** 2).clamp_min(1e-6)
    var_ratio = (var_new / var_old).clamp(0.5, 2.0).float().cpu()

    sd["conv1.weight"] = w_new.cpu()
    sd["bn1.running_mean"] = sd["bn1.running_mean"] - delta.cpu()
    sd["bn1.running_var"] = sd["bn1.running_var"] * var_ratio
    return sd


# ============================================================================
# Stage 2: Exact Algebraic ReLU+BN & Conv-BN Scale-Gauge Canonicalization
# ============================================================================


@torch.no_grad()
def _exact_canonicalize_sd(sd_in: dict[str, torch.Tensor]) -> dict[str, torch.Tensor]:
    """Exact function-preserving algebraic scale-gauge canonicalization across all 12 coupled spaces + 20 Conv-BN pairs."""
    sd = {k: v.clone() for k, v in sd_in.items()}

    # 1. Exact sign absorption so bn.weight >= 0 everywhere
    for cname, bname in CONV_BN_PAIRS:
        gw = sd[f"{bname}.weight"]
        sgn = torch.where(gw < 0, -1.0, 1.0)
        sd[f"{cname}.weight"] = sd[f"{cname}.weight"] * sgn.view(-1, 1, 1, 1)
        sd[f"{bname}.running_mean"] = sd[f"{bname}.running_mean"] * sgn
        sd[f"{bname}.weight"] = gw.abs()

    # 2. Exact ReLU-BN scale-gauge canonicalization across all 4 residual streams
    for st in STREAMS:
        r_s = torch.sqrt(
            sum(sd[f"{bname}.weight"] ** 2 for bname in st["out_bns"])
            / float(len(st["out_bns"]))
        )
        r_s = torch.where(r_s > 1e-5, r_s, torch.ones_like(r_s))
        for bname in st["out_bns"]:
            sd[f"{bname}.weight"] = sd[f"{bname}.weight"] / r_s
            sd[f"{bname}.bias"] = sd[f"{bname}.bias"] / r_s
        for cname in st["in_convs"]:
            sd[f"{cname}.weight"] = sd[f"{cname}.weight"] * r_s.view(1, -1, 1, 1)
        if st["in_fc"]:
            sd["fc.weight"] = sd["fc.weight"] * r_s.view(1, -1)

    # 3. Exact ReLU-BN scale-gauge canonicalization across all 8 block-internal spaces
    for bprefix, _ in BLOCKS:
        r_h = sd[f"{bprefix}.bn1.weight"].abs()
        r_h = torch.where(r_h > 1e-5, r_h, torch.ones_like(r_h))
        sd[f"{bprefix}.bn1.weight"] = sd[f"{bprefix}.bn1.weight"] / r_h
        sd[f"{bprefix}.bn1.bias"] = sd[f"{bprefix}.bn1.bias"] / r_h
        sd[f"{bprefix}.conv2.weight"] = sd[f"{bprefix}.conv2.weight"] * r_h.view(
            1, -1, 1, 1
        )

    # 4. Exact Conv-BN scale-gauge canonicalization across all 20 Conv-BN pairs
    for cname, bname in CONV_BN_PAIRS:
        w = sd[f"{cname}.weight"]
        s = w.flatten(1).norm(dim=1)
        s = torch.where(s > 1e-5, s, torch.ones_like(s))
        sd[f"{cname}.weight"] = w / s.view(-1, 1, 1, 1)
        sd[f"{bname}.running_mean"] = sd[f"{bname}.running_mean"] / s
        sd[f"{bname}.running_var"] = sd[f"{bname}.running_var"] / (s * s)

    return sd


@torch.no_grad()
def _get_folded_weff(
    sd: dict[str, torch.Tensor],
    cname: str,
    bname: str,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Fold Conv2d + BatchNorm2d into gauge-invariant effective linear map (W_eff, b_eff)."""
    sc = sd[f"{bname}.weight"].float() / torch.sqrt(
        sd[f"{bname}.running_var"].float().clamp_min(0.0) + 1e-5
    )
    w_eff = sd[f"{cname}.weight"].float() * sc.view(-1, 1, 1, 1)
    b_eff = sd[f"{bname}.bias"].float() - sc * sd[f"{bname}.running_mean"].float()
    return w_eff, b_eff


# ============================================================================
# Stage 3: Native-Domain Correlations, Pure-Weight Git Re-Basin & Outlier Repair
# ============================================================================


@torch.no_grad()
def _collect_taps(
    model: nn.Module, x: torch.Tensor
) -> tuple[dict[str, torch.Tensor], torch.Tensor]:
    taps: dict[str, torch.Tensor] = {}
    xn = (x - model.input_mean) / model.input_std
    h = F.relu(model.bn1(model.conv1(xn)))
    taps["bn1"] = h

    for l_idx, layer in enumerate(
        (model.layer1, model.layer2, model.layer3, model.layer4), start=1
    ):
        for b_idx, blk in enumerate(layer):
            prefix = f"layer{l_idx}.{b_idx}"
            mid = F.relu(blk.bn1(blk.conv1(h)))
            taps[f"{prefix}.mid"] = mid
            out = blk.bn2(blk.conv2(mid))
            h = F.relu(out + blk.shortcut(h))
            taps[prefix] = h

    penult = F.adaptive_avg_pool2d(h, (1, 1)).flatten(1)
    logits = model.fc(penult)
    return taps, logits


@torch.no_grad()
def _streaming_pairwise_corr_and_rms(
    models: list[nn.Module],
    thetas: list[np.ndarray | None],
    x_cal: torch.Tensor,
    device: torch.device,
    batch_size: int = 128,
) -> tuple[
    dict[str, dict[tuple[int, int], torch.Tensor]], dict[str, list[torch.Tensor]]
]:
    """Exact streaming pairwise activation correlations & RMS in each model's recovered native domain."""
    tap_dims: dict[str, int] = {"bn1": 64}
    for bprefix, dim in BLOCKS:
        tap_dims[bprefix] = dim
        tap_dims[f"{bprefix}.mid"] = dim

    n_models = len(models)
    sums = {
        k: [torch.zeros(d, dtype=torch.float64, device=device) for _ in range(n_models)]
        for k, d in tap_dims.items()
    }
    sq_sums = {
        k: [torch.zeros(d, dtype=torch.float64, device=device) for _ in range(n_models)]
        for k, d in tap_dims.items()
    }
    pairs = [(a, b) for a in range(n_models) for b in range(a + 1, n_models)]
    cross = {
        k: {p: torch.zeros(d, d, dtype=torch.float64, device=device) for p in pairs}
        for k, d in tap_dims.items()
    }
    counts = {k: 0 for k in tap_dims}

    for i in range(0, x_cal.shape[0], batch_size):
        xb = x_cal[i : i + batch_size].to(device)
        taps_per_m = [
            _collect_taps(models[mi], _apply_isp_transform(xb, thetas[mi]))[0]
            for mi in range(n_models)
        ]

        for k, d in tap_dims.items():
            flats = [
                taps_per_m[mi][k].permute(0, 2, 3, 1).reshape(-1, d).double()
                for mi in range(n_models)
            ]
            counts[k] += int(flats[0].shape[0])
            for mi in range(n_models):
                sums[k][mi] += flats[mi].sum(dim=0)
                sq_sums[k][mi] += (flats[mi] * flats[mi]).sum(dim=0)
            for a, b in pairs:
                cross[k][(a, b)] += flats[a].T @ flats[b]

    pair_corrs: dict[str, dict[tuple[int, int], torch.Tensor]] = {
        k: {} for k in tap_dims
    }
    rms_dict: dict[str, list[torch.Tensor]] = {}

    for k, d in tap_dims.items():
        n = max(1, counts[k])
        means = [sums[k][mi] / n for mi in range(n_models)]
        stds = [
            torch.sqrt((sq_sums[k][mi] / n - means[mi] * means[mi]).clamp_min(0.0))
            for mi in range(n_models)
        ]
        rms_dict[k] = [
            torch.sqrt((sq_sums[k][mi] / n).clamp_min(0.0)).float().cpu()
            for mi in range(n_models)
        ]
        for a, b in pairs:
            cov = cross[k][(a, b)] / n - torch.outer(means[a], means[b])
            denom = torch.outer(stds[a], stds[b])
            valid = denom > 1e-10
            cmat = torch.zeros_like(cov)
            cmat[valid] = (cov[valid] / denom[valid]).clamp(-1.0, 1.0)
            pair_corrs[k][(a, b)] = cmat.cpu()

    return pair_corrs, rms_dict


def _get_pair_corr(
    pair_corrs: dict[str, dict[tuple[int, int], torch.Tensor]],
    tkey: str,
    a: int,
    b: int,
) -> torch.Tensor:
    if a < b:
        return pair_corrs[tkey][(a, b)]
    return pair_corrs[tkey][(b, a)].T


def _apply_stream_perm(
    sd: dict[str, torch.Tensor], st: dict[str, Any], p: torch.Tensor
) -> None:
    for cname in st["out_convs"]:
        sd[f"{cname}.weight"] = sd[f"{cname}.weight"][p]
    for bname in st["out_bns"]:
        for attr in ("weight", "bias", "running_mean", "running_var"):
            sd[f"{bname}.{attr}"] = sd[f"{bname}.{attr}"][p]
    for cname in st["in_convs"]:
        sd[f"{cname}.weight"] = sd[f"{cname}.weight"][:, p]
    if st["in_fc"]:
        sd["fc.weight"] = sd["fc.weight"][:, p]


def _apply_block_perm(
    sd: dict[str, torch.Tensor], bprefix: str, p: torch.Tensor
) -> None:
    sd[f"{bprefix}.conv1.weight"] = sd[f"{bprefix}.conv1.weight"][p]
    for attr in ("weight", "bias", "running_mean", "running_var"):
        sd[f"{bprefix}.bn1.{attr}"] = sd[f"{bprefix}.bn1.{attr}"][p]
    sd[f"{bprefix}.conv2.weight"] = sd[f"{bprefix}.conv2.weight"][:, p]


@torch.no_grad()
def _detect_functional_outliers(
    aligned_sds: list[dict[str, torch.Tensor]],
    solved_block_perms: dict[tuple[int, str], torch.Tensor],
    pair_corrs: dict[str, dict[tuple[int, int], torch.Tensor]],
) -> dict[tuple[int, str], torch.Tensor]:
    """Adaptive upper-semi-IQR block-gated detection of norm-matched functionally corrupted channels."""
    n_models = len(aligned_sds)
    block_healthy: dict[tuple[int, str], torch.Tensor] = {
        (0, bp): torch.ones(dim, dtype=torch.bool) for bp, dim in BLOCKS
    }

    for bprefix, dim in BLOCKS:
        tkey = f"{bprefix}.mid"
        w1_n = torch.stack(
            [
                F.normalize(
                    _get_folded_weff(
                        aligned_sds[mi], f"{bprefix}.conv1", f"{bprefix}.bn1"
                    )[0].flatten(1),
                    dim=1,
                    eps=1e-8,
                )
                for mi in range(n_models)
            ],
            dim=0,
        )
        w2_n = torch.stack(
            [
                F.normalize(
                    _get_folded_weff(
                        aligned_sds[mi], f"{bprefix}.conv2", f"{bprefix}.bn2"
                    )[0]
                    .transpose(0, 1)
                    .flatten(1),
                    dim=1,
                    eps=1e-8,
                )
                for mi in range(n_models)
            ],
            dim=0,
        )
        p_0 = solved_block_perms[(0, bprefix)]

        for mi in range(1, n_models):
            p_i = solved_block_perms[(mi, bprefix)]
            act_m0 = _get_pair_corr(pair_corrs, tkey, mi, 0)[p_i, p_0].float()
            w1_m0 = (w1_n[mi] * w1_n[0]).sum(dim=1)
            w2_m0 = (w2_n[mi] * w2_n[0]).sum(dim=1)
            sw = 0.5 * (w1_m0 + w2_m0)
            sc = 0.25 * act_m0 + 0.75 * sw

            # Estimate healthy Gaussian spread from upper half [q50, q75] (immune to corrupted left tail!)
            med_sw = float(sw.median().item())
            q75_sw = float(torch.quantile(sw, 0.75).item())
            sig_sw = max(0.028, (q75_sw - med_sw) / 0.6745)

            med_sc = float(sc.median().item())
            q75_sc = float(torch.quantile(sc, 0.75).item())
            sig_sc = max(0.028, (q75_sc - med_sc) / 0.6745)

            is_bad = ((sw < med_sw - 4.0 * sig_sw) & (sw < 0.50 * med_sw)) | (
                (sc < med_sc - 4.3 * sig_sc) & (sw < 0.55 * med_sw)
            )
            # Block-level confirmation gate: require bimodal corrupted cluster (>= 5% of block channels)
            if int(is_bad.sum().item()) < max(4, int(0.05 * dim)):
                is_bad = torch.zeros_like(is_bad)

            block_healthy[(mi, bprefix)] = ~is_bad

    return block_healthy


@torch.no_grad()
def _solve_multipass_perm_and_align(
    base_sds: list[dict[str, torch.Tensor]],
    subsets: list[list[int]],
    pair_corrs: dict[str, dict[tuple[int, int], torch.Tensor]],
    rms_dict: dict[str, list[torch.Tensor]] | None = None,
    *,
    return_perms: bool = False,
):
    """Exact-canonicalized activation init + direct-to-reference BN-folded W_eff Git Re-Basin + outlier rejection."""
    n_models = len(base_sds)
    sds = [_exact_canonicalize_sd(sd) for sd in base_sds]

    sp: dict[tuple[int, str], torch.Tensor] = {
        (0, st["name"]): torch.arange(st["dim"], dtype=torch.long) for st in STREAMS
    }
    bp_map: dict[tuple[int, str], torch.Tensor] = {
        (0, bp): torch.arange(dim, dtype=torch.long) for bp, dim in BLOCKS
    }

    # Pass 1: Native-domain activation correlation + overlap FC initialization
    for mi in range(1, n_models):
        sd = sds[mi]
        for st in STREAMS:
            sname = st["name"]
            c_agg = torch.zeros(st["dim"], st["dim"], dtype=torch.float64)
            for pm in range(mi):
                pp = sp[(pm, sname)]
                wp = 2.5 if pm == mi - 1 else 1.0
                for t in st["taps"]:
                    c_agg += wp * pair_corrs[t][(pm, mi)][pp]
                if st["in_fc"]:
                    ov = [c for c in subsets[mi] if c in subsets[pm]]
                    if ov:
                        w_p = F.normalize(
                            sds[pm]["fc.weight"][ov].double(), dim=0, eps=1e-8
                        )
                        w_c = F.normalize(sd["fc.weight"][ov].double(), dim=0, eps=1e-8)
                        c_agg += 2.0 * (w_p.T @ w_c)
            _, ci = linear_sum_assignment((-c_agg).numpy())
            p = torch.as_tensor(ci, dtype=torch.long)
            sp[(mi, sname)] = p
            _apply_stream_perm(sd, st, p)

        for bprefix, dim in BLOCKS:
            c_agg = torch.zeros(dim, dim, dtype=torch.float64)
            for pm in range(mi):
                wp = 3.0 if pm == 0 else 1.0
                c_agg += (
                    wp * pair_corrs[f"{bprefix}.mid"][(pm, mi)][bp_map[(pm, bprefix)]]
                )
            _, ci = linear_sum_assignment((-c_agg).numpy())
            p = torch.as_tensor(ci, dtype=torch.long)
            bp_map[(mi, bprefix)] = p
            _apply_block_perm(sd, bprefix, p)

    block_healthy = _detect_functional_outliers(sds, bp_map, pair_corrs)

    # Pass 2: Iterative direct-to-reference BN-folded W_eff Git Re-Basin with corrupted-channel masking
    for _refine_iter in range(15):
        changed = False
        for mi in range(1, n_models):
            sd = sds[mi]
            for st in STREAMS:
                sname, dim = st["name"], st["dim"]
                p_cur = sp[(mi, sname)]
                c_agg = torch.zeros(dim, dim, dtype=torch.float64)

                for cname in st["out_convs"]:
                    bname = CONV_TO_BN[cname]
                    w_refs = [
                        _get_folded_weff(sds[0], cname, bname)[0].double() * 2.0
                    ] + [
                        _get_folded_weff(sds[mj], cname, bname)[0].double()
                        for mj in range(1, n_models)
                        if mj != mi
                    ]
                    w_cur = _get_folded_weff(sd, cname, bname)[0].double()
                    if cname.endswith(".conv2"):
                        bp_c = cname[:-6]
                        h_all = torch.ones(w_cur.shape[1], dtype=torch.bool)
                        for mj in range(n_models):
                            h_all &= block_healthy[(mj, bp_c)]
                        if h_all.any():
                            w_refs = [w[:, h_all] for w in w_refs]
                            w_cur = w_cur[:, h_all]
                    w_ref = sum(w_refs)
                    c_agg += (
                        F.normalize(w_ref.flatten(1), dim=1, eps=1e-8)
                        @ F.normalize(w_cur.flatten(1), dim=1, eps=1e-8).T
                    )

                for cname in st["in_convs"]:
                    bname = CONV_TO_BN[cname]
                    w_refs = [
                        _get_folded_weff(sds[0], cname, bname)[0].double() * 2.0
                    ] + [
                        _get_folded_weff(sds[mj], cname, bname)[0].double()
                        for mj in range(1, n_models)
                        if mj != mi
                    ]
                    w_cur = _get_folded_weff(sd, cname, bname)[0].double()
                    if cname.endswith(".conv1") and cname != "conv1":
                        bp_c = cname[:-6]
                        h_all = torch.ones(w_cur.shape[0], dtype=torch.bool)
                        for mj in range(n_models):
                            h_all &= block_healthy[(mj, bp_c)]
                        if h_all.any():
                            w_refs = [w[h_all] for w in w_refs]
                            w_cur = w_cur[h_all]
                    w_ref = sum(w_refs)
                    c_agg += (
                        F.normalize(w_ref.transpose(0, 1).flatten(1), dim=1, eps=1e-8)
                        @ F.normalize(
                            w_cur.transpose(0, 1).flatten(1), dim=1, eps=1e-8
                        ).T
                    )

                if st["in_fc"]:
                    for mj in range(n_models):
                        if mj == mi:
                            continue
                        ov = [c for c in subsets[mi] if c in subsets[mj]]
                        if ov:
                            w_r = F.normalize(
                                sds[mj]["fc.weight"][ov].double(), dim=0, eps=1e-8
                            )
                            w_c = F.normalize(
                                sd["fc.weight"][ov].double(), dim=0, eps=1e-8
                            )
                            c_agg += 0.8 * (w_r.T @ w_c)

                _, ci = linear_sum_assignment((-c_agg).numpy())
                dp = torch.as_tensor(ci, dtype=torch.long)
                if not torch.equal(dp, torch.arange(dim, dtype=torch.long)):
                    changed = True
                    sp[(mi, sname)] = p_cur[dp]
                    _apply_stream_perm(sd, st, dp)

            for bprefix, dim in BLOCKS:
                p_cur = bp_map[(mi, bprefix)]
                w1_ref = torch.zeros_like(
                    sd[f"{bprefix}.conv1.weight"], dtype=torch.float64
                )
                w2_ref = torch.zeros_like(
                    sd[f"{bprefix}.conv2.weight"], dtype=torch.float64
                )
                denom = torch.zeros(dim, dtype=torch.float64)
                for mj in range(n_models):
                    if mj == mi:
                        continue
                    h_j = block_healthy[(mj, bprefix)].double()
                    wp = 2.0 if mj == 0 else 1.0
                    w1_ref += (wp * h_j).view(dim, 1, 1, 1) * _get_folded_weff(
                        sds[mj], f"{bprefix}.conv1", f"{bprefix}.bn1"
                    )[0].double()
                    w2_ref += (wp * h_j).view(1, dim, 1, 1) * _get_folded_weff(
                        sds[mj], f"{bprefix}.conv2", f"{bprefix}.bn2"
                    )[0].double()
                    denom += wp * h_j
                vd = denom > 0.5
                w1_ref[vd] /= denom[vd].view(-1, 1, 1, 1)
                w2_ref[:, vd] /= denom[vd].view(1, -1, 1, 1)
                w1_cur = _get_folded_weff(sd, f"{bprefix}.conv1", f"{bprefix}.bn1")[
                    0
                ].double()
                w2_cur = _get_folded_weff(sd, f"{bprefix}.conv2", f"{bprefix}.bn2")[
                    0
                ].double()
                c_agg = (
                    F.normalize(w1_ref.flatten(1), dim=1, eps=1e-8)
                    @ F.normalize(w1_cur.flatten(1), dim=1, eps=1e-8).T
                    + F.normalize(w2_ref.transpose(0, 1).flatten(1), dim=1, eps=1e-8)
                    @ F.normalize(w2_cur.transpose(0, 1).flatten(1), dim=1, eps=1e-8).T
                )
                _, ci = linear_sum_assignment((-c_agg).numpy())
                dp = torch.as_tensor(ci, dtype=torch.long)
                if not torch.equal(dp, torch.arange(dim, dtype=torch.long)):
                    changed = True
                    bp_map[(mi, bprefix)] = p_cur[dp]
                    _apply_block_perm(sd, bprefix, dp)

        block_healthy = _detect_functional_outliers(sds, bp_map, pair_corrs)
        if not changed:
            break

    if return_perms:
        return sds, block_healthy, sp
    return sds, block_healthy


@torch.no_grad()
def _build_repaired_aligned_specialists(
    aligned_sds: list[dict[str, torch.Tensor]],
    raw_canon_sds: list[dict[str, torch.Tensor]],
    block_healthy: dict[tuple[int, str], torch.Tensor],
    solved_stream_perms: dict[tuple[int, str], torch.Tensor],
) -> tuple[list[dict[str, torch.Tensor]], list[dict[str, torch.Tensor]]]:
    """Repair flagged corrupted block channels on both folded and native-conv1 aligned specialist copies."""
    n_models = len(aligned_sds)
    rep_folded: list[dict[str, torch.Tensor]] = []
    rep_native: list[dict[str, torch.Tensor]] = []

    for mi in range(n_models):
        sd_f = {k: v.clone() for k, v in aligned_sds[mi].items()}
        for bprefix, dim in BLOCKS:
            bad = ~block_healthy[(mi, bprefix)]
            if not bad.any():
                continue
            hmask = torch.stack(
                [block_healthy[(mj, bprefix)] for mj in range(n_models)], dim=0
            ).float()
            den = hmask.sum(dim=0).clamp_min(1.0)
            w1_cons = (
                torch.stack(
                    [
                        aligned_sds[mj][f"{bprefix}.conv1.weight"]
                        for mj in range(n_models)
                    ],
                    dim=0,
                )
                * hmask.view(n_models, dim, 1, 1, 1)
            ).sum(dim=0) / den.view(dim, 1, 1, 1)
            w2_cons = (
                torch.stack(
                    [
                        aligned_sds[mj][f"{bprefix}.conv2.weight"]
                        for mj in range(n_models)
                    ],
                    dim=0,
                )
                * hmask.view(n_models, 1, dim, 1, 1)
            ).sum(dim=0) / den.view(1, dim, 1, 1)
            sd_f[f"{bprefix}.conv1.weight"][bad] = w1_cons[bad]
            sd_f[f"{bprefix}.conv2.weight"][:, bad] = w2_cons[:, bad]
            for attr in ("weight", "bias", "running_mean", "running_var"):
                key = f"{bprefix}.bn1.{attr}"
                cons = (
                    torch.stack([aligned_sds[mj][key] for mj in range(n_models)], dim=0)
                    * hmask
                ).sum(dim=0) / den
                sd_f[key][bad] = cons[bad]
        rep_folded.append(sd_f)

        sd_n = {k: v.clone() for k, v in sd_f.items()}
        if mi > 0:
            p_s0 = solved_stream_perms[(mi, "s0")]
            rc = raw_canon_sds[mi]
            sd_n["conv1.weight"] = rc["conv1.weight"][p_s0]
            for attr in ("weight", "bias", "running_mean", "running_var"):
                sd_n[f"bn1.{attr}"] = rc[f"bn1.{attr}"][p_s0]
        rep_native.append(sd_n)

    return rep_folded, rep_native


# ============================================================================
# Stage 4: BN-Folded RegMean, Sequential REPAIR & Layer3-4 Feature Alignment
# ============================================================================


@torch.no_grad()
def _collect_gram_targets_and_teacher(
    template_model: nn.Module,
    rep_sds_native: list[dict[str, torch.Tensor]],
    thetas: list[np.ndarray | None],
    block_healthy: dict[tuple[int, str], torch.Tensor],
    mw_vec: torch.Tensor,
    sharp_w: torch.Tensor,
    x_clean_aug: torch.Tensor,
    n_gram: int,
    n_l3: int,
    device: torch.device,
) -> tuple[
    dict[str, list[torch.Tensor]],
    dict[str, list[torch.Tensor]],
    dict[str, list[torch.Tensor]],
    dict[str, torch.Tensor],
    dict[str, torch.Tensor],
    list[torch.Tensor],
]:
    """Single-pass per repaired native specialist collecting Gram matrices, post-BN stats, L3/L4 targets, and logits."""
    n_models = len(rep_sds_native)
    gram_dict: dict[str, list[torch.Tensor]] = {cname: [] for cname, _ in CONV_BN_PAIRS}
    post_mu: dict[str, list[torch.Tensor]] = {bname: [] for _, bname in CONV_BN_PAIRS}
    post_std: dict[str, list[torch.Tensor]] = {bname: [] for _, bname in CONV_BN_PAIRS}

    t_dev = device if device.type == "cuda" else torch.device("cpu")
    l3_targets = {
        k: torch.zeros(n_l3, 256, 8, 8, dtype=torch.float16, device=t_dev)
        for k in ("30_bn1", "30_bn2", "30_sc", "31_bn1", "31_bn2")
    }
    l4_targets = {
        k: torch.zeros(
            x_clean_aug.shape[0], 512, 4, 4, dtype=torch.float16, device=t_dev
        )
        for k in ("40_bn1", "40_bn2", "40_sc", "41_bn1", "41_bn2")
    }
    native_logits_aug: list[torch.Tensor] = []

    def _get_wc(bn: str, c_out: int) -> torch.Tensor:
        mw = sharp_w if bn == "bn1" else mw_vec
        if bn.endswith(".bn1"):
            hm = torch.stack(
                [block_healthy[(mj, bn[:-4])] for mj in range(n_models)], dim=0
            ).float()
            w_c = hm * mw.view(n_models, 1)
            return w_c / w_c.sum(dim=0, keepdim=True).clamp_min(1e-6)
        return mw.view(n_models, 1).repeat(1, c_out)

    for mi in range(n_models):
        m_nat = copy.deepcopy(template_model).to(device)
        m_nat.load_state_dict(rep_sds_native[mi], strict=True)
        m_nat.eval()

        # Pass A (first n_gram images): Gram matrices & post-BN stats via hooks
        g_acc: dict[str, torch.Tensor] = {}
        g_cnt: dict[str, int] = {}
        pm_acc: dict[str, torch.Tensor] = {}
        ps_acc: dict[str, torch.Tensor] = {}
        p_cnt: dict[str, int] = {}
        hooks = []

        def _mk_c(
            cn: str,
            mod: nn.Conv2d,
            _g_acc: dict = g_acc,
            _g_cnt: dict = g_cnt,
        ):
            ks, st, pd = mod.kernel_size[0], mod.stride[0], mod.padding[0]
            D = mod.in_channels * ks * ks
            _g_acc[cn] = torch.zeros(D, D, dtype=torch.float32, device=device)
            _g_cnt[cn] = 0

            def _h(m_, inp, out):
                xi = inp[0]
                if ks == 1 and st == 1 and pd == 0:
                    U = xi.permute(0, 2, 3, 1).reshape(-1, D)
                else:
                    U = (
                        F.unfold(xi, kernel_size=ks, stride=st, padding=pd)
                        .permute(0, 2, 1)
                        .reshape(-1, D)
                    )
                _g_acc[cn].addmm_(U.T, U)
                _g_cnt[cn] += int(U.shape[0])

            return _h

        def _mk_b(
            bn: str,
            mod: nn.BatchNorm2d,
            _pm_acc: dict = pm_acc,
            _ps_acc: dict = ps_acc,
            _p_cnt: dict = p_cnt,
        ):
            C = mod.num_features
            _pm_acc[bn] = torch.zeros(C, dtype=torch.float64, device=device)
            _ps_acc[bn] = torch.zeros(C, dtype=torch.float64, device=device)
            _p_cnt[bn] = 0

            def _h(m_, inp, out):
                y = out.double()
                _pm_acc[bn] += y.sum(dim=(0, 2, 3))
                _ps_acc[bn] += (y * y).sum(dim=(0, 2, 3))
                _p_cnt[bn] += int(y.shape[0] * y.shape[2] * y.shape[3])

            return _h

        nm = dict(m_nat.named_modules())
        for cn, bn in CONV_BN_PAIRS:
            if cn != "conv1":
                hooks.append(nm[cn].register_forward_hook(_mk_c(cn, nm[cn])))
            hooks.append(nm[bn].register_forward_hook(_mk_b(bn, nm[bn])))

        wm = float(mw_vec[mi].item())
        w30_1 = _get_wc("layer3.0.bn1", 256)[mi].view(1, 256, 1, 1).to(device)
        w31_1 = _get_wc("layer3.1.bn1", 256)[mi].view(1, 256, 1, 1).to(device)
        lg_list: list[torch.Tensor] = []

        try:
            i = 0
            n_tot = int(x_clean_aug.shape[0])
            while i < n_tot:
                if i >= n_gram and hooks:
                    for h in hooks:
                        h.remove()
                    hooks.clear()
                bs = 256 if hooks else 512
                e = min(i + bs, n_tot)
                if hooks and e > n_gram:
                    e = n_gram

                xb = _apply_isp_transform(x_clean_aug[i:e].to(device), thetas[mi])
                xn = (xb - m_nat.input_mean) / m_nat.input_std
                h2 = m_nat.layer2(m_nat.layer1(F.relu(m_nat.bn1(m_nat.conv1(xn)))))

                c0, c1 = m_nat.layer3[0], m_nat.layer3[1]
                u30_1 = c0.bn1(c0.conv1(h2))
                u30_2 = c0.bn2(c0.conv2(F.relu(u30_1)))
                u30_s = c0.shortcut(h2)
                h30 = F.relu(u30_2 + u30_s)
                u31_1 = c1.bn1(c1.conv1(h30))
                u31_2 = c1.bn2(c1.conv2(F.relu(u31_1)))
                h3 = F.relu(u31_2 + h30)

                if i < n_l3:
                    e3 = min(e, n_l3)
                    k3 = e3 - i
                    l3_targets["30_bn1"][i:e3].add_(
                        (u30_1[:k3] * w30_1).to(t_dev, dtype=torch.float16)
                    )
                    l3_targets["30_bn2"][i:e3].add_(
                        (wm * u30_2[:k3]).to(t_dev, dtype=torch.float16)
                    )
                    l3_targets["30_sc"][i:e3].add_(
                        (wm * u30_s[:k3]).to(t_dev, dtype=torch.float16)
                    )
                    l3_targets["31_bn1"][i:e3].add_(
                        (u31_1[:k3] * w31_1).to(t_dev, dtype=torch.float16)
                    )
                    l3_targets["31_bn2"][i:e3].add_(
                        (wm * u31_2[:k3]).to(t_dev, dtype=torch.float16)
                    )

                b0, b1 = m_nat.layer4[0], m_nat.layer4[1]
                u40_1 = b0.bn1(b0.conv1(h3))
                u40_2 = b0.bn2(b0.conv2(F.relu(u40_1)))
                u40_s = b0.shortcut(h3)
                h40 = F.relu(u40_2 + u40_s)
                u41_1 = b1.bn1(b1.conv1(h40))
                u41_2 = b1.bn2(b1.conv2(F.relu(u41_1)))
                h41 = F.relu(u41_2 + h40)
                lg_list.append(
                    m_nat.fc(F.adaptive_avg_pool2d(h41, (1, 1)).flatten(1))
                    .float()
                    .cpu()
                )

                l4_targets["40_bn1"][i:e].add_(
                    (wm * u40_1).to(t_dev, dtype=torch.float16)
                )
                l4_targets["40_bn2"][i:e].add_(
                    (wm * u40_2).to(t_dev, dtype=torch.float16)
                )
                l4_targets["40_sc"][i:e].add_(
                    (wm * u40_s).to(t_dev, dtype=torch.float16)
                )
                l4_targets["41_bn1"][i:e].add_(
                    (wm * u41_1).to(t_dev, dtype=torch.float16)
                )
                l4_targets["41_bn2"][i:e].add_(
                    (wm * u41_2).to(t_dev, dtype=torch.float16)
                )
                i = e
        finally:
            for h in hooks:
                h.remove()

        native_logits_aug.append(torch.cat(lg_list, dim=0))
        for cn, bn in CONV_BN_PAIRS:
            if cn != "conv1":
                gram_dict[cn].append((g_acc[cn] / max(1, g_cnt[cn])).cpu())
            mu = (pm_acc[bn] / max(1, p_cnt[bn])).float().cpu()
            var = (
                (ps_acc[bn] / max(1, p_cnt[bn])) - mu.double().to(device) ** 2
            ).clamp_min(1e-6)
            post_mu[bn].append(mu)
            post_std[bn].append(torch.sqrt(var).float().cpu())
        del g_acc, pm_acc, ps_acc, m_nat
        if device.type == "cuda":
            torch.cuda.empty_cache()

    # Clean conv1 Gram matrix (27x27)
    g_c1 = torch.zeros(27, 27, dtype=torch.float32, device=device)
    c1_cnt = 0
    for i in range(0, n_gram, 256):
        xn = (
            x_clean_aug[i : min(i + 256, n_gram)].to(device) - template_model.input_mean
        ) / template_model.input_std
        U = (
            F.unfold(xn, kernel_size=3, stride=1, padding=1)
            .permute(0, 2, 1)
            .reshape(-1, 27)
        )
        g_c1.addmm_(U.T, U)
        c1_cnt += int(U.shape[0])
    g_c1 = (g_c1 / max(1, c1_cnt)).cpu()
    gram_dict["conv1"] = [g_c1.clone() for _ in range(n_models)]

    return gram_dict, post_mu, post_std, l3_targets, l4_targets, native_logits_aug


@torch.no_grad()
def _solve_bn_folded_regmean(
    rep_sds_folded: list[dict[str, torch.Tensor]],
    gram_dict: dict[str, list[torch.Tensor]],
    block_healthy: dict[tuple[int, str], torch.Tensor],
    mw_vec: torch.Tensor,
    sharp_w: torch.Tensor,
    device: torch.device,
    alpha_diag: float = 0.70,
) -> tuple[dict[str, torch.Tensor], dict[str, torch.Tensor]]:
    """Closed-form BN-folded effective-weight RegMean across all 20 Conv-BN pairs."""
    n_models = len(rep_sds_folded)
    W_regmean: dict[str, torch.Tensor] = {}
    B_regmean: dict[str, torch.Tensor] = {}

    for cname, bname in CONV_BN_PAIRS:
        mw = sharp_w if cname == "conv1" else mw_vec
        w_effs, b_effs = [], []
        for mi in range(n_models):
            we, be = _get_folded_weff(rep_sds_folded[mi], cname, bname)
            w_effs.append(we)
            b_effs.append(be)

        W_stack = torch.stack(w_effs, dim=0)
        B_stack = torch.stack(b_effs, dim=0)
        C_out = W_stack.shape[1]
        D = W_stack[0].numel() // C_out
        W_flat = W_stack.reshape(n_models, C_out, D)

        ch_mw = mw.view(n_models, 1).repeat(1, C_out)
        if cname.endswith(".conv1") and cname != "conv1":
            hm = torch.stack(
                [block_healthy[(mi, cname[:-6])] for mi in range(n_models)], dim=0
            ).float()
            ch_mw = ch_mw * hm
            ch_mw = ch_mw / ch_mw.sum(dim=0, keepdim=True).clamp_min(1e-6)

        Gs = []
        for mi in range(n_models):
            G = gram_dict[cname][mi].to(device, dtype=torch.float64)
            tr_s = float(torch.trace(G).item()) / float(D)
            G = G / max(tr_s, 1e-8)
            G_reg = (1.0 - alpha_diag) * G + alpha_diag * torch.diag(torch.diagonal(G))
            G_reg.diagonal().add_(1e-3)
            Gs.append(G_reg)

        W_out = torch.zeros(C_out, D, dtype=torch.float32)
        patterns: dict[tuple[float, ...], list[int]] = {}
        for c in range(C_out):
            key = tuple(round(float(ch_mw[mi, c].item()), 4) for mi in range(n_models))
            patterns.setdefault(key, []).append(c)

        for key, ch_list in patterns.items():
            idx_c = torch.tensor(ch_list, dtype=torch.long)
            G_sum = sum(key[mi] * Gs[mi] for mi in range(n_models) if key[mi] > 0.0)
            RHS = sum(
                key[mi] * (W_flat[mi, idx_c].to(device, dtype=torch.float64) @ Gs[mi])
                for mi in range(n_models)
                if key[mi] > 0.0
            )
            W_out[idx_c] = torch.linalg.solve(G_sum, RHS.T).T.float().cpu()
        del Gs

        W_regmean[cname] = W_out.reshape(W_stack.shape[1:])
        B_regmean[bname] = (B_stack * ch_mw).sum(dim=0)

    return W_regmean, B_regmean


# ============================================================================
# Stage 5: Overlap-Anchored Teacher Stitching & Shift-Robust Ridge FC Head
# ============================================================================


@torch.no_grad()
def _stitch_overlap_anchored_teacher(
    native_logits_aug: list[torch.Tensor],
    subsets: list[list[int]],
) -> torch.Tensor:
    """Overlap-anchored variance-preserving 100-class teacher logit synthesis."""
    n_models = len(native_logits_aug)
    z_st = [l.clone() for l in native_logits_aug]
    for mi in range(n_models):
        st = subsets[mi]
        z_st[mi][:, st] = z_st[mi][:, st] - z_st[mi][:, st].mean(dim=1, keepdim=True)

    for mi in range(1, n_models):
        ov = [c for c in subsets[mi] if c in subsets[mi - 1]]
        a_p = z_st[mi - 1][:, ov]
        a_c = z_st[mi][:, ov]
        sc = float(
            (
                (a_p - a_p.mean(dim=1, keepdim=True)).std()
                / (a_c - a_c.mean(dim=1, keepdim=True)).std().clamp_min(1e-4)
            ).item()
        )
        z_st[mi] = (
            z_st[mi] * sc
            + (z_st[mi - 1][:, ov] - z_st[mi][:, ov] * sc)
            .median(dim=1, keepdim=True)
            .values
        )

    T_ov = torch.zeros(z_st[0].shape[0], NUM_CLASSES, dtype=torch.float32)
    for c in range(NUM_CLASSES):
        owners = [mi for mi, sub in enumerate(subsets) if c in sub]
        if len(owners) == 1:
            T_ov[:, c] = z_st[owners[0]][:, c]
        else:
            vals = [z_st[mi][:, c] for mi in owners]
            avg = sum(vals) / float(len(vals))
            target_s = sum(float(v.std().clamp_min(1e-4).item()) for v in vals) / float(
                len(vals)
            )
            cur_s = float(avg.std().clamp_min(1e-4).item())
            mu_c = avg.mean()
            T_ov[:, c] = (avg - mu_c) * (target_s / cur_s) + mu_c

    T_ov = T_ov - T_ov.mean(dim=1, keepdim=True)
    return T_ov


@torch.no_grad()
def _fit_shift_robust_fc_head(
    aligned_sds: list[dict[str, torch.Tensor]],
    subsets: list[list[int]],
    H_clean: torch.Tensor,
    H_shift: torch.Tensor,
    T_clean: torch.Tensor,
    idx_tgt_sh: torch.Tensor,
    *,
    shift_w: float = 0.70,
    lam_fc: float = 1500.0,
    target_clean_conf: float = 0.62,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Aligned specialist head prior + shift-robust multi-view Ridge + equal-prior bias + temperature calib."""
    n_models = len(aligned_sds)
    head_w = [sd["fc.weight"].clone().float() for sd in aligned_sds]
    head_b = [sd["fc.bias"].clone().float() for sd in aligned_sds]

    for mi in range(1, n_models):
        ov = [c for c in subsets[mi] if c in subsets[mi - 1]]
        if ov:
            n_prev = head_w[mi - 1][ov].norm(dim=1).mean().item()
            n_cur = head_w[mi][ov].norm(dim=1).mean().item()
            sc = max(0.5, min(2.0, n_prev / max(n_cur, 1e-6)))
            head_w[mi] = head_w[mi] * sc
            head_b[mi] = head_b[mi] * sc
            head_b[mi] = head_b[mi] + float(
                (head_b[mi - 1][ov] - head_b[mi][ov]).mean().item()
            )

    W_p = torch.zeros(NUM_CLASSES, 512, dtype=torch.float32)
    b_p = torch.zeros(NUM_CLASSES, dtype=torch.float32)
    for c in range(NUM_CLASSES):
        owners = [mi for mi, sub in enumerate(subsets) if c in sub]
        wa = sum(head_w[mi][c] for mi in owners) / float(len(owners))
        tn = sum(float(head_w[mi][c].norm().item()) for mi in owners) / float(
            len(owners)
        )
        W_p[c] = wa * (tn / float(wa.norm().clamp_min(1e-6).item()))
        b_p[c] = sum(head_b[mi][c] for mi in owners) / float(len(owners))

    pr = H_clean @ W_p.T + b_p.unsqueeze(0)
    a_g = max(
        0.3,
        min(
            3.0,
            float(
                (
                    (T_clean - T_clean.mean(dim=1, keepdim=True)).std()
                    / (pr - pr.mean(dim=1, keepdim=True)).std().clamp_min(1e-4)
                ).item()
            ),
        ),
    )
    W_p = W_p * a_g
    b_p = b_p * a_g
    b_p = b_p - b_p.mean()

    H_all = torch.cat([H_clean, H_shift], dim=0)
    T_all = torch.cat([T_clean, T_clean[idx_tgt_sh]], dim=0)
    sw_all = torch.cat(
        [torch.ones(H_clean.shape[0]), torch.full((H_shift.shape[0],), shift_w)], dim=0
    )

    sw = torch.sqrt(sw_all.double()).unsqueeze(1)
    H64 = H_all.double()
    R64 = (T_all - (H_all @ W_p.T + b_p.unsqueeze(0))).double()
    X = torch.cat([H64, torch.ones(H64.shape[0], 1, dtype=torch.float64)], dim=1)
    Xw = X * sw
    Rw = R64 * sw

    reg = torch.zeros(513, 513, dtype=torch.float64)
    reg[:512, :512] = torch.eye(512, dtype=torch.float64) * lam_fc
    reg[512, 512] = 2.0
    Delta = torch.linalg.solve(Xw.T @ Xw + reg, Xw.T @ Rw)

    W_f = (W_p.double() + Delta[:512].T).float()
    b_f = (b_p.double() + Delta[512]).float()

    # Equal-prior bias balancing on clean unlabeled features
    lg_c = H_clean @ W_f.T
    for _ in range(25):
        marg = F.softmax(lg_c + b_f.unsqueeze(0), dim=1).mean(dim=0).clamp_min(1e-6)
        b_f = b_f - 0.5 * torch.log(marg * float(NUM_CLASSES))
        b_f = b_f - b_f.mean()

    # Temperature calibration for low shifted ECE
    lg_c0 = lg_c + b_f.unsqueeze(0)
    lo_t, hi_t = 0.15, 2.50
    for _ in range(20):
        mid = 0.5 * (lo_t + hi_t)
        if (
            float(F.softmax(lg_c0 * mid, dim=1).max(dim=1).values.mean().item())
            > target_clean_conf
        ):
            hi_t = mid
        else:
            lo_t = mid
    ts = 0.5 * (lo_t + hi_t)
    return W_f * ts, b_f * ts


# ============================================================================
# Backward-Compatible Helpers (used by calibration / ablation harness)
# ============================================================================


@torch.no_grad()
def _synthesize_unified_teacher_logits(
    models: list[nn.Module],
    thetas: list[np.ndarray | None],
    subsets: list[list[int]],
    x_aug: torch.Tensor,
    device: torch.device,
    batch_size: int = 128,
) -> tuple[torch.Tensor, torch.Tensor]:
    n = x_aug.shape[0]
    raw_logits = []
    for mi, m in enumerate(models):
        m.eval()
        outs = [
            m(_apply_isp_transform(x_aug[i : i + batch_size].to(device), thetas[mi]))
            .float()
            .cpu()
            for i in range(0, n, batch_size)
        ]
        raw_logits.append(torch.cat(outs, dim=0))
    T = _stitch_overlap_anchored_teacher(raw_logits, subsets)
    sw = F.softmax(T, dim=1).max(dim=1).values.clamp(0.25, 1.0)
    return T, sw


@torch.no_grad()
def _fuse_backbones(
    aligned_sds: list[dict[str, torch.Tensor]],
    block_healthy: dict[tuple[int, str], torch.Tensor],
    subsets: list[list[int]],
    thetas: list[np.ndarray | None] | None = None,
) -> dict[str, torch.Tensor]:
    """Coverage-balanced fusion of aligned backbones excluding functionally corrupted channels."""
    n_models = len(aligned_sds)
    m_weights = (
        torch.tensor([0.35, 0.15, 0.15, 0.35], dtype=torch.float32)
        if n_models == 4
        else torch.full((n_models,), 1.0 / n_models)
    )
    fused: dict[str, torch.Tensor] = {}
    for k, v0 in aligned_sds[0].items():
        if not v0.is_floating_point():
            fused[k] = v0.clone()
        else:
            fused[k] = sum(
                float(m_weights[mi].item()) * aligned_sds[mi][k]
                for mi in range(n_models)
            )
    if thetas is not None:
        sharp_w = torch.tensor(
            [
                float(m_weights[mi].item())
                / (
                    1.0
                    + 4.0
                    * (float(thetas[mi][13]) ** 2 if thetas[mi] is not None else 0.0)
                )
                for mi in range(n_models)
            ],
            dtype=torch.float32,
        )
        sharp_w = sharp_w / sharp_w.sum().clamp_min(1e-6)
        fused["conv1.weight"] = sum(
            float(sharp_w[mi].item()) * aligned_sds[mi]["conv1.weight"]
            for mi in range(n_models)
        )
        for attr in ("weight", "bias", "running_mean", "running_var"):
            key = f"bn1.{attr}"
            fused[key] = sum(
                float(sharp_w[mi].item()) * aligned_sds[mi][key]
                for mi in range(n_models)
            )
    for bprefix, dim in BLOCKS:
        hmask = torch.stack(
            [block_healthy[(mi, bprefix)] for mi in range(n_models)], dim=0
        ).float()
        wmask = hmask * m_weights.view(n_models, 1)
        denom = wmask.sum(dim=0).clamp_min(1e-6)
        fused[f"{bprefix}.conv1.weight"] = (
            torch.stack([sd[f"{bprefix}.conv1.weight"] for sd in aligned_sds], dim=0)
            * wmask.view(n_models, dim, 1, 1, 1)
        ).sum(dim=0) / denom.view(dim, 1, 1, 1)
        for attr in ("weight", "bias", "running_mean", "running_var"):
            key = f"{bprefix}.bn1.{attr}"
            fused[key] = (
                torch.stack([sd[key] for sd in aligned_sds], dim=0) * wmask
            ).sum(dim=0) / denom
        fused[f"{bprefix}.conv2.weight"] = (
            torch.stack([sd[f"{bprefix}.conv2.weight"] for sd in aligned_sds], dim=0)
            * wmask.view(n_models, 1, dim, 1, 1)
        ).sum(dim=0) / denom.view(1, dim, 1, 1)
    return fused


@torch.no_grad()
def _multipass_repair_bn_stats(
    template_model: nn.Module,
    fused_sd: dict[str, torch.Tensor],
    x_aug: torch.Tensor,
    device: torch.device,
    batch_size: int = 128,
) -> tuple[dict[str, torch.Tensor], torch.Tensor]:
    m = copy.deepcopy(template_model).to(device)
    m.load_state_dict(fused_sd, strict=True)
    m.train()
    for mod in m.modules():
        if isinstance(mod, nn.BatchNorm2d):
            mod.reset_running_stats()
            mod.momentum = None
    for i in range(0, x_aug.shape[0], batch_size):
        _ = m(x_aug[i : i + batch_size].to(device))
    for mod in m.modules():
        if isinstance(mod, nn.BatchNorm2d):
            mod.momentum = 0.1
    m.eval()
    feats = []
    for i in range(0, x_aug.shape[0], batch_size):
        xb = x_aug[i : i + batch_size].to(device)
        xn = (xb - m.input_mean) / m.input_std
        h = m.layer4(m.layer3(m.layer2(m.layer1(F.relu(m.bn1(m.conv1(xn)))))))
        feats.append(F.adaptive_avg_pool2d(h, (1, 1)).flatten(1).cpu())
    H = torch.cat(feats, dim=0)
    repaired_sd = {
        k: (
            v.detach().cpu().float() if v.is_floating_point() else v.detach().cpu()
        ).clone()
        for k, v in m.state_dict().items()
    }
    return repaired_sd, H


@torch.no_grad()
def _calibrate_unified_head(
    aligned_sds: list[dict[str, torch.Tensor]],
    subsets: list[list[int]],
    H: torch.Tensor,
    T: torch.Tensor,
    sample_w: torch.Tensor,
) -> tuple[torch.Tensor, torch.Tensor]:
    idx_empty = torch.zeros(0, dtype=torch.long)
    return _fit_shift_robust_fc_head(
        aligned_sds,
        subsets,
        H,
        H[:0],
        T,
        idx_empty,
        shift_w=0.0,
        lam_fc=500.0,
        target_clean_conf=0.58,
    )


# ============================================================================
# Main Entrypoint: align_and_fuse
# ============================================================================


@torch.no_grad()
def align_and_fuse(
    models: list[nn.Module],
    model_class_subsets: list[list[int]],
    unlabeled_images: torch.Tensor,
) -> dict[str, torch.Tensor]:
    """Zero-gradient cross-domain canonicalization, exact algebraic gauge canonicalization,
    direct-to-ref Git Re-Basin, adaptive functional-outlier repair, BN-folded RegMean +
    sequential REPAIR + Layer3-4 feature alignment, and shift-robust Ridge FC fusion."""
    device = next(models[0].parameters()).device
    n_models = len(models)
    for m in models:
        m.eval()

    x_cal = unlabeled_images.detach().cpu().float()
    n_base = int(x_cal.shape[0])
    x_flip = torch.flip(x_cal, dims=[3])
    x_fold = torch.cat([x_cal, x_flip], dim=0)

    # 12 clean geometric views + 6 diverse mild photometric/blur/noise views for shift robustness
    x_pad = F.pad(x_cal, (1, 1, 1, 1), mode="reflect")
    x_pad2 = F.pad(x_cal, (2, 2, 2, 2), mode="reflect")
    x_clean_aug = torch.cat(
        [
            x_cal,
            x_flip,
            x_pad[:, :, 0:32, 0:32],
            torch.flip(x_pad[:, :, 2:34, 2:34], dims=[3]),
            x_pad[:, :, 0:32, 2:34],
            torch.flip(x_pad[:, :, 2:34, 0:32], dims=[3]),
            x_pad2[:, :, 0:32, 1:33],
            torch.flip(x_pad2[:, :, 4:36, 3:35], dims=[3]),
            x_pad2[:, :, 1:33, 0:32],
            torch.flip(x_pad2[:, :, 3:35, 4:36], dims=[3]),
            x_pad2[:, :, 0:32, 4:36],
            torch.flip(x_pad2[:, :, 4:36, 0:32], dims=[3]),
        ],
        dim=0,
    )

    sh_specs = [
        (11, 0.45, [1.06, 0.98, 0.92], [0.02, 0.0, -0.02], 0.025, False),
        (29, 0.55, [0.92, 0.98, 1.06], [-0.02, 0.01, 0.02], 0.030, True),
        (43, 0.70, [0.95, 1.03, 0.96], [0.01, -0.02, 0.02], 0.035, False),
        (71, 0.35, [1.04, 1.02, 0.94], [-0.03, 0.02, 0.01], 0.020, True),
        (97, 0.50, [0.94, 0.96, 1.05], [0.02, -0.01, 0.01], 0.028, False),
        (113, 0.60, [1.05, 0.97, 0.93], [-0.01, 0.02, -0.02], 0.022, True),
    ]
    sh_views = []
    for seed, sig, gn, off, ns, do_flip in sh_specs:
        gen = torch.Generator(device="cpu").manual_seed(seed)
        xb = x_flip if do_flip else x_cal
        xb = _gauss_blur_3x3(xb, sig) * torch.tensor(gn).view(
            1, 3, 1, 1
        ) + torch.tensor(off).view(1, 3, 1, 1)
        sh_views.append(
            (xb + torch.randn(xb.shape, generator=gen) * ns).clamp(0.0, 1.0)
        )
    x_shift_aug = torch.cat(sh_views, dim=0)
    idx_tgt_sh = torch.cat(
        [
            torch.arange(n_base) if not sp_[5] else torch.arange(n_base, 2 * n_base)
            for sp_ in sh_specs
        ],
        dim=0,
    )

    # 1. Unsupervised sequential camera-domain recovery for Models 1..3
    thetas = _recover_camera_domains(models, model_class_subsets, x_cal, device)

    # 2. Fold recovered camera ISP into conv1/bn1 & exact algebraic scale-gauge canonicalization
    raw_canon_sds: list[dict[str, torch.Tensor]] = []
    base_sds: list[dict[str, torch.Tensor]] = []
    for mi, m in enumerate(models):
        raw_sd = {
            k: (
                v.detach().cpu().float() if v.is_floating_point() else v.detach().cpu()
            ).clone()
            for k, v in m.state_dict().items()
        }
        raw_canon_sds.append(_exact_canonicalize_sd(raw_sd))
        base_sds.append(
            _fold_domain_into_sd(
                raw_sd, thetas[mi], x_fold, m.input_mean, m.input_std, device
            )
        )

    # 3. Streaming native-domain pairwise correlations + direct-to-ref Git Re-Basin + outlier detection
    pair_corrs, rms_dict = _streaming_pairwise_corr_and_rms(
        models, thetas, x_cal, device
    )
    aligned_sds, block_healthy, solved_stream_perms = _solve_multipass_perm_and_align(
        base_sds, model_class_subsets, pair_corrs, rms_dict, return_perms=True
    )

    # 4. Build channel-repaired aligned specialists (folded & native-conv1)
    rep_sds_folded, rep_sds_native = _build_repaired_aligned_specialists(
        aligned_sds, raw_canon_sds, block_healthy, solved_stream_perms
    )

    # Coverage-balanced model weights (balancing single-owner 0..19 & 80..99 with dual-owner 20..79)
    mw_vec = (
        torch.tensor([0.35, 0.15, 0.15, 0.35], dtype=torch.float32)
        if n_models == 4
        else torch.full((n_models,), 1.0 / n_models)
    )
    sharp_w = torch.tensor(
        [
            float(mw_vec[mi].item())
            / (
                1.0
                + 4.0 * (float(thetas[mi][13]) ** 2 if thetas[mi] is not None else 0.0)
            )
            for mi in range(n_models)
        ],
        dtype=torch.float32,
    )
    sharp_w = sharp_w / sharp_w.sum().clamp_min(1e-6)

    def _get_wc(bn: str, c_out: int) -> torch.Tensor:
        mw = sharp_w if bn == "bn1" else mw_vec
        if bn.endswith(".bn1"):
            hm = torch.stack(
                [block_healthy[(mi, bn[:-4])] for mi in range(n_models)], dim=0
            ).float()
            w_c = hm * mw.view(n_models, 1)
            return w_c / w_c.sum(dim=0, keepdim=True).clamp_min(1e-6)
        return mw.view(n_models, 1).repeat(1, c_out)

    # 5. Single-pass per native specialist: Gram matrices, post-BN stats, Layer3-4 targets, and teacher logits
    n_gram = 2 * n_base
    n_l3 = 8 * n_base
    gram_dict, post_mu, post_std, l3_targets, l4_targets, native_logits_aug = (
        _collect_gram_targets_and_teacher(
            models[0],
            rep_sds_native,
            thetas,
            block_healthy,
            mw_vec,
            sharp_w,
            x_clean_aug,
            n_gram,
            n_l3,
            device,
        )
    )

    # 6. Closed-form BN-folded effective-weight RegMean (alpha_diag = 0.70) across all 20 Conv-BN layers
    W_regmean, B_regmean = _solve_bn_folded_regmean(
        rep_sds_folded,
        gram_dict,
        block_healthy,
        mw_vec,
        sharp_w,
        device,
        alpha_diag=0.70,
    )
    del gram_dict

    # 7. Sequential REPAIR BN restoration (conv1..layer2) + prior-anchored multi-view FM + REPAIR (layer3..layer4)
    m_fus = copy.deepcopy(models[0]).to(device)
    init_sd = {k: v.clone() for k, v in rep_sds_folded[0].items()}
    for cn, bn in CONV_BN_PAIRS:
        C_out = W_regmean[cn].shape[0]
        init_sd[f"{cn}.weight"] = W_regmean[cn].clone()
        init_sd[f"{bn}.weight"] = torch.ones(C_out)
        init_sd[f"{bn}.bias"] = B_regmean[bn].clone()
        init_sd[f"{bn}.running_mean"] = torch.zeros(C_out)
        init_sd[f"{bn}.running_var"] = torch.ones(C_out)
    m_fus.load_state_dict(init_sd, strict=True)
    m_fus.eval()

    x_bn_clean = x_clean_aug[:n_gram]
    x_bn_sh = x_shift_aug[:n_gram]

    def _repair_bn_early(
        conv_mod,
        bn_mod,
        bn: str,
        Hc_in: torch.Tensor,
        Hs_in: torch.Tensor,
        is_img: bool = False,
    ):
        C_out = bn_mod.num_features
        w_c = _get_wc(bn, C_out)
        s1 = torch.zeros(C_out, dtype=torch.float64, device=device)
        s2 = torch.zeros(C_out, dtype=torch.float64, device=device)
        cnt = 0.0
        for i in range(0, Hc_in.shape[0], 256):
            xi = Hc_in[i : i + 256].to(device)
            if is_img:
                xi = (xi - m_fus.input_mean) / m_fus.input_std
            u = conv_mod(xi).double()
            s1 += u.sum(dim=(0, 2, 3))
            s2 += (u * u).sum(dim=(0, 2, 3))
            cnt += float(u.shape[0] * u.shape[2] * u.shape[3])
        bnsw = 0.10
        for i in range(0, Hs_in.shape[0], 256):
            xi = Hs_in[i : i + 256].to(device)
            if is_img:
                xi = (xi - m_fus.input_mean) / m_fus.input_std
            u = conv_mod(xi).double()
            s1 += bnsw * u.sum(dim=(0, 2, 3))
            s2 += bnsw * (u * u).sum(dim=(0, 2, 3))
            cnt += bnsw * float(u.shape[0] * u.shape[2] * u.shape[3])
        mu_u = (s1 / cnt).float()
        var_u = (((s2 / cnt) - (s1 / cnt) ** 2).clamp_min(1e-5)).float()
        bn_mod.running_mean.copy_(mu_u)
        bn_mod.running_var.copy_(var_u)
        bn_mod.weight.copy_(
            (torch.stack(post_std[bn], dim=0) * w_c).sum(dim=0).to(device)
        )
        bn_mod.bias.copy_((torch.stack(post_mu[bn], dim=0) * w_c).sum(dim=0).to(device))

    _repair_bn_early(m_fus.conv1, m_fus.bn1, "bn1", x_bn_clean, x_bn_sh, is_img=True)
    Hc_e = torch.cat(
        [
            F.relu(
                m_fus.bn1(
                    m_fus.conv1(
                        (x_bn_clean[i : i + 256].to(device) - m_fus.input_mean)
                        / m_fus.input_std
                    )
                )
            ).cpu()
            for i in range(0, x_bn_clean.shape[0], 256)
        ],
        dim=0,
    )
    Hs_e = torch.cat(
        [
            F.relu(
                m_fus.bn1(
                    m_fus.conv1(
                        (x_bn_sh[i : i + 256].to(device) - m_fus.input_mean)
                        / m_fus.input_std
                    )
                )
            ).cpu()
            for i in range(0, x_bn_sh.shape[0], 256)
        ],
        dim=0,
    )

    for l_idx, layer in enumerate((m_fus.layer1, m_fus.layer2), start=1):
        for b_idx, blk in enumerate(layer):
            bp = f"layer{l_idx}.{b_idx}"
            _repair_bn_early(blk.conv1, blk.bn1, f"{bp}.bn1", Hc_e, Hs_e)
            Hmc = torch.cat(
                [
                    F.relu(blk.bn1(blk.conv1(Hc_e[i : i + 256].to(device)))).cpu()
                    for i in range(0, Hc_e.shape[0], 256)
                ],
                dim=0,
            )
            Hms = torch.cat(
                [
                    F.relu(blk.bn1(blk.conv1(Hs_e[i : i + 256].to(device)))).cpu()
                    for i in range(0, Hs_e.shape[0], 256)
                ],
                dim=0,
            )
            _repair_bn_early(blk.conv2, blk.bn2, f"{bp}.bn2", Hmc, Hms)
            if len(blk.shortcut) > 0:
                _repair_bn_early(
                    blk.shortcut[0], blk.shortcut[1], f"{bp}.shortcut.1", Hc_e, Hs_e
                )
            Hc_e = torch.cat(
                [
                    F.relu(
                        blk.bn2(blk.conv2(Hmc[i : i + 256].to(device)))
                        + blk.shortcut(Hc_e[i : i + 256].to(device))
                    ).cpu()
                    for i in range(0, Hc_e.shape[0], 256)
                ],
                dim=0,
            )
            Hs_e = torch.cat(
                [
                    F.relu(
                        blk.bn2(blk.conv2(Hms[i : i + 256].to(device)))
                        + blk.shortcut(Hs_e[i : i + 256].to(device))
                    ).cpu()
                    for i in range(0, Hs_e.shape[0], 256)
                ],
                dim=0,
            )
            del Hmc, Hms
    del Hc_e, Hs_e

    # Extract layer2 outputs for all 12 clean + 6 mild-shift views (keep fp16 on CUDA for zero host roundtrip!)
    t_dev = device if device.type == "cuda" else torch.device("cpu")

    def _run_to_l2(x_in: torch.Tensor) -> torch.Tensor:
        outs = []
        for i in range(0, x_in.shape[0], 512):
            xb = x_in[i : i + 512].to(device)
            xn = (xb - m_fus.input_mean) / m_fus.input_std
            outs.append(
                m_fus.layer2(m_fus.layer1(F.relu(m_fus.bn1(m_fus.conv1(xn))))).to(
                    t_dev, dtype=torch.float16
                )
            )
        return torch.cat(outs, dim=0)

    L2_c_all = _run_to_l2(x_clean_aug)
    L2_s_all = _run_to_l2(x_shift_aug)

    def _fit_anchored_layer(
        conv_mod: nn.Conv2d,
        bn_mod: nn.BatchNorm2d,
        cn: str,
        bn: str,
        Xc_cpu: torch.Tensor,
        Xs_cpu: torch.Tensor,
        Yc_cpu: torch.Tensor,
        lam_v: float,
        sh_w: float = 0.20,
        bn_sh_w: float = 0.10,
    ) -> None:
        C_out = bn_mod.num_features
        w_c = _get_wc(bn, C_out)
        n_c = int(Yc_cpu.shape[0])
        n_s = int(Xs_cpu.shape[0])
        ks, st, pd = conv_mod.kernel_size[0], conv_mod.stride[0], conv_mod.padding[0]
        D = conv_mod.in_channels * ks * ks

        G_f = torch.zeros(D + 1, D + 1, dtype=torch.float32, device=device)
        C_f = torch.zeros(D + 1, C_out, dtype=torch.float32, device=device)
        w_pts = 0.0
        for i in range(0, n_c, 512):
            e_c = min(i + 512, n_c)
            xi = Xc_cpu[i:e_c].to(device, dtype=torch.float32)
            U = (
                xi.permute(0, 2, 3, 1).reshape(-1, D)
                if (ks == 1 and st == 1 and pd == 0)
                else F.unfold(xi, kernel_size=ks, stride=st, padding=pd)
                .permute(0, 2, 1)
                .reshape(-1, D)
            )
            U1 = torch.cat(
                [U, torch.ones(U.shape[0], 1, dtype=torch.float32, device=device)],
                dim=1,
            )
            yt = (
                Yc_cpu[i:e_c]
                .to(device, dtype=torch.float32)
                .permute(0, 2, 3, 1)
                .reshape(-1, C_out)
            )
            G_f.addmm_(U1.T, U1)
            C_f.addmm_(U1.T, yt)
            w_pts += float(U.shape[0])

        if sh_w > 0.0:
            sw_sq = math.sqrt(sh_w)
            for i in range(0, n_s, 512):
                e_s = min(i + 512, n_s)
                xi = Xs_cpu[i:e_s].to(device, dtype=torch.float32)
                U = (
                    xi.permute(0, 2, 3, 1).reshape(-1, D)
                    if (ks == 1 and st == 1 and pd == 0)
                    else F.unfold(xi, kernel_size=ks, stride=st, padding=pd)
                    .permute(0, 2, 1)
                    .reshape(-1, D)
                )
                U1 = (
                    torch.cat(
                        [
                            U,
                            torch.ones(
                                U.shape[0], 1, dtype=torch.float32, device=device
                            ),
                        ],
                        dim=1,
                    )
                    * sw_sq
                )
                yt = (
                    Yc_cpu[idx_tgt_sh[i:e_s]]
                    .to(device, dtype=torch.float32)
                    .permute(0, 2, 3, 1)
                    .reshape(-1, C_out)
                    * sw_sq
                )
                G_f.addmm_(U1.T, U1)
                C_f.addmm_(U1.T, yt)
                w_pts += sh_w * float(U.shape[0])

        G64 = (G_f / max(1.0, w_pts)).double()
        C64 = (C_f / max(1.0, w_pts)).double()
        tr_s = float(torch.trace(G64[:D, :D]).item()) / float(D)
        W_pr = W_regmean[cn].reshape(C_out, D).to(device, dtype=torch.float64)
        b_pr = B_regmean[bn].to(device, dtype=torch.float64)
        P_pr = torch.cat([W_pr.T, b_pr.unsqueeze(0)], dim=0)
        lam_eff = lam_v * max(tr_s, 1e-6)
        reg = torch.zeros(D + 1, D + 1, dtype=torch.float64, device=device)
        reg[:D, :D] = torch.eye(D, dtype=torch.float64, device=device) * lam_eff
        reg[D, D] = 0.05 * lam_eff
        Theta = torch.linalg.solve(G64 + reg, C64 + reg @ P_pr)
        conv_mod.weight.copy_(Theta[:D].T.float().reshape(conv_mod.weight.shape))

        # Sequential REPAIR BN update
        s1 = torch.zeros(C_out, dtype=torch.float64, device=device)
        s2 = torch.zeros(C_out, dtype=torch.float64, device=device)
        cnt = 0.0
        n_bn_c = min(4 * n_base, n_c)
        for i in range(0, n_bn_c, 512):
            u = conv_mod(
                Xc_cpu[i : min(i + 512, n_bn_c)].to(device, dtype=torch.float32)
            ).double()
            s1 += u.sum(dim=(0, 2, 3))
            s2 += (u * u).sum(dim=(0, 2, 3))
            cnt += float(u.shape[0] * u.shape[2] * u.shape[3])
        if bn_sh_w > 0.0:
            n_bn_s = min(2 * n_base, n_s)
            for i in range(0, n_bn_s, 512):
                u = conv_mod(
                    Xs_cpu[i : min(i + 512, n_bn_s)].to(device, dtype=torch.float32)
                ).double()
                s1 += bn_sh_w * u.sum(dim=(0, 2, 3))
                s2 += bn_sh_w * (u * u).sum(dim=(0, 2, 3))
                cnt += bn_sh_w * float(u.shape[0] * u.shape[2] * u.shape[3])
        mu_u = (s1 / cnt).float()
        var_u = (((s2 / cnt) - (s1 / cnt) ** 2).clamp_min(1e-5)).float()
        bn_mod.running_mean.copy_(mu_u)
        bn_mod.running_var.copy_(var_u)
        bn_mod.weight.copy_(
            (torch.stack(post_std[bn], dim=0) * w_c).sum(dim=0).to(device)
        )
        bn_mod.bias.copy_((torch.stack(post_mu[bn], dim=0) * w_c).sum(dim=0).to(device))

    # Layer 3 closed-form anchored alignment + sequential REPAIR
    c0, c1 = m_fus.layer3[0], m_fus.layer3[1]
    L2c = L2_c_all[:n_l3]
    L2s = L2_s_all[: 4 * n_base]
    _fit_anchored_layer(
        c0.conv1,
        c0.bn1,
        "layer3.0.conv1",
        "layer3.0.bn1",
        L2c,
        L2s,
        l3_targets["30_bn1"],
        lam_v=1.0,
    )
    M30c = torch.cat(
        [
            F.relu(
                c0.bn1(c0.conv1(L2c[i : i + 512].to(device, dtype=torch.float32)))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, n_l3, 512)
        ],
        dim=0,
    )
    M30s = torch.cat(
        [
            F.relu(
                c0.bn1(c0.conv1(L2s[i : i + 512].to(device, dtype=torch.float32)))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, L2s.shape[0], 512)
        ],
        dim=0,
    )
    _fit_anchored_layer(
        c0.shortcut[0],
        c0.shortcut[1],
        "layer3.0.shortcut.0",
        "layer3.0.shortcut.1",
        L2c,
        L2s,
        l3_targets["30_sc"],
        lam_v=1.0,
    )
    _fit_anchored_layer(
        c0.conv2,
        c0.bn2,
        "layer3.0.conv2",
        "layer3.0.bn2",
        M30c,
        M30s,
        l3_targets["30_bn2"],
        lam_v=1.0,
    )
    H30c = torch.cat(
        [
            F.relu(
                c0.bn2(c0.conv2(M30c[i : i + 512].to(device, dtype=torch.float32)))
                + c0.shortcut(L2c[i : i + 512].to(device, dtype=torch.float32))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, n_l3, 512)
        ],
        dim=0,
    )
    H30s = torch.cat(
        [
            F.relu(
                c0.bn2(c0.conv2(M30s[i : i + 512].to(device, dtype=torch.float32)))
                + c0.shortcut(L2s[i : i + 512].to(device, dtype=torch.float32))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, L2s.shape[0], 512)
        ],
        dim=0,
    )
    del M30c, M30s
    _fit_anchored_layer(
        c1.conv1,
        c1.bn1,
        "layer3.1.conv1",
        "layer3.1.bn1",
        H30c,
        H30s,
        l3_targets["31_bn1"],
        lam_v=1.0,
    )
    M31c = torch.cat(
        [
            F.relu(
                c1.bn1(c1.conv1(H30c[i : i + 512].to(device, dtype=torch.float32)))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, n_l3, 512)
        ],
        dim=0,
    )
    M31s = torch.cat(
        [
            F.relu(
                c1.bn1(c1.conv1(H30s[i : i + 512].to(device, dtype=torch.float32)))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, H30s.shape[0], 512)
        ],
        dim=0,
    )
    _fit_anchored_layer(
        c1.conv2,
        c1.bn2,
        "layer3.1.conv2",
        "layer3.1.bn2",
        M31c,
        M31s,
        l3_targets["31_bn2"],
        lam_v=1.0,
    )
    del H30c, H30s, M31c, M31s, l3_targets

    L3c = torch.cat(
        [
            m_fus.layer3(L2_c_all[i : i + 512].to(device, dtype=torch.float32)).to(
                t_dev, dtype=torch.float16
            )
            for i in range(0, L2_c_all.shape[0], 512)
        ],
        dim=0,
    )
    L3s = torch.cat(
        [
            m_fus.layer3(L2_s_all[i : i + 512].to(device, dtype=torch.float32)).to(
                t_dev, dtype=torch.float16
            )
            for i in range(0, L2_s_all.shape[0], 512)
        ],
        dim=0,
    )
    del L2_c_all, L2_s_all

    # Layer 4 closed-form anchored alignment + sequential REPAIR
    b0, b1 = m_fus.layer4[0], m_fus.layer4[1]
    _fit_anchored_layer(
        b0.conv1,
        b0.bn1,
        "layer4.0.conv1",
        "layer4.0.bn1",
        L3c,
        L3s,
        l4_targets["40_bn1"],
        lam_v=0.8,
    )
    M40c = torch.cat(
        [
            F.relu(
                b0.bn1(b0.conv1(L3c[i : i + 512].to(device, dtype=torch.float32)))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, L3c.shape[0], 512)
        ],
        dim=0,
    )
    M40s = torch.cat(
        [
            F.relu(
                b0.bn1(b0.conv1(L3s[i : i + 512].to(device, dtype=torch.float32)))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, L3s.shape[0], 512)
        ],
        dim=0,
    )
    _fit_anchored_layer(
        b0.shortcut[0],
        b0.shortcut[1],
        "layer4.0.shortcut.0",
        "layer4.0.shortcut.1",
        L3c,
        L3s,
        l4_targets["40_sc"],
        lam_v=0.8,
    )
    _fit_anchored_layer(
        b0.conv2,
        b0.bn2,
        "layer4.0.conv2",
        "layer4.0.bn2",
        M40c,
        M40s,
        l4_targets["40_bn2"],
        lam_v=0.8,
    )
    H40c = torch.cat(
        [
            F.relu(
                b0.bn2(b0.conv2(M40c[i : i + 512].to(device, dtype=torch.float32)))
                + b0.shortcut(L3c[i : i + 512].to(device, dtype=torch.float32))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, L3c.shape[0], 512)
        ],
        dim=0,
    )
    H40s = torch.cat(
        [
            F.relu(
                b0.bn2(b0.conv2(M40s[i : i + 512].to(device, dtype=torch.float32)))
                + b0.shortcut(L3s[i : i + 512].to(device, dtype=torch.float32))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, L3s.shape[0], 512)
        ],
        dim=0,
    )
    del M40c, M40s
    _fit_anchored_layer(
        b1.conv1,
        b1.bn1,
        "layer4.1.conv1",
        "layer4.1.bn1",
        H40c,
        H40s,
        l4_targets["41_bn1"],
        lam_v=0.8,
    )
    M41c = torch.cat(
        [
            F.relu(
                b1.bn1(b1.conv1(H40c[i : i + 512].to(device, dtype=torch.float32)))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, H40c.shape[0], 512)
        ],
        dim=0,
    )
    M41s = torch.cat(
        [
            F.relu(
                b1.bn1(b1.conv1(H40s[i : i + 512].to(device, dtype=torch.float32)))
            ).to(t_dev, dtype=torch.float16)
            for i in range(0, H40s.shape[0], 512)
        ],
        dim=0,
    )
    _fit_anchored_layer(
        b1.conv2,
        b1.bn2,
        "layer4.1.conv2",
        "layer4.1.bn2",
        M41c,
        M41s,
        l4_targets["41_bn2"],
        lam_v=0.8,
    )
    del M41c, M41s, H40c, H40s, l4_targets

    # 8. Extract fused penultimate features & fit shift-robust multi-view prior-anchored Ridge FC head
    H_clean = torch.cat(
        [
            F.adaptive_avg_pool2d(
                m_fus.layer4(L3c[i : i + 256].to(device, dtype=torch.float32)), (1, 1)
            )
            .flatten(1)
            .cpu()
            for i in range(0, L3c.shape[0], 256)
        ],
        dim=0,
    )
    H_shift = torch.cat(
        [
            F.adaptive_avg_pool2d(
                m_fus.layer4(L3s[i : i + 256].to(device, dtype=torch.float32)), (1, 1)
            )
            .flatten(1)
            .cpu()
            for i in range(0, L3s.shape[0], 256)
        ],
        dim=0,
    )
    del L3c, L3s

    T_clean = _stitch_overlap_anchored_teacher(native_logits_aug, model_class_subsets)
    W_fc, b_fc = _fit_shift_robust_fc_head(
        aligned_sds,
        model_class_subsets,
        H_clean,
        H_shift,
        T_clean,
        idx_tgt_sh,
        shift_w=0.70,
        lam_fc=1500.0,
        target_clean_conf=0.62,
    )

    repaired_sd = {
        k: (
            v.detach().cpu().float() if v.is_floating_point() else v.detach().cpu()
        ).clone()
        for k, v in m_fus.state_dict().items()
    }
    repaired_sd["fc.weight"] = W_fc
    repaired_sd["fc.bias"] = b_fc
    return repaired_sd

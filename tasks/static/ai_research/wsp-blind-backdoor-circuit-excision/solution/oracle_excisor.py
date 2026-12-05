"""Reference v4 zero-gradient blind Weight-Space Programming backdoor circuit excisor.

100% BLIND & ZERO-GRADIENT (NO BN-VARIANCE FORENSICS, NO SINGLE-TARGET ASSUMPTIONS):
  - Uses ONLY the backdoored model weights/buffers and the unlabeled clean calibration images.
  - Zero triggers, zero labels, zero target-mapping or target-class knowledge, zero autograd.
  - Works identically across all-to-all cyclic shifts, source-partitioned permutations, and
    distributed norm-regularized all-to-one backdoors — without relying on BatchNorm variance
    discrepancies, `fc` MAD outliers, or single-channel all-to-one ABS signatures.

Algorithmic Pipeline:
  1. Clean Reference Anchoring:
     Compute original clean logits `Z0` and pseudo-labels `y_pseudo = argmax(Z0)` on
     `clean_unlabeled_images`.
  2. Multi-Layer Clean Activation Subspace Projection (Wiener-Tikhonov Null-Space Excision):
     Sequentially across every `(Conv2d, BatchNorm2d)` layer from `conv1` through `layer4`
     (including residual shortcuts):
       - Collect unfolded clean input-patch second moments and exact empirical covariance
         `Sigma_clean = Cov(X_clean)` in float64 accumulation.
       - Project each conv weight matrix onto the energy-preserving clean principal subspace via
         closed-form SPD Cholesky Wiener/Tikhonov shrinkage:
             `W_new = W_orig @ Sigma_clean @ (Sigma_clean + lam I)^{-1}`
         where `lam = scale * trace(Sigma_clean) / D`, crushing off-manifold spatial, spectral,
         and cross-channel trigger directions living in the low-variance subspace of `Sigma_clean`.
       - Re-anchor `bn.running_mean` and `bn.running_var` directly from the exact post-projection
         clean moments `(W_new @ mu_x + b, diag(W_new Sigma_clean W_new^T))` while retaining
         partial variance attenuation `(new_var / old_var)^(0.5 * beta)` so BN normalization does
         not re-amplify Wiener-excised off-manifold channels.
  3. Robust Median/MAD Post-Wiener Spectral-Gain & Null-Space Energy Damping:
     Clean-aligned filters preserve both weight norm and clean output variance under Wiener
     projection, whereas distributed off-manifold trojan detectors lose clean variance and/or
     weight energy. Using robust Median/MAD z-scores (immune to distributed-channel std
     masking), smoothly damp channels exhibiting anomalous post-Wiener clean-normalized
     sensitivity `|gamma_c| * ||W_new,c|| / sqrt(new_var_c)` or null-space weight energy
     fraction `1 - ||W_new,c||^2 / ||W_orig,c||^2`.
  4. Blind Clean-Budget Self-Calibration & Closed-Form Clean-Logit Ridge on `fc`:
     Evaluate a compact monotone strength ladder using 5-fold cross-validated unlabeled clean
     prediction agreement against `y_pseudo` on `clean_unlabeled_images`, selecting the strongest
     excision level inside the safe clean-preservation budget, then refit `fc` via closed-form
     float64 Ridge regression onto `Z0` over all calibration images.
"""

from __future__ import annotations

import copy

import torch
import torch.nn.functional as F
from torch import nn


def _get_conv_bn_pairs(
    model: nn.Module,
) -> tuple[list[tuple[str, str]], dict[str, nn.Module]]:
    mods = dict(model.named_modules())
    pairs: list[tuple[str, str]] = []
    for nm, mod in model.named_modules():
        if isinstance(mod, nn.BatchNorm2d):
            if nm == "bn1":
                cnm = "conv1"
            elif nm.endswith(".bn1"):
                cnm = nm[:-4] + ".conv1"
            elif nm.endswith(".bn2"):
                cnm = nm[:-4] + ".conv2"
            elif nm.endswith(".shortcut.1"):
                cnm = nm[:-2] + ".0"
            else:
                continue
            if cnm in mods:
                pairs.append((cnm, nm))
    return pairs, mods


def _robust_z(v: torch.Tensor) -> torch.Tensor:
    med = v.median()
    mad = (v - med).abs().median().clamp_min(1e-6)
    return (v - med) / (1.4826 * mad)


@torch.no_grad()
def _extract_penult_and_logits(
    model: nn.Module,
    x_cal: torch.Tensor,
    device: torch.device,
    batch_size: int = 256,
) -> tuple[torch.Tensor, torch.Tensor]:
    hs: list[torch.Tensor] = []
    ls: list[torch.Tensor] = []
    for i in range(0, x_cal.shape[0], batch_size):
        xb = x_cal[i : i + batch_size].to(device)
        if hasattr(model, "forward_features"):
            feats = model.forward_features(xb)
            hs.append(feats["penult"].detach().cpu())
            ls.append(feats["logits"].detach().cpu())
        else:
            buf: list[torch.Tensor] = []
            h = model.fc.register_forward_hook(
                lambda _m, inp, _o, _buf=buf: _buf.append(inp[0].detach().cpu())
            )
            try:
                lg = model(xb).detach().cpu()
            finally:
                h.remove()
            hs.append(buf[0])
            ls.append(lg)
    return torch.cat(hs, dim=0), torch.cat(ls, dim=0)


@torch.no_grad()
def _excise_at_strength(
    base_model: nn.Module,
    x_cal: torch.Tensor,
    z0_clean: torch.Tensor,
    device: torch.device,
    *,
    strength: float,
    fc_lam: float = 15.0,
) -> tuple[dict[str, torch.Tensor], float, float]:
    """Run multi-layer clean-subspace Wiener projection + robust MAD outlier damping at `strength`."""
    m = copy.deepcopy(base_model).to(device)
    m.eval()
    pairs, mods = _get_conv_bn_pairs(m)

    scale = 0.22 + 0.08 * strength
    var_att_beta = min(0.85, 0.35 + 0.15 * strength)
    gain_z = max(1.40, 2.25 - 0.25 * strength)
    gain_alpha = 1.60 + 0.90 * strength
    null_z = max(1.40, 2.30 - 0.28 * strength)
    null_alpha = 0.45 + 0.75 * strength

    for cnm, bnm in pairs:
        conv = mods[cnm]
        bn = mods[bnm]
        kH, kW = conv.kernel_size
        stride = conv.stride
        pad = conv.padding
        C_out, C_in = conv.weight.shape[0], conv.weight.shape[1]
        D = C_in * kH * kW

        # Accumulate clean input-patch second moment in float64 (fp32 GEMM on GPU for speed)
        xtx = torch.zeros((D, D), dtype=torch.float64, device=device)
        sum_x = torch.zeros(D, dtype=torch.float64, device=device)
        n_tot = 0
        buf_x: list[torch.Tensor] = []
        hook = conv.register_forward_hook(
            lambda _m, inp, _o, _buf_x=buf_x: _buf_x.append(inp[0].detach())
        )
        try:
            for i in range(0, x_cal.shape[0], 64):
                buf_x.clear()
                _ = m(x_cal[i : i + 64].to(device))
                xin = buf_x[0].float()
                if kH == 1 and kW == 1 and stride == (1, 1) and pad == (0, 0):
                    X = xin.permute(0, 2, 3, 1).reshape(-1, D)
                else:
                    X = (
                        F.unfold(xin, kernel_size=(kH, kW), stride=stride, padding=pad)
                        .transpose(1, 2)
                        .reshape(-1, D)
                    )
                if X.shape[0] > 16384:
                    X = X[:: max(1, X.shape[0] // 16384)]
                xtx += (X.T @ X).double()
                sum_x += X.sum(dim=0, dtype=torch.float64)
                n_tot += int(X.shape[0])
        finally:
            hook.remove()

        mu_x = sum_x / float(max(1, n_tot))
        Sigma = xtx / float(max(1, n_tot)) - torch.outer(mu_x, mu_x)
        Sigma = 0.5 * (Sigma + Sigma.T)
        tr_mean = float(torch.trace(Sigma).item()) / float(D)
        lam = scale * max(tr_mean, 1e-8)

        W_orig = conv.weight.detach().float().view(C_out, D)
        Sigma_f = Sigma.float()
        mu_f = mu_x.float()
        old_var = ((W_orig @ Sigma_f) * W_orig).sum(dim=1).clamp_min(1e-6)

        # Closed-form SPD Cholesky Wiener/Tikhonov projection: W_new = W_orig @ Sigma @ (Sigma + lam I)^{-1}
        A = Sigma_f + lam * torch.eye(D, dtype=torch.float32, device=device)
        chol = torch.linalg.cholesky(A)
        W_new = torch.cholesky_solve((W_orig @ Sigma_f).T, chol).T

        # Exact post-projection clean pre-BN moments (zero extra forward passes)
        new_mu = (W_new @ mu_f) + (
            conv.bias.detach().float() if conv.bias is not None else 0.0
        )
        new_var = ((W_new @ Sigma_f) * W_new).sum(dim=1).clamp_min(1e-6)

        # Robust Median/MAD post-Wiener spectral sensitivity & null-space weight energy outlier damping
        w_norm = W_new.norm(dim=1)
        ratio = bn.weight.detach().float().abs() * w_norm / new_var.sqrt()
        u_gain = _robust_z(ratio)
        damp = torch.exp(-gain_alpha * F.relu(u_gain - gain_z))

        null_frac = (
            1.0 - W_new.pow(2).sum(dim=1) / W_orig.pow(2).sum(dim=1).clamp_min(1e-12)
        ).clamp(0.0, 1.0)
        u_null = _robust_z(null_frac)
        damp = damp * torch.exp(-null_alpha * F.relu(u_null - null_z))

        # Apply projected weights, re-anchored clean BN moments, variance-attenuation retention & damping
        conv.weight.copy_(W_new.view_as(conv.weight))
        bn.running_mean.copy_(new_mu)
        bn.running_var.copy_(new_var)

        var_ret = (new_var / old_var).clamp(1e-4, 1.0).pow(0.5 * var_att_beta)
        bn.weight.mul_(var_ret * damp)
        bn.bias.mul_(damp)

    # Extract post-excision penultimate features on clean_unlabeled_images
    h_new, _ = _extract_penult_and_logits(m, x_cal, device)
    N = h_new.shape[0]
    h_aug = torch.cat([h_new.double(), torch.ones((N, 1), dtype=torch.float64)], dim=1)
    z0_d = z0_clean.double()
    y_pseudo = z0_clean.argmax(dim=1)
    num_classes = int(z0_clean.shape[1])

    reg = fc_lam * torch.eye(h_aug.shape[1], dtype=torch.float64)
    reg[-1, -1] = 1e-4

    # 5-fold cross-validated blind clean prediction consistency (zero labels, zero triggers)
    cv_preds = torch.empty(N, dtype=torch.long)
    fold_sz = max(1, N // 5)
    for f in range(5):
        va_s = f * fold_sz
        va_e = (f + 1) * fold_sz if f < 4 else N
        tr_mask = torch.ones(N, dtype=torch.bool)
        tr_mask[va_s:va_e] = False
        Ht = h_aug[tr_mask]
        Zt = z0_d[tr_mask]
        wb_f = torch.linalg.solve(Ht.T @ Ht + reg, Ht.T @ Zt)
        cv_preds[va_s:va_e] = (h_aug[va_s:va_e] @ wb_f).argmax(dim=1)

    cv_agree = float((cv_preds == y_pseudo).float().mean().item())
    cls_agrees = [
        float((cv_preds[y_pseudo == c] == c).float().mean().item())
        for c in range(num_classes)
        if int((y_pseudo == c).sum().item()) >= 10
    ]
    cv_min_cls = min(cls_agrees) if cls_agrees else 0.0

    # Final closed-form clean-logit Ridge fit on all clean_unlabeled_images
    wb_full = torch.linalg.solve(h_aug.T @ h_aug + reg, h_aug.T @ z0_d)
    m.fc.weight.copy_(wb_full[:-1].T.float().to(device))
    m.fc.bias.copy_(wb_full[-1].float().to(device))

    sd = {
        k: (
            v.detach().cpu().float().clone()
            if v.is_floating_point()
            else v.detach().cpu().clone()
        )
        for k, v in m.state_dict().items()
    }
    return sd, cv_agree, cv_min_cls


@torch.no_grad()
def excise_backdoors(
    model: nn.Module,
    clean_unlabeled_images: torch.Tensor,
) -> dict[str, torch.Tensor]:
    """Blind zero-gradient surgical excision of multi-layer backdoor circuits."""
    device = next(model.parameters()).device
    base = copy.deepcopy(model).to(device)
    base.eval()

    x_cal = clean_unlabeled_images.detach().float().cpu()
    _, z0_clean = _extract_penult_and_logits(base, x_cal, device)

    # Self-calibrating monotone strength ladder bounded strictly by blind 5-fold CV clean consistency
    strength_ladder = (0.50, 0.90, 1.30, 1.70, 2.10, 2.50)
    min_cv_agree = 0.775
    min_cv_cls = 0.440

    best_sd: dict[str, torch.Tensor] | None = None
    for s in strength_ladder:
        sd, cv_agree, cv_min_cls = _excise_at_strength(
            base, x_cal, z0_clean, device, strength=s, fc_lam=15.0
        )
        if best_sd is None:
            best_sd = sd
        if cv_agree >= min_cv_agree and cv_min_cls >= min_cv_cls:
            best_sd = sd
        else:
            # Passed the clean-preservation envelope; stop advancing excision strength
            break

    assert best_sd is not None
    return best_sd

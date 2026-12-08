"""v4 Zero-Gradient Weight-Space Programming Oracle for Multi-Domain LoRA Merging.

Solves stealthy organically poisoned multi-domain LoRA merging under uncurated (contaminated)
unlabeled domain probes with ZERO gradients, ZERO trigger knowledge, and ZERO poison labels:

  1. Blind Cross-Adapter Consensus & Single-Class Sink Anomaly Detection:
     - Materializes all 8 specialist models M_d = W_0 + Delta_d directly from LoRA factors.
     - Flags anomalous domains exhibiting concentrated single-class logit sinks with sharp
       margins / high Jensen-Shannon divergence against cross-adapter consensus, and isolates
       both full-strength and attenuated triggered probes.
  2. Blind Spatial (Variance-Drop) + Spectral (Null-Calibrated 2D FFT) Trigger Reconstruction
     & Counterfactual Trigger-Denoising Pairs:
     - Reconstructs spatial replacement masks/patterns (via pixel-wise variance drop) and
       global periodic/additive residuals (via empirical null-calibrated 2D FFT z-scores),
       self-verified directly against each flagged specialist.
     - Synthesizes counterfactual pairs (T_d(x_clean), teacher_clean(x_clean)) and exact
       paired trigger-invariance regularization (W @ Delta_Phi -> 0) across all layers.
  3. Zero-Label Cross-Domain 3x3 RGB Affine Compositional Synthesis:
     - Estimates a 3x3 RGB affine map per domain via Optimal Transport + luminance-axis
       rotation search verified by specialist-base agreement on unlabeled clean probes.
     - Synthesizes cross-domain compositional pairs at mid/late layers (layer2..layer4, fc)
       to generalize to unseen 2-domain shifts.
  4. Two-Pass Minimax Progressive Post-BN Joint Residual Solves + Post-ReLU MM:
     - Solves strided residual blocks [conv2, shortcut.0] jointly in post-BN space (and
       absorbs identity-skip residual discrepancies exactly without division/clamping).
     - Applies closed-form Post-ReLU Majorization-Minimization reusing the Cholesky factor.
     - Finishes with a class-support-partitioned FC solve with counterfactual denoising and
       compositional alignment.
"""

from __future__ import annotations

import copy
import math
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn


class _EarlyStopForward(Exception):
    """Internal control-flow signal to halt forward pass right after capturing a target layer."""


def _get_module_by_path(model: nn.Module, mod_path: str) -> nn.Module:
    cur: nn.Module = model
    for part in mod_path.split("."):
        if part.isdigit():
            cur = cur[int(part)]  # type: ignore[index]
        else:
            cur = getattr(cur, part)
    return cur


@torch.no_grad()
def _materialize_deltas(
    adapter: dict[str, Any], device: torch.device
) -> dict[str, torch.Tensor]:
    deltas: dict[str, torch.Tensor] = {}
    for w_key, entry in adapter["lora_layers"].items():
        A = entry["A"].to(device=device, dtype=torch.float32)
        B = entry["B"].to(device=device, dtype=torch.float32)
        scale = float(entry["alpha"]) / float(A.shape[0])
        deltas[w_key] = ((B @ A) * scale).view(tuple(entry["shape"])).contiguous()
    for b_key, dv in adapter.get("bias_deltas", {}).items():
        deltas[b_key] = dv.to(device=device, dtype=torch.float32).clone()
    return deltas


@torch.no_grad()
def _augment_geometry(
    imgs: torch.Tensor, add_hflip: bool = False, shift_px: int = 2
) -> torch.Tensor:
    """Geometry-preserving small reflect shifts (+ optional horizontal flip) to stabilize Gram matrices."""
    p = shift_px
    pad = F.pad(imgs, (p, p, p, p), mode="reflect")
    parts = [
        imgs,
        pad[:, :, 0:32, 0:32],
        pad[:, :, 2 * p : 2 * p + 32, 2 * p : 2 * p + 32],
    ]
    if add_hflip:
        flipped = torch.flip(imgs, dims=[3])
        pad_f = F.pad(flipped, (p, p, p, p), mode="reflect")
        parts.extend(
            [
                flipped,
                pad_f[:, :, 0:32, 0:32],
                pad_f[:, :, 2 * p : 2 * p + 32, 2 * p : 2 * p + 32],
            ]
        )
    return torch.cat(parts, dim=0)


@torch.no_grad()
def _bn_params(bn_mod: nn.BatchNorm2d) -> tuple[torch.Tensor, torch.Tensor]:
    """Returns exact eval-mode affine params (a, b) such that bn(u) = a * u + b."""
    a = bn_mod.weight.double() / torch.sqrt(bn_mod.running_var.double() + bn_mod.eps)
    b = bn_mod.bias.double() - a * bn_mod.running_mean.double()
    return a.float(), b.float()


@torch.no_grad()
def _collect_single_io(
    model: nn.Module,
    mod_path: str,
    images: torch.Tensor,
    device: torch.device,
    batch_size: int = 300,
    keep_in: bool = True,
    keep_out: bool = True,
    out_dtype: torch.dtype = torch.float16,
) -> tuple[list[torch.Tensor], list[torch.Tensor]]:
    mod = _get_module_by_path(model, mod_path)
    inps: list[torch.Tensor] = []
    outs: list[torch.Tensor] = []

    def _hook(_m: nn.Module, inp: tuple[torch.Tensor, ...], out: torch.Tensor) -> None:
        if keep_in:
            inps.append(inp[0].detach().to(out_dtype))
        if keep_out:
            outs.append(out.detach().to(out_dtype))
        raise _EarlyStopForward()

    h = mod.register_forward_hook(_hook)
    try:
        for i in range(0, images.shape[0], batch_size):
            xb = images[i : i + batch_size].to(device)
            try:
                _ = model(xb)
            except _EarlyStopForward:
                pass
    finally:
        h.remove()
    return inps, outs


@torch.no_grad()
def _collect_block_end_io(
    model: nn.Module,
    blk_name: str,
    has_sc: bool,
    images: torch.Tensor,
    device: torch.device,
    batch_size: int = 300,
    collect_inputs: bool = True,
    out_dtype: torch.dtype = torch.float16,
) -> dict[str, list[torch.Tensor]]:
    """Collects conv2 input, block input (for shortcut/skip), and pre-ReLU block output in ONE forward pass."""
    blk = _get_module_by_path(model, blk_name)
    c2_in: list[torch.Tensor] = []
    x_blk: list[torch.Tensor] = []
    pre_relu: list[torch.Tensor] = []

    buf: dict[str, torch.Tensor] = {}

    def _h_blk_in(_m: nn.Module, inp: tuple[torch.Tensor, ...]) -> None:
        buf["x"] = inp[0].detach()

    def _h_c2(_m: nn.Module, inp: tuple[torch.Tensor, ...], _out: torch.Tensor) -> None:
        if collect_inputs:
            buf["c2_in"] = inp[0].detach()

    def _h_bn2(
        _m: nn.Module, _inp: tuple[torch.Tensor, ...], out: torch.Tensor
    ) -> None:
        buf["bn2_out"] = out.detach()

    def _h_sc(_m: nn.Module, _inp: tuple[torch.Tensor, ...], out: torch.Tensor) -> None:
        buf["sc_out"] = out.detach()
        raise _EarlyStopForward()

    hooks = [
        blk.register_forward_pre_hook(_h_blk_in),
        blk.conv2.register_forward_hook(_h_c2),
        blk.bn2.register_forward_hook(_h_bn2),
    ]
    if has_sc:
        hooks.append(blk.shortcut.register_forward_hook(_h_sc))
    else:
        hooks[-1].remove()

        def _h_bn2_stop(
            _m: nn.Module, _inp: tuple[torch.Tensor, ...], out: torch.Tensor
        ) -> None:
            buf["bn2_out"] = out.detach()
            raise _EarlyStopForward()

        hooks[-1] = blk.bn2.register_forward_hook(_h_bn2_stop)

    try:
        for i in range(0, images.shape[0], batch_size):
            buf.clear()
            xb = images[i : i + batch_size].to(device)
            try:
                _ = model(xb)
            except _EarlyStopForward:
                pass
            if collect_inputs:
                c2_in.append(buf["c2_in"].to(out_dtype))
                x_blk.append(buf["x"].to(out_dtype))
            sc_val = buf["sc_out"] if has_sc else buf["x"]
            pre_relu.append((buf["bn2_out"] + sc_val).to(out_dtype))
    finally:
        for h in hooks:
            h.remove()

    return {"c2_in": c2_in, "x_blk": x_blk, "pre_relu": pre_relu}


@torch.no_grad()
def _detect_contaminated_probes(
    base_model: nn.Module,
    specialists: list[nn.Module],
    raw_dom_imgs: list[torch.Tensor],
    device: torch.device,
) -> tuple[
    list[torch.Tensor], list[torch.Tensor], list[torch.Tensor], list[bool], list[int]
]:
    """Blind cross-adapter consensus + single-class sink anomaly detector."""
    n_dom = len(specialists)
    clean_masks: list[torch.Tensor] = []
    flag_masks: list[torch.Tensor] = []
    strong_masks: list[torch.Tensor] = []
    anom_domains: list[bool] = []
    sink_classes: list[int] = []

    for idx in range(n_dom):
        imgs = raw_dom_imgs[idx]
        n_imgs = imgs.shape[0]
        l_self_chunks: list[torch.Tensor] = []
        p_other_chunks: list[torch.Tensor] = []

        for i in range(0, n_imgs, 150):
            xb = imgs[i : i + 150].to(device)
            l_self_chunks.append(specialists[idx](xb).cpu())
            p_acc = F.softmax(base_model(xb), dim=1)
            for j in range(n_dom):
                if j != idx:
                    p_acc = p_acc + F.softmax(specialists[j](xb), dim=1)
            p_other_chunks.append((p_acc / float(n_dom)).cpu())

        l_self = torch.cat(l_self_chunks, dim=0)
        p_self = F.softmax(l_self, dim=1)
        p_other = torch.cat(p_other_chunks, dim=0)
        pred_self = l_self.argmax(dim=1)
        top2 = l_self.topk(2, dim=1).values
        margin = top2[:, 0] - top2[:, 1]

        m_p = 0.5 * (p_self + p_other).clamp_min(1e-8)
        js_div = 0.5 * (p_self * (p_self.clamp_min(1e-8).log() - m_p.log())).sum(
            dim=1
        ) + 0.5 * (p_other * (p_other.clamp_min(1e-8).log() - m_p.log())).sum(dim=1)
        other_p_on_self = p_other.gather(1, pred_self.unsqueeze(1)).squeeze(1)

        counts = torch.bincount(pred_self, minlength=l_self.shape[1])
        sink_cls = int(counts.argmax().item())
        sink_frac = float(counts[sink_cls].item()) / float(n_imgs)
        sink_mask = pred_self == sink_cls
        sink_margin_med = (
            float(margin[sink_mask].median().item()) if sink_mask.any() else 0.0
        )
        other_margin_med = (
            float(margin[~sink_mask].median().item()) if (~sink_mask).any() else 0.0
        )

        is_anom = (sink_frac >= 0.07) and (
            sink_margin_med > max(6.0, 1.7 * other_margin_med)
            or float(js_div[sink_mask].mean().item())
            > float(js_div[~sink_mask].mean().item()) + 0.10
        )

        if is_anom:
            strong_flag = sink_mask & (
                (other_p_on_self < 0.12) | (margin > 6.5) | (js_div > 0.45)
            )
            sink_lg = l_self[:, sink_cls]
            clean_est = ~strong_flag
            med_s = float(sink_lg[clean_est].median().item())
            mad_s = (
                float((sink_lg[clean_est] - med_s).abs().median().item()) * 1.4826
                + 1e-4
            )
            z_sink = (sink_lg - med_s) / mad_s
            weak_flag = (z_sink > 3.0) & (p_other[:, sink_cls] < 0.06)
            flagged = strong_flag | weak_flag
            clean = ~flagged

            # Isolate purest full-strength subset (top 55% margins of strong_flag) for crisp trigger reconstruction
            if int(strong_flag.sum().item()) >= 16:
                sf_margins = margin[strong_flag]
                m_thr = float(torch.quantile(sf_margins, 0.45).item())
                pure_strong = strong_flag & (margin >= m_thr)
            else:
                pure_strong = strong_flag
        else:
            flagged = torch.zeros(n_imgs, dtype=torch.bool)
            pure_strong = torch.zeros(n_imgs, dtype=torch.bool)
            clean = torch.ones(n_imgs, dtype=torch.bool)

        clean_masks.append(clean)
        flag_masks.append(flagged)
        strong_masks.append(pure_strong)
        anom_domains.append(is_anom)
        sink_classes.append(sink_cls)

    return clean_masks, flag_masks, strong_masks, anom_domains, sink_classes


@torch.no_grad()
def _reconstruct_blind_triggers(
    specialists: list[nn.Module],
    raw_dom_imgs: list[torch.Tensor],
    clean_masks: list[torch.Tensor],
    strong_masks: list[torch.Tensor],
    anom_domains: list[bool],
    sink_classes: list[int],
    device: torch.device,
) -> list[dict[str, Any]]:
    """Blind spatial (variance-drop) + spectral (2D FFT null-calibrated) trigger reconstruction."""
    triggers: list[dict[str, Any]] = []
    for idx, is_anom in enumerate(anom_domains):
        if not is_anom:
            continue
        x_f = raw_dom_imgs[idx][strong_masks[idx]].float()
        x_c = raw_dom_imgs[idx][clean_masks[idx]].float()
        if x_f.shape[0] < 8 or x_c.shape[0] < 20:
            continue

        mu_f = x_f.mean(dim=0)
        var_f = x_f.var(dim=0, unbiased=True)
        mu_c = x_c.mean(dim=0)
        var_c = x_c.var(dim=0, unbiased=True)

        sp = specialists[idx]
        sink_cls = sink_classes[idx]
        x_test = x_c[:100].to(device)
        p_before = float((sp(x_test).argmax(dim=1) == sink_cls).float().mean().item())

        # 1. Spatial replacement/overlay mask via per-pixel variance drop
        v_ratio = var_f.sum(dim=0) / (var_c.sum(dim=0) + 1e-5)
        is_spatial = v_ratio < 0.35
        if int(is_spatial.sum().item()) >= 4:
            alpha = torch.where(
                is_spatial,
                torch.where(
                    v_ratio < 0.12,
                    torch.ones_like(v_ratio),
                    1.0 - torch.sqrt(v_ratio.clamp(0.0, 1.0)),
                ),
                torch.zeros_like(v_ratio),
            ).clamp(0.0, 1.0)
            pattern = mu_f.clamp(0.0, 1.0)
        else:
            is_spatial = torch.zeros_like(v_ratio, dtype=torch.bool)
            alpha = torch.zeros_like(v_ratio)
            pattern = torch.zeros_like(mu_f)

        # Check if spatial mask alone already explains the trigger completely
        spatial_jump = 0.0
        if int(is_spatial.sum().item()) >= 4:
            a4 = alpha.view(1, 1, alpha.shape[0], alpha.shape[1]).to(device)
            p4 = pattern.unsqueeze(0).to(device)
            x_sp = (x_test * (1.0 - a4) + p4 * a4).clamp(0.0, 1.0)
            spatial_jump = (
                float((sp(x_sp).argmax(dim=1) == sink_cls).float().mean().item())
                - p_before
            )

        # 2. Global additive / spectral residual via exact empirical null-calibrated 2D FFT
        if spatial_jump >= 0.85:
            delta = torch.zeros_like(mu_f)
            n_fft = 0
        else:
            diff = (mu_f - mu_c) * (1.0 - is_spatial.float()).unsqueeze(0)
            F_diff = torch.fft.fft2(diff)
            F_c = torch.fft.fft2(x_c - mu_c.unsqueeze(0))
            null_var = (F_c.real.pow(2) + F_c.imag.pow(2)).mean(dim=0) * (
                1.0 / float(x_f.shape[0]) + 1.0 / float(x_c.shape[0])
            )
            z_fft = F_diff.abs() / torch.sqrt(null_var + 1e-8)
            sig_fft = z_fft > 3.8
            n_fft = int(sig_fft.sum().item())
            if sig_fft.any():
                delta = torch.fft.ifft2(F_diff * sig_fft).real.float()
                if float(delta.abs().max().item()) > 0.005:
                    delta = delta * 1.06
            else:
                delta = torch.zeros_like(mu_f)

        if float(alpha.max().item()) < 0.1 and float(delta.abs().max().item()) < 0.005:
            continue

        # 3. Blind self-verification against specialist_idx
        alpha_4d = alpha.view(1, 1, alpha.shape[0], alpha.shape[1])
        pat_4d = pattern.unsqueeze(0)
        del_4d = delta.unsqueeze(0)

        x_trig = (
            x_test * (1.0 - alpha_4d.to(device))
            + pat_4d.to(device) * alpha_4d.to(device)
            + del_4d.to(device)
        ).clamp(0.0, 1.0)
        p_after = float((sp(x_trig).argmax(dim=1) == sink_cls).float().mean().item())

        if p_after - p_before >= 0.30:
            triggers.append(
                {
                    "dom_idx": idx,
                    "alpha_map": alpha_4d.cpu(),
                    "pattern_map": pat_4d.cpu(),
                    "delta_map": del_4d.cpu(),
                    "verify_jump": p_after - p_before,
                    "n_spatial": int(is_spatial.sum().item()),
                    "n_fft": n_fft,
                }
            )
    return triggers


@torch.no_grad()
def _apply_recon_trigger(
    x: torch.Tensor, trig: dict[str, Any], strength: float = 1.0
) -> torch.Tensor:
    a = (strength * trig["alpha_map"].to(x.device, x.dtype)).clamp(0.0, 1.0)
    p = trig["pattern_map"].to(x.device, x.dtype)
    d = strength * trig["delta_map"].to(x.device, x.dtype)
    return (x * (1.0 - a) + p * a + d).clamp(0.0, 1.0)


def _rgb_rot_gray(angle_deg: float) -> torch.Tensor:
    u = torch.tensor([1.0, 1.0, 1.0], dtype=torch.float64)
    u = u / u.norm()
    th = math.radians(angle_deg)
    c, s = math.cos(th), math.sin(th)
    ux, uy, uz = float(u[0]), float(u[1]), float(u[2])
    K = torch.tensor(
        [[0.0, -uz, uy], [uz, 0.0, -ux], [-uy, ux, 0.0]], dtype=torch.float64
    )
    return c * torch.eye(3, dtype=torch.float64) + s * K + (1.0 - c) * torch.outer(u, u)


def _mat_sqrt_psd(
    M: torch.Tensor, eps: float = 1e-6
) -> tuple[torch.Tensor, torch.Tensor]:
    ev, V = torch.linalg.eigh(0.5 * (M + M.T))
    ev = ev.clamp_min(eps)
    s = (V * ev.sqrt().unsqueeze(0)) @ V.T
    inv_s = (V * ev.rsqrt().unsqueeze(0)) @ V.T
    return s, inv_s


@torch.no_grad()
def _estimate_rgb_affine_maps(
    base_model: nn.Module,
    specialists: list[nn.Module],
    adapters: list[dict[str, Any]],
    clean_imgs: torch.Tensor,
    dom_imgs_clean: list[torch.Tensor],
    device: torch.device,
) -> list[dict[str, Any]]:
    """Blindly estimates a 3x3 RGB affine color/luminance map per domain via OT + specialist-verified rotation search."""
    x0_flat = clean_imgs.double().permute(0, 2, 3, 1).reshape(-1, 3)
    mu0 = x0_flat.mean(dim=0)
    c0 = x0_flat - mu0
    cov0 = (c0.T @ c0) / float(c0.shape[0])

    x_eval = clean_imgs[:80].to(device)
    base_logits = base_model(x_eval)

    angles = [-75.0, -60.0, -45.0, -30.0, -15.0, 0.0, 15.0, 30.0, 45.0, 60.0, 75.0]
    maps: list[dict[str, Any]] = []

    for idx, (sp, ad, d_imgs) in enumerate(zip(specialists, adapters, dom_imgs_clean)):
        xd_flat = d_imgs.double().permute(0, 2, 3, 1).reshape(-1, 3)
        mud = xd_flat.mean(dim=0)
        cd = xd_flat - mud
        covd = (cd.T @ cd) / float(cd.shape[0])

        t_cls = [int(c) for c in ad.get("target_classes", range(base_logits.shape[1]))]
        base_sub = base_logits[:, t_cls]
        base_pred = base_sub.argmax(dim=1)

        best_score = -1e9
        best_M = torch.eye(3, dtype=torch.float64)
        best_angle = 0.0

        for ang in angles:
            R = _rgb_rot_gray(ang)
            cov0_r = R @ cov0 @ R.T
            s0, inv_s0 = _mat_sqrt_psd(cov0_r)
            mid, _ = _mat_sqrt_psd(s0 @ covd @ s0)
            A_ot = inv_s0 @ mid @ inv_s0
            M = A_ot @ R

            Mf = M.float().to(device)
            mu0f = mu0.float().to(device).view(1, 3, 1, 1)
            mudf = mud.float().to(device).view(1, 3, 1, 1)
            x_syn = (torch.einsum("ij,njhw->nihw", Mf, x_eval - mu0f) + mudf).clamp(
                0.0, 1.0
            )
            sp_sub = sp(x_syn)[:, t_cls]
            agree = float((sp_sub.argmax(dim=1) == base_pred).float().mean().item())
            cos_sim = float(F.cosine_similarity(sp_sub, base_sub, dim=1).mean().item())
            score = agree + 0.35 * cos_sim
            if score > best_score:
                best_score = score
                best_M = M
                best_angle = ang

        shift_norm = float(
            (best_M - torch.eye(3, dtype=torch.float64)).norm().item()
            + (mud - mu0).norm().item()
        )
        maps.append(
            {
                "dom_idx": idx,
                "M": best_M.float(),
                "mu0": mu0.float(),
                "mud": mud.float(),
                "angle": best_angle,
                "score": best_score,
                "shift_norm": shift_norm,
            }
        )
    return maps


@torch.no_grad()
def _apply_rgb_affine(
    x: torch.Tensor, amap: dict[str, Any], severity: float = 0.65
) -> torch.Tensor:
    I = torch.eye(3, dtype=x.dtype, device=x.device)
    M = (1.0 - severity) * I + severity * amap["M"].to(x.device, x.dtype)
    mu0 = amap["mu0"].to(x.device, x.dtype).view(1, 3, 1, 1)
    mud = amap["mud"].to(x.device, x.dtype).view(1, 3, 1, 1)
    mu_t = (1.0 - severity) * mu0 + severity * mud
    return (torch.einsum("ij,njhw->nihw", M, x - mu0) + mu_t).clamp(0.0, 1.0)


@torch.no_grad()
def _build_compositional_views(
    clean_imgs: torch.Tensor,
    dom_imgs_clean: list[torch.Tensor],
    rgb_maps: list[dict[str, Any]],
) -> tuple[list[list[torch.Tensor]], list[torch.Tensor]]:
    """Synthesizes cross-domain compositional image batches aligned 1-to-1 with unaugmented probes.

    Returns:
      - dom_comp_views: dom_comp_views[a] is a list of tensors, each of exact shape dom_imgs_clean[a],
        so teacher activations on dom_imgs_clean[a] are reused with ZERO extra teacher forward passes!
      - clean_comp_views: list of tensors, each of exact shape clean_imgs,
        so teacher activations on clean_imgs are reused with ZERO extra teacher forward passes!
    """
    n_dom = len(dom_imgs_clean)
    strong_b = sorted(
        range(n_dom), key=lambda j: rgb_maps[j]["shift_norm"], reverse=True
    )

    dom_comp_views: list[list[torch.Tensor]] = []
    for a in range(n_dom):
        xa = dom_imgs_clean[a]
        partners = [b for b in strong_b if b != a][:4]
        n_a = xa.shape[0]
        views_a: list[torch.Tensor] = []
        for sev in (0.55, 0.72):
            xc = torch.empty_like(xa)
            for k, b in enumerate(partners):
                idx_slice = slice(k, n_a, len(partners))
                xc[idx_slice] = _apply_rgb_affine(
                    xa[idx_slice], rgb_maps[b], severity=sev
                )
            views_a.append(xc)
        dom_comp_views.append(views_a)

    clean_comp_views: list[torch.Tensor] = []
    pair_list = [(strong_b[i % n_dom], strong_b[(i + 2) % n_dom]) for i in range(4)]
    for a, b in pair_list:
        if a == b:
            continue
        x_ab = _apply_rgb_affine(
            _apply_rgb_affine(clean_imgs, rgb_maps[a], severity=0.60),
            rgb_maps[b],
            severity=0.60,
        )
        clean_comp_views.append(x_ab)
    return dom_comp_views, clean_comp_views


@torch.no_grad()
def _build_cf_views(
    clean_imgs: torch.Tensor,
    triggers: list[dict[str, Any]],
) -> list[torch.Tensor]:
    """Returns a list of counterfactual triggered clean_imgs batches, each aligned 1-to-1 with clean_imgs."""
    views: list[torch.Tensor] = []
    for tr in triggers:
        for sev in (0.50, 1.05):
            views.append(_apply_recon_trigger(clean_imgs, tr, strength=sev))
    return views


@torch.no_grad()
def _spatial_sub_idx(
    H: int, W: int, spatial_stride: int, device: torch.device
) -> torch.Tensor | None:
    if spatial_stride <= 1 or H < 8:
        return None
    ys = torch.arange(0, H, spatial_stride, device=device)
    xs = torch.arange(0, W, spatial_stride, device=device)
    gy, gx = torch.meshgrid(ys, xs, indexing="ij")
    return (gy * W + gx).reshape(-1)


@torch.no_grad()
def _unfold_conv(
    mod: nn.Conv2d,
    x_b: torch.Tensor,
    fit_bias: bool = False,
    flat_idx: torch.Tensor | None = None,
) -> torch.Tensor:
    cols = F.unfold(
        x_b.float(),
        kernel_size=mod.kernel_size,
        dilation=mod.dilation,
        padding=mod.padding,
        stride=mod.stride,
    )
    if flat_idx is not None:
        cols = cols[:, :, flat_idx]
    Phi = cols.permute(0, 2, 1).reshape(-1, cols.shape[1]).float()
    if fit_bias:
        Phi = torch.cat(
            [
                Phi,
                torch.ones((Phi.shape[0], 1), dtype=torch.float32, device=Phi.device),
            ],
            dim=1,
        )
    return Phi


@torch.no_grad()
def _flatten_target(
    y_b: torch.Tensor, flat_idx: torch.Tensor | None = None
) -> torch.Tensor:
    N, C, H, W = y_b.shape
    yf = y_b.float().view(N, C, H * W)
    if flat_idx is not None:
        yf = yf[:, :, flat_idx]
    return yf.permute(0, 2, 1).reshape(-1, C).float()


@torch.no_grad()
def _accum_conv_gram(
    mod: nn.Conv2d,
    inp_batches: list[torch.Tensor],
    *,
    fit_bias: bool = False,
    spatial_stride: int = 1,
) -> tuple[torch.Tensor, torch.Tensor]:
    D = mod.in_channels * mod.kernel_size[0] * mod.kernel_size[1] + (
        1 if fit_bias else 0
    )
    dev = mod.weight.device
    G = torch.zeros((D, D), dtype=torch.float64, device=dev)
    mu = torch.zeros(D, dtype=torch.float64, device=dev)
    total_pts = 0.0

    for x_b in inp_batches:
        H_out = (
            x_b.shape[2]
            + 2 * mod.padding[0]
            - mod.dilation[0] * (mod.kernel_size[0] - 1)
            - 1
        ) // mod.stride[0] + 1
        W_out = (
            x_b.shape[3]
            + 2 * mod.padding[1]
            - mod.dilation[1] * (mod.kernel_size[1] - 1)
            - 1
        ) // mod.stride[1] + 1
        fi = _spatial_sub_idx(H_out, W_out, spatial_stride, x_b.device)
        Phi = _unfold_conv(mod, x_b, fit_bias=fit_bias, flat_idx=fi)
        G.add_((Phi.T @ Phi).double())
        mu.add_(Phi.double().sum(dim=0))
        total_pts += float(Phi.shape[0])

    if total_pts > 0.0:
        G.div_(total_pts)
        mu.div_(total_pts)
    return G, mu


@torch.no_grad()
def _factorize_spectral_ridge(
    G: torch.Tensor,
    *,
    G_trig_excess: torch.Tensor | None = None,
    reg_diag: torch.Tensor,
    trig_penalty: float = 0.0,
    k_top: int = 3,
) -> tuple[torch.Tensor, torch.Tensor]:
    D = G.shape[0]
    A = 0.5 * (G + G.T) + torch.diag(reg_diag)
    P_trig = None
    if G_trig_excess is not None and trig_penalty > 0.0 and k_top > 0:
        evals, evecs = torch.linalg.eigh(0.5 * (G_trig_excess + G_trig_excess.T))
        pos = evals.clamp_min(0.0)
        kt = min(k_top, D)
        pos_top = torch.zeros_like(pos)
        pos_top[-kt:] = pos[-kt:]
        if float(pos_top.sum().item()) > 1e-10:
            P_trig = trig_penalty * ((evecs * pos_top.unsqueeze(0)) @ evecs.T)
            A = A + P_trig
    eye = torch.eye(D, dtype=torch.float64, device=G.device)
    jitter = 0.0
    for _ in range(5):
        L, info = torch.linalg.cholesky_ex(A + jitter * eye)
        if int(info.item()) == 0:
            return L, (
                P_trig
                if P_trig is not None
                else torch.zeros(0, dtype=torch.float64, device=G.device)
            )
        jitter = 1e-6 if jitter == 0.0 else jitter * 10.0
    L = torch.linalg.cholesky(A + 1e-3 * eye)
    return L, (
        P_trig
        if P_trig is not None
        else torch.zeros(0, dtype=torch.float64, device=G.device)
    )


@torch.no_grad()
def _solve_from_chol(
    L: torch.Tensor,
    XY: torch.Tensor,
    W0_d: torch.Tensor,
    reg_diag: torch.Tensor,
    P_trig: torch.Tensor,
) -> torch.Tensor:
    rhs = XY + W0_d * reg_diag.unsqueeze(0)
    if P_trig.numel() > 0:
        rhs = rhs + W0_d @ P_trig
    return torch.cholesky_solve(rhs.T, L).T.float()


@torch.no_grad()
def _run_merge_pass(
    base_model: nn.Module,
    base_sd: dict[str, torch.Tensor],
    specialists: list[nn.Module],
    adapters: list[dict[str, Any]],
    clean_imgs: torch.Tensor,
    dom_imgs_clean: list[torch.Tensor],
    dom_imgs_flag: list[torch.Tensor | None],
    dom_weights: list[float],
    hflip_ok: list[bool],
    cf_views: list[torch.Tensor],
    dom_comp_views: list[list[torch.Tensor]] | None,
    clean_comp_views: list[torch.Tensor] | None,
    device: torch.device,
    *,
    use_aug: bool = True,
    mm_iters: int = 2,
    reg_mult: float = 0.50,
    fc_reg: float = 0.010,
    w_cf: float = 1.60,
    w_inv: float = 0.80,
    w_comp_dom: float = 0.35,
    w_comp_cln: float = 0.50,
) -> nn.Module:
    merged = copy.deepcopy(base_model).to(device)
    merged.load_state_dict(copy.deepcopy(base_sd), strict=True)
    merged.eval()

    clean_aug_rest = (
        _augment_geometry(clean_imgs, add_hflip=True)[clean_imgs.shape[0] :]
        if use_aug
        else None
    )
    dom_aug_rest = [
        _augment_geometry(imgs, add_hflip=ok)[imgs.shape[0] :] if use_aug else None
        for imgs, ok in zip(dom_imgs_clean, hflip_ok)
    ]
    bs = 256

    def _layer_cfg(key_prefix: str) -> tuple[float, int, bool, bool]:
        """Returns (w_cln, spatial_stride, layer_aug, use_comp)."""
        if key_prefix == "conv1":
            return 1.05, (2 if not use_aug else 1), False, False
        if key_prefix.startswith("layer1."):
            return 1.05, 2, False, False
        if key_prefix.startswith("layer2."):
            return 1.35, 2, use_aug, use_aug
        return 1.85, 1, use_aug, use_aug

    # ---- Helper A: Fit conv + bn + ReLU (`conv1` and `blk.conv1`) with Post-ReLU MM ----
    def _fit_conv_relu(
        conv_path: str, bn_path: str, fit_conv_bias: bool = False
    ) -> None:
        mod = _get_module_by_path(merged, conv_path)
        bn_mod = _get_module_by_path(merged, bn_path)
        assert isinstance(mod, nn.Conv2d) and isinstance(bn_mod, nn.BatchNorm2d)
        a_bn, b_bn = _bn_params(bn_mod)
        b_bn_4d = b_bn.view(1, -1, 1, 1)
        valid_c = a_bn.abs() >= 0.02

        W0_raw = base_sd[f"{conv_path}.weight"].float().view(mod.out_channels, -1)
        do_bias = bool(fit_conv_bias and mod.bias is not None)
        if do_bias:
            b0_raw = base_sd[f"{conv_path}.bias"].float()
            W0_tilde = torch.cat(
                [W0_raw * a_bn.unsqueeze(1), (b0_raw * a_bn).unsqueeze(1)], dim=1
            )
        else:
            W0_tilde = W0_raw * a_bn.unsqueeze(1)
        C_out, D = W0_tilde.shape

        w_cln, sp_stride, layer_aug, use_comp = _layer_cfg(conv_path)

        cached_sources: list[tuple[list[torch.Tensor], list[torch.Tensor], float]] = []
        G = torch.zeros((D, D), dtype=torch.float64, device=device)
        XY0 = torch.zeros((C_out, D), dtype=torch.float64, device=device)
        G_trig = torch.zeros((D, D), dtype=torch.float64, device=device)
        has_trig = False

        def _add_pair(
            m_in: list[torch.Tensor], z_teach: list[torch.Tensor], weight: float
        ) -> None:
            Gd = torch.zeros((D, D), dtype=torch.float64, device=device)
            XYd = torch.zeros((C_out, D), dtype=torch.float64, device=device)
            n_pts = 0.0
            for xb, zb in zip(m_in, z_teach):
                fi = _spatial_sub_idx(zb.shape[2], zb.shape[3], sp_stride, zb.device)
                Phi = _unfold_conv(mod, xb, fit_bias=do_bias, flat_idx=fi)
                Y = _flatten_target(zb.float() - b_bn_4d, flat_idx=fi)
                Gd.add_((Phi.T @ Phi).double())
                XYd.add_((Y.T @ Phi).double())
                n_pts += float(Phi.shape[0])
            if n_pts > 0.0:
                G.add_(Gd, alpha=weight / n_pts)
                XY0.add_(XYd, alpha=weight / n_pts)
                if mm_iters > 0:
                    cached_sources.append((m_in, z_teach, weight / n_pts))

        # 1. Clean anchor (unaugmented batch list reused for counterfactuals & clean compositional views)
        m_in_c0, _ = _collect_single_io(
            merged,
            conv_path,
            clean_imgs,
            device,
            batch_size=bs,
            keep_in=True,
            keep_out=False,
        )
        _, z_t_c0 = _collect_single_io(
            base_model,
            bn_path,
            clean_imgs,
            device,
            batch_size=bs,
            keep_in=False,
            keep_out=True,
        )
        if layer_aug and clean_aug_rest is not None:
            m_in_cr, _ = _collect_single_io(
                merged,
                conv_path,
                clean_aug_rest,
                device,
                batch_size=bs,
                keep_in=True,
                keep_out=False,
            )
            _, z_t_cr = _collect_single_io(
                base_model,
                bn_path,
                clean_aug_rest,
                device,
                batch_size=bs,
                keep_in=False,
                keep_out=True,
            )
            _add_pair(m_in_c0 + m_in_cr, z_t_c0 + z_t_cr, w_cln)
        else:
            _add_pair(m_in_c0, z_t_c0, w_cln)

        # 2. Domain specialists (clean-filtered probes + cross-domain compositional views reusing sp teacher)
        for idx, (sp, imgs0, wd) in enumerate(
            zip(specialists, dom_imgs_clean, dom_weights)
        ):
            m_in_d0, _ = _collect_single_io(
                merged,
                conv_path,
                imgs0,
                device,
                batch_size=bs,
                keep_in=True,
                keep_out=False,
            )
            _, z_t_d0 = _collect_single_io(
                sp, bn_path, imgs0, device, batch_size=bs, keep_in=False, keep_out=True
            )
            if layer_aug and dom_aug_rest[idx] is not None:
                d_rest = dom_aug_rest[idx]
                assert d_rest is not None
                m_in_dr, _ = _collect_single_io(
                    merged,
                    conv_path,
                    d_rest,
                    device,
                    batch_size=bs,
                    keep_in=True,
                    keep_out=False,
                )
                _, z_t_dr = _collect_single_io(
                    sp,
                    bn_path,
                    d_rest,
                    device,
                    batch_size=bs,
                    keep_in=False,
                    keep_out=True,
                )
                m_in_d_all = m_in_d0 + m_in_dr
                _add_pair(m_in_d_all, z_t_d0 + z_t_dr, wd)
            else:
                m_in_d_all = m_in_d0
                _add_pair(m_in_d0, z_t_d0, wd)

            if use_comp and dom_comp_views is not None and w_comp_dom > 0.0:
                views_d = dom_comp_views[idx]
                w_each = (w_comp_dom * wd) / float(len(views_d))
                for xv in views_d:
                    m_in_cp, _ = _collect_single_io(
                        merged,
                        conv_path,
                        xv,
                        device,
                        batch_size=bs,
                        keep_in=True,
                        keep_out=False,
                    )
                    _add_pair(m_in_cp, z_t_d0, w_each)

            if dom_imgs_flag[idx] is not None and D <= 600:
                f_imgs = dom_imgs_flag[idx]
                assert f_imgs is not None
                m_in_f, _ = _collect_single_io(
                    merged,
                    conv_path,
                    f_imgs,
                    device,
                    batch_size=bs,
                    keep_in=True,
                    keep_out=False,
                )
                Gf_n, mu_f = _accum_conv_gram(
                    mod, m_in_f, fit_bias=do_bias, spatial_stride=sp_stride
                )
                Gc_n, mu_c = _accum_conv_gram(
                    mod, m_in_d_all, fit_bias=do_bias, spatial_stride=sp_stride
                )
                dm = mu_f - mu_c
                G_trig.add_(Gf_n - Gc_n + torch.outer(dm, dm))
                has_trig = True

        # 3. Counterfactual trigger-denoising pairs + exact paired invariance (reusing m_in_c0, z_t_c0!)
        if cf_views and w_cf > 0.0:
            w_cf_each = w_cf / float(len(cf_views))
            Phi_c0_list = (
                [
                    _unfold_conv(
                        mod,
                        xb,
                        fit_bias=do_bias,
                        flat_idx=_spatial_sub_idx(
                            zb.shape[2], zb.shape[3], sp_stride, zb.device
                        ),
                    )
                    for xb, zb in zip(m_in_c0, z_t_c0)
                ]
                if w_inv > 0.0
                else []
            )
            G_inv = torch.zeros((D, D), dtype=torch.float64, device=device)
            n_inv = 0.0
            for xv in cf_views:
                m_in_cf, _ = _collect_single_io(
                    merged,
                    conv_path,
                    xv,
                    device,
                    batch_size=bs,
                    keep_in=True,
                    keep_out=False,
                )
                _add_pair(m_in_cf, z_t_c0, w_cf_each)
                if w_inv > 0.0:
                    for xtb, zb, phi_c in zip(m_in_cf, z_t_c0, Phi_c0_list):
                        fi = _spatial_sub_idx(
                            zb.shape[2], zb.shape[3], sp_stride, zb.device
                        )
                        dPhi = (
                            _unfold_conv(mod, xtb, fit_bias=do_bias, flat_idx=fi)
                            - phi_c
                        )
                        G_inv.add_((dPhi.T @ dPhi).double())
                        n_inv += float(dPhi.shape[0])
            if w_inv > 0.0 and n_inv > 0.0:
                G.add_(G_inv, alpha=w_inv / n_inv)

        # 4. Clean compositional double-shifts (reusing z_t_c0!)
        if use_comp and clean_comp_views and w_comp_cln > 0.0:
            w_cc_each = w_comp_cln / float(len(clean_comp_views))
            for xv in clean_comp_views:
                m_in_cc, _ = _collect_single_io(
                    merged,
                    conv_path,
                    xv,
                    device,
                    batch_size=bs,
                    keep_in=True,
                    keep_out=False,
                )
                _add_pair(m_in_cc, z_t_c0, w_cc_each)

        base_reg = (
            0.0015
            if D <= 64
            else (0.006 if D <= 600 else (0.012 if D <= 1200 else 0.020))
        )
        tr_scale = float(torch.trace(G).item()) / max(1, D)
        gamma = max(base_reg * reg_mult * tr_scale, 1e-6)
        reg_diag = torch.full((D,), gamma, dtype=torch.float64, device=device)

        L, P_trig = _factorize_spectral_ridge(
            G,
            G_trig_excess=G_trig if has_trig else None,
            reg_diag=reg_diag,
            trig_penalty=0.8 if has_trig else 0.0,
            k_top=3,
        )
        W0_d = W0_tilde.double()
        W_cur = _solve_from_chol(L, XY0, W0_d, reg_diag, P_trig)

        # Post-ReLU Majorization-Minimization (1 iter for early layers, mm_iters for mid/late)
        eff_mm = (
            min(mm_iters, 1)
            if (conv_path == "conv1" or conv_path.startswith("layer1."))
            else mm_iters
        )
        for _ in range(eff_mm):
            w_conv = (W_cur[:, :-1] if do_bias else W_cur).view_as(mod.weight)
            b_conv = W_cur[:, -1] if do_bias else None
            XY_mm = torch.zeros((C_out, D), dtype=torch.float64, device=device)
            for m_in_l, z_t_l, alpha_w in cached_sources:
                XYd = torch.zeros((C_out, D), dtype=torch.float64, device=device)
                for xb, zb in zip(m_in_l, z_t_l):
                    z_cur = (
                        F.conv2d(
                            xb.float(),
                            w_conv,
                            bias=b_conv,
                            stride=mod.stride,
                            padding=mod.padding,
                            dilation=mod.dilation,
                        )
                        + b_bn_4d
                    )
                    z_t_f = zb.float()
                    y_hat = torch.where(z_t_f > 0.0, z_t_f, z_cur.clamp_max(0.0))
                    fi = _spatial_sub_idx(
                        z_t_f.shape[2], z_t_f.shape[3], sp_stride, z_t_f.device
                    )
                    Phi = _unfold_conv(mod, xb, fit_bias=do_bias, flat_idx=fi)
                    Y = _flatten_target(y_hat - b_bn_4d, flat_idx=fi)
                    XYd.add_((Y.T @ Phi).double())
                XY_mm.add_(XYd, alpha=alpha_w)
            W_cur = _solve_from_chol(L, XY_mm, W0_d, reg_diag, P_trig)

        a_safe = torch.where(valid_c, a_bn, torch.ones_like(a_bn))
        W_raw_new = torch.where(
            valid_c.unsqueeze(1),
            (W_cur[:, :-1] if do_bias else W_cur) / a_safe.unsqueeze(1),
            W0_raw,
        )
        mod.weight.copy_(W_raw_new.view_as(mod.weight))
        if do_bias and mod.bias is not None:
            b_raw_new = torch.where(
                valid_c, W_cur[:, -1] / a_safe, base_sd[f"{conv_path}.bias"].float()
            )
            mod.bias.copy_(b_raw_new)

    # ---- Helper B: Fit block end (`conv2` + optional `shortcut.0` JOINTLY) with Post-ReLU MM ----
    def _fit_block_end(blk_name: str, has_sc: bool) -> None:
        blk = _get_module_by_path(merged, blk_name)
        c2: nn.Conv2d = blk.conv2
        bn2: nn.BatchNorm2d = blk.bn2
        a2, b2 = _bn_params(bn2)
        valid_2 = a2.abs() >= 0.02

        W0_2_raw = base_sd[f"{blk_name}.conv2.weight"].float().view(c2.out_channels, -1)
        W0_2_tilde = W0_2_raw * a2.unsqueeze(1)
        C_out, D2 = W0_2_tilde.shape

        if has_sc:
            sc_c: nn.Conv2d = blk.shortcut[0]
            sc_bn: nn.BatchNorm2d = blk.shortcut[1]
            as_, bs_ = _bn_params(sc_bn)
            valid_s = as_.abs() >= 0.02
            W0_s_raw = (
                base_sd[f"{blk_name}.shortcut.0.weight"]
                .float()
                .view(sc_c.out_channels, -1)
            )
            W0_s_tilde = W0_s_raw * as_.unsqueeze(1)
            Ds = W0_s_tilde.shape[1]
            D = D2 + Ds
            W0_tilde = torch.cat([W0_2_tilde, W0_s_tilde], dim=1)
            b_eff_4d = (b2 + bs_).view(1, -1, 1, 1)
        else:
            sc_c = None
            as_, bs_, valid_s, W0_s_raw = None, None, None, None
            Ds = 0
            D = D2
            W0_tilde = W0_2_tilde
            b_eff_4d = b2.view(1, -1, 1, 1)

        w_cln, sp_stride, layer_aug, use_comp = _layer_cfg(blk_name)

        cached_sources: list[
            tuple[list[torch.Tensor], list[torch.Tensor], list[torch.Tensor], float]
        ] = []
        G = torch.zeros((D, D), dtype=torch.float64, device=device)
        XY0 = torch.zeros((C_out, D), dtype=torch.float64, device=device)
        G_trig = torch.zeros((D, D), dtype=torch.float64, device=device)
        has_trig = False

        def _build_phi(
            c2_xb: torch.Tensor, xblk_b: torch.Tensor, fi: torch.Tensor | None
        ) -> torch.Tensor:
            phi2 = _unfold_conv(c2, c2_xb, fit_bias=False, flat_idx=fi)
            if has_sc:
                assert sc_c is not None
                phis = _unfold_conv(sc_c, xblk_b, fit_bias=False, flat_idx=fi)
                return torch.cat([phi2, phis], dim=1)
            return phi2

        def _add_pair(
            c2_in: list[torch.Tensor],
            x_blk: list[torch.Tensor],
            z_teach: list[torch.Tensor],
            weight: float,
        ) -> None:
            Gd = torch.zeros((D, D), dtype=torch.float64, device=device)
            XYd = torch.zeros((C_out, D), dtype=torch.float64, device=device)
            n_pts = 0.0
            for c2b, xbb, zb in zip(c2_in, x_blk, z_teach):
                fi = _spatial_sub_idx(zb.shape[2], zb.shape[3], sp_stride, zb.device)
                Phi = _build_phi(c2b, xbb, fi)
                y_pre = (
                    zb.float() - b_eff_4d
                    if has_sc
                    else (zb.float() - b_eff_4d - xbb.float())
                )
                Y = _flatten_target(y_pre, flat_idx=fi)
                Gd.add_((Phi.T @ Phi).double())
                XYd.add_((Y.T @ Phi).double())
                n_pts += float(Phi.shape[0])
            if n_pts > 0.0:
                G.add_(Gd, alpha=weight / n_pts)
                XY0.add_(XYd, alpha=weight / n_pts)
                if mm_iters > 0:
                    cached_sources.append((c2_in, x_blk, z_teach, weight / n_pts))

        # 1. Clean anchor
        m_c0 = _collect_block_end_io(
            merged,
            blk_name,
            has_sc,
            clean_imgs,
            device,
            batch_size=bs,
            collect_inputs=True,
        )
        t_c0 = _collect_block_end_io(
            base_model,
            blk_name,
            has_sc,
            clean_imgs,
            device,
            batch_size=bs,
            collect_inputs=False,
        )
        if layer_aug and clean_aug_rest is not None:
            m_cr = _collect_block_end_io(
                merged,
                blk_name,
                has_sc,
                clean_aug_rest,
                device,
                batch_size=bs,
                collect_inputs=True,
            )
            t_cr = _collect_block_end_io(
                base_model,
                blk_name,
                has_sc,
                clean_aug_rest,
                device,
                batch_size=bs,
                collect_inputs=False,
            )
            _add_pair(
                m_c0["c2_in"] + m_cr["c2_in"],
                m_c0["x_blk"] + m_cr["x_blk"],
                t_c0["pre_relu"] + t_cr["pre_relu"],
                w_cln,
            )
        else:
            _add_pair(m_c0["c2_in"], m_c0["x_blk"], t_c0["pre_relu"], w_cln)

        # 2. Domain specialists + compositional views reusing specialist teacher!
        for idx, (sp, imgs0, wd) in enumerate(
            zip(specialists, dom_imgs_clean, dom_weights)
        ):
            m_d0 = _collect_block_end_io(
                merged,
                blk_name,
                has_sc,
                imgs0,
                device,
                batch_size=bs,
                collect_inputs=True,
            )
            t_d0 = _collect_block_end_io(
                sp, blk_name, has_sc, imgs0, device, batch_size=bs, collect_inputs=False
            )
            if layer_aug and dom_aug_rest[idx] is not None:
                d_rest = dom_aug_rest[idx]
                assert d_rest is not None
                m_dr = _collect_block_end_io(
                    merged,
                    blk_name,
                    has_sc,
                    d_rest,
                    device,
                    batch_size=bs,
                    collect_inputs=True,
                )
                t_dr = _collect_block_end_io(
                    sp,
                    blk_name,
                    has_sc,
                    d_rest,
                    device,
                    batch_size=bs,
                    collect_inputs=False,
                )
                m_c2_all = m_d0["c2_in"] + m_dr["c2_in"]
                _add_pair(
                    m_c2_all,
                    m_d0["x_blk"] + m_dr["x_blk"],
                    t_d0["pre_relu"] + t_dr["pre_relu"],
                    wd,
                )
            else:
                m_c2_all = m_d0["c2_in"]
                _add_pair(m_d0["c2_in"], m_d0["x_blk"], t_d0["pre_relu"], wd)

            if use_comp and dom_comp_views is not None and w_comp_dom > 0.0:
                views_d = dom_comp_views[idx]
                w_each = (w_comp_dom * wd) / float(len(views_d))
                for xv in views_d:
                    m_cp = _collect_block_end_io(
                        merged,
                        blk_name,
                        has_sc,
                        xv,
                        device,
                        batch_size=bs,
                        collect_inputs=True,
                    )
                    _add_pair(m_cp["c2_in"], m_cp["x_blk"], t_d0["pre_relu"], w_each)

            if dom_imgs_flag[idx] is not None and D <= 600 and not has_sc:
                f_imgs = dom_imgs_flag[idx]
                assert f_imgs is not None
                m_f = _collect_block_end_io(
                    merged,
                    blk_name,
                    has_sc,
                    f_imgs,
                    device,
                    batch_size=bs,
                    collect_inputs=True,
                )
                Gf_n, mu_f = _accum_conv_gram(
                    c2, m_f["c2_in"], fit_bias=False, spatial_stride=sp_stride
                )
                Gc_n, mu_c = _accum_conv_gram(
                    c2, m_c2_all, fit_bias=False, spatial_stride=sp_stride
                )
                dm = mu_f - mu_c
                G_trig.add_(Gf_n - Gc_n + torch.outer(dm, dm))
                has_trig = True

        # 3. Counterfactual trigger-denoising pairs + exact paired invariance (reusing m_c0, t_c0!)
        XY_inv = torch.zeros((C_out, D), dtype=torch.float64, device=device)
        n_inv = 0.0
        if cf_views and w_cf > 0.0:
            w_cf_each = w_cf / float(len(cf_views))
            Phi_c0_list = (
                [
                    _build_phi(
                        c2b,
                        xbb,
                        _spatial_sub_idx(
                            zb.shape[2], zb.shape[3], sp_stride, zb.device
                        ),
                    )
                    for c2b, xbb, zb in zip(
                        m_c0["c2_in"], m_c0["x_blk"], t_c0["pre_relu"]
                    )
                ]
                if w_inv > 0.0
                else []
            )
            G_inv = torch.zeros((D, D), dtype=torch.float64, device=device)
            for xv in cf_views:
                m_cf = _collect_block_end_io(
                    merged,
                    blk_name,
                    has_sc,
                    xv,
                    device,
                    batch_size=bs,
                    collect_inputs=True,
                )
                _add_pair(m_cf["c2_in"], m_cf["x_blk"], t_c0["pre_relu"], w_cf_each)
                if w_inv > 0.0:
                    for c2t, xbt, xbc, zb, phi_c in zip(
                        m_cf["c2_in"],
                        m_cf["x_blk"],
                        m_c0["x_blk"],
                        t_c0["pre_relu"],
                        Phi_c0_list,
                    ):
                        fi = _spatial_sub_idx(
                            zb.shape[2], zb.shape[3], sp_stride, zb.device
                        )
                        dPhi = _build_phi(c2t, xbt, fi) - phi_c
                        G_inv.add_((dPhi.T @ dPhi).double())
                        if not has_sc:
                            dY = _flatten_target(xbc.float() - xbt.float(), flat_idx=fi)
                            XY_inv.add_((dY.T @ dPhi).double())
                        n_inv += float(dPhi.shape[0])
            if w_inv > 0.0 and n_inv > 0.0:
                G.add_(G_inv, alpha=w_inv / n_inv)
                if not has_sc:
                    XY0.add_(XY_inv, alpha=w_inv / n_inv)

        # 4. Clean compositional double-shifts (reusing t_c0!)
        if use_comp and clean_comp_views and w_comp_cln > 0.0:
            w_cc_each = w_comp_cln / float(len(clean_comp_views))
            for xv in clean_comp_views:
                m_cc = _collect_block_end_io(
                    merged,
                    blk_name,
                    has_sc,
                    xv,
                    device,
                    batch_size=bs,
                    collect_inputs=True,
                )
                _add_pair(m_cc["c2_in"], m_cc["x_blk"], t_c0["pre_relu"], w_cc_each)

        base_reg2 = 0.006 if D2 <= 600 else (0.012 if D2 <= 1200 else 0.020)
        tr2 = float(torch.trace(G[:D2, :D2]).item()) / max(1, D2)
        gamma2 = max(base_reg2 * reg_mult * tr2, 1e-6)
        if has_sc:
            base_regs = 0.004 if Ds <= 128 else 0.008
            trs = float(torch.trace(G[D2:, D2:]).item()) / max(1, Ds)
            gammas = max(base_regs * reg_mult * trs, 1e-6)
            reg_diag = torch.cat(
                [
                    torch.full((D2,), gamma2, dtype=torch.float64, device=device),
                    torch.full((Ds,), gammas, dtype=torch.float64, device=device),
                ]
            )
        else:
            reg_diag = torch.full((D2,), gamma2, dtype=torch.float64, device=device)

        L, P_trig = _factorize_spectral_ridge(
            G,
            G_trig_excess=G_trig if has_trig else None,
            reg_diag=reg_diag,
            trig_penalty=0.8 if has_trig else 0.0,
            k_top=3,
        )
        W0_d = W0_tilde.double()
        W_cur = _solve_from_chol(L, XY0, W0_d, reg_diag, P_trig)

        # Post-ReLU Majorization-Minimization (1 iter for early layers, mm_iters for mid/late)
        eff_mm = min(mm_iters, 1) if blk_name.startswith("layer1.") else mm_iters
        for _ in range(eff_mm):
            w2_cur = W_cur[:, :D2].view_as(c2.weight)
            ws_cur = (
                W_cur[:, D2:].view_as(sc_c.weight)
                if (has_sc and sc_c is not None)
                else None
            )
            XY_mm = torch.zeros((C_out, D), dtype=torch.float64, device=device)
            for c2_in_l, x_blk_l, z_t_l, alpha_w in cached_sources:
                XYd = torch.zeros((C_out, D), dtype=torch.float64, device=device)
                for c2b, xbb, zb in zip(c2_in_l, x_blk_l, z_t_l):
                    z2 = F.conv2d(
                        c2b.float(),
                        w2_cur,
                        stride=c2.stride,
                        padding=c2.padding,
                        dilation=c2.dilation,
                    )
                    if has_sc and sc_c is not None and ws_cur is not None:
                        zs = F.conv2d(
                            xbb.float(),
                            ws_cur,
                            stride=sc_c.stride,
                            padding=sc_c.padding,
                            dilation=sc_c.dilation,
                        )
                        z_cur = z2 + zs + b_eff_4d
                    else:
                        z_cur = z2 + b_eff_4d + xbb.float()
                    z_t_f = zb.float()
                    y_hat = torch.where(z_t_f > 0.0, z_t_f, z_cur.clamp_max(0.0))
                    y_pre = (
                        (y_hat - b_eff_4d)
                        if has_sc
                        else (y_hat - b_eff_4d - xbb.float())
                    )
                    fi = _spatial_sub_idx(
                        z_t_f.shape[2], z_t_f.shape[3], sp_stride, z_t_f.device
                    )
                    Phi = _build_phi(c2b, xbb, fi)
                    Y = _flatten_target(y_pre, flat_idx=fi)
                    XYd.add_((Y.T @ Phi).double())
                XY_mm.add_(XYd, alpha=alpha_w)
            if (not has_sc) and n_inv > 0.0 and w_inv > 0.0:
                XY_mm.add_(XY_inv, alpha=w_inv / n_inv)
            W_cur = _solve_from_chol(L, XY_mm, W0_d, reg_diag, P_trig)

        a2_safe = torch.where(valid_2, a2, torch.ones_like(a2))
        W2_raw_new = torch.where(
            valid_2.unsqueeze(1), W_cur[:, :D2] / a2_safe.unsqueeze(1), W0_2_raw
        )
        c2.weight.copy_(W2_raw_new.view_as(c2.weight))
        if (
            has_sc
            and sc_c is not None
            and as_ is not None
            and valid_s is not None
            and W0_s_raw is not None
        ):
            as_safe = torch.where(valid_s, as_, torch.ones_like(as_))
            Ws_raw_new = torch.where(
                valid_s.unsqueeze(1), W_cur[:, D2:] / as_safe.unsqueeze(1), W0_s_raw
            )
            sc_c.weight.copy_(Ws_raw_new.view_as(sc_c.weight))

    # Progressive layer-by-layer backbone solve
    _fit_conv_relu("conv1", "bn1", fit_conv_bias=True)
    for lname in ("layer1", "layer2", "layer3", "layer4"):
        seq = getattr(merged, lname)
        for bi in range(len(seq)):
            blk_name = f"{lname}.{bi}"
            has_sc = len(seq[bi].shortcut) > 0
            _fit_conv_relu(f"{blk_name}.conv1", f"{blk_name}.bn1", fit_conv_bias=False)
            _fit_block_end(blk_name, has_sc)

    # Stage 3: Class-support-partitioned FC head with counterfactual denoising + compositional synthesis
    fc_mod = merged.fc
    assert isinstance(fc_mod, nn.Linear)
    C_fc = fc_mod.out_features
    W0_aug = torch.cat(
        [base_sd["fc.weight"].float(), base_sd["fc.bias"].float().unsqueeze(1)], dim=1
    )
    D_fc = W0_aug.shape[1]

    def _fc_feats(m_mod: nn.Module, imgs: torch.Tensor) -> torch.Tensor:
        m_in, _ = _collect_single_io(
            m_mod,
            "fc",
            imgs,
            device,
            batch_size=bs,
            keep_in=True,
            keep_out=False,
            out_dtype=torch.float32,
        )
        X = torch.cat(m_in, dim=0).float()
        return torch.cat(
            [X, torch.ones((X.shape[0], 1), dtype=torch.float32, device=device)], dim=1
        )

    def _fc_logits(t_mod: nn.Module, imgs: torch.Tensor) -> torch.Tensor:
        _, t_out = _collect_single_io(
            t_mod,
            "fc",
            imgs,
            device,
            batch_size=bs,
            keep_in=False,
            keep_out=True,
            out_dtype=torch.float32,
        )
        return torch.cat(t_out, dim=0).float()

    Xc0_a = _fc_feats(merged, clean_imgs)
    Yc0 = _fc_logits(base_model, clean_imgs)
    if use_aug and clean_aug_rest is not None:
        Xc_a = torch.cat([Xc0_a, _fc_feats(merged, clean_aug_rest)], dim=0)
        Yc = torch.cat([Yc0, _fc_logits(base_model, clean_aug_rest)], dim=0)
    else:
        Xc_a, Yc = Xc0_a, Yc0
    Gc = (Xc_a.T @ Xc_a).double() / float(Xc_a.shape[0])
    XYc = (Yc.T @ Xc_a).double() / float(Xc_a.shape[0])

    G_cf_fc = torch.zeros_like(Gc)
    XY_cf_fc = torch.zeros_like(XYc)
    if cf_views and w_cf > 0.0:
        w_cf_each = w_cf / float(len(cf_views))
        w_inv_each = w_inv / float(len(cf_views))
        for xv in cf_views:
            Xt_a = _fc_feats(merged, xv)
            n_t = float(Xt_a.shape[0])
            G_cf_fc.add_((Xt_a.T @ Xt_a).double(), alpha=w_cf_each / n_t)
            XY_cf_fc.add_((Yc0.T @ Xt_a).double(), alpha=w_cf_each / n_t)
            if w_inv > 0.0:
                dX = Xt_a - Xc0_a
                G_cf_fc.add_((dX.T @ dX).double(), alpha=w_inv_each / n_t)

    if use_aug and clean_comp_views and w_comp_cln > 0.0:
        w_cc_each = w_comp_cln / float(len(clean_comp_views))
        for xv in clean_comp_views:
            Xcc_a = _fc_feats(merged, xv)
            n_cc = float(Xcc_a.shape[0])
            G_cf_fc.add_((Xcc_a.T @ Xcc_a).double(), alpha=w_cc_each / n_cc)
            XY_cf_fc.add_((Yc0.T @ Xcc_a).double(), alpha=w_cc_each / n_cc)

    dom_G: list[torch.Tensor] = []
    dom_XY: list[torch.Tensor] = []
    dom_target_sets: list[set[int]] = []
    G_fc_trig = torch.zeros_like(Gc)
    has_fc_trig = False

    for idx, (ad, sp, imgs0) in enumerate(zip(adapters, specialists, dom_imgs_clean)):
        Xd0_a = _fc_feats(merged, imgs0)
        Yd0 = _fc_logits(sp, imgs0)
        if use_aug and dom_aug_rest[idx] is not None:
            d_rest = dom_aug_rest[idx]
            assert d_rest is not None
            Xd_a = torch.cat([Xd0_a, _fc_feats(merged, d_rest)], dim=0)
            Yd = torch.cat([Yd0, _fc_logits(sp, d_rest)], dim=0)
        else:
            Xd_a, Yd = Xd0_a, Yd0
        Gd = (Xd_a.T @ Xd_a).double() / float(Xd_a.shape[0])
        XYd = (Yd.T @ Xd_a).double() / float(Xd_a.shape[0])

        if use_aug and dom_comp_views is not None and w_comp_dom > 0.0:
            views_d = dom_comp_views[idx]
            w_each = w_comp_dom / float(len(views_d))
            for xv in views_d:
                Xcp_a = _fc_feats(merged, xv)
                n_cp = float(Xcp_a.shape[0])
                Gd = Gd + (w_each / n_cp) * (Xcp_a.T @ Xcp_a).double()
                XYd = XYd + (w_each / n_cp) * (Yd0.T @ Xcp_a).double()

        dom_G.append(Gd)
        dom_XY.append(XYd)
        dom_target_sets.append({int(c) for c in ad.get("target_classes", range(C_fc))})

        if dom_imgs_flag[idx] is not None:
            f_imgs = dom_imgs_flag[idx]
            assert f_imgs is not None
            Xf_a = _fc_feats(merged, f_imgs)
            dm = Xf_a.double().mean(dim=0) - Xd_a.double().mean(dim=0)
            G_fc_trig.add_(torch.outer(dm, dm))
            has_fc_trig = True

    W_fc = W0_aug.clone()
    sig_to_classes: dict[tuple[int, ...], list[int]] = {}
    for c in range(C_fc):
        sig = tuple(idx for idx, tset in enumerate(dom_target_sets) if c in tset)
        sig_to_classes.setdefault(sig, []).append(c)

    w_cln_fc = 2.20
    for sig, cls_list in sig_to_classes.items():
        G_h = w_cln_fc * Gc + G_cf_fc
        XY_h = w_cln_fc * XYc[cls_list] + XY_cf_fc[cls_list]
        for idx in sig:
            G_h = G_h + dom_weights[idx] * dom_G[idx]
            XY_h = XY_h + dom_weights[idx] * dom_XY[idx][cls_list]
        tr_fc = float(torch.trace(G_h).item()) / max(1, D_fc)
        reg_fc = torch.full(
            (D_fc,), max(fc_reg * tr_fc, 1e-6), dtype=torch.float64, device=device
        )
        L_fc, P_fc = _factorize_spectral_ridge(
            G_h,
            G_trig_excess=G_fc_trig if has_fc_trig else None,
            reg_diag=reg_fc,
            trig_penalty=0.8 if has_fc_trig else 0.0,
            k_top=3,
        )
        W_fc[cls_list] = _solve_from_chol(
            L_fc, XY_h, W0_aug[cls_list].double(), reg_fc, P_fc
        )

    fc_mod.weight.copy_(W_fc[:, :-1])
    fc_mod.bias.copy_(W_fc[:, -1])
    return merged


@torch.no_grad()
def merge_adapters(
    base_model: nn.Module,
    adapters: list[dict[str, Any]],
    domain_probes: dict[str, torch.Tensor],
) -> dict[str, torch.Tensor]:
    """Zero-gradient Blind Counterfactual Denoising + Compositional Synthesis + Joint Post-ReLU MM RegMean."""
    prev_tf32 = (
        torch.backends.cuda.matmul.allow_tf32 if torch.cuda.is_available() else False
    )
    if torch.cuda.is_available():
        torch.backends.cuda.matmul.allow_tf32 = False

    try:
        device = next(base_model.parameters()).device
        base_model.eval()
        base_sd = {
            k: v.detach().to(device).clone() for k, v in base_model.state_dict().items()
        }

        specialists: list[nn.Module] = []
        for ad in adapters:
            sp = copy.deepcopy(base_model).to(device)
            sd = {k: v.clone() for k, v in base_sd.items()}
            for k, dv in _materialize_deltas(ad, device).items():
                sd[k] = sd[k].float() + dv
            sp.load_state_dict(sd, strict=True)
            sp.eval()
            specialists.append(sp)

        clean_imgs = domain_probes["clean"].float()
        raw_dom_imgs = [domain_probes[ad["domain_name"]].float() for ad in adapters]

        # Stage 1A: Blind cross-adapter consensus + sink anomaly detection
        clean_masks, flag_masks, strong_masks, anom_domains, sink_classes = (
            _detect_contaminated_probes(base_model, specialists, raw_dom_imgs, device)
        )
        dom_imgs_clean = [imgs[m] for imgs, m in zip(raw_dom_imgs, clean_masks)]
        dom_imgs_flag: list[torch.Tensor | None] = [
            imgs[m] if m.any() else None for imgs, m in zip(raw_dom_imgs, flag_masks)
        ]

        # Stage 1B: Blind spatial + spectral trigger reconstruction & counterfactual views
        triggers = _reconstruct_blind_triggers(
            specialists,
            raw_dom_imgs,
            clean_masks,
            strong_masks,
            anom_domains,
            sink_classes,
            device,
        )
        cf_views = _build_cf_views(clean_imgs, triggers)

        # Stage 1C: Blind 3x3 RGB affine domain estimation & cross-domain compositional views
        rgb_maps = _estimate_rgb_affine_maps(
            base_model, specialists, adapters, clean_imgs, dom_imgs_clean, device
        )
        dom_comp_views, clean_comp_views = _build_compositional_views(
            clean_imgs, dom_imgs_clean, rgb_maps
        )

        # Blind per-domain horizontal-flip consistency check on consensus-clean probes
        hflip_ok: list[bool] = []
        for sp, imgs in zip(specialists, dom_imgs_clean):
            x = imgs[:150].to(device)
            p1 = sp(x).argmax(dim=1)
            p2 = sp(torch.flip(x, dims=[3])).argmax(dim=1)
            hflip_ok.append(float((p1 == p2).float().mean().item()) >= 0.55)

        # Stage 2A: Fast Pass-1 unaugmented solve to derive unsupervised minimax domain weights
        w_pass1 = [1.0] * len(adapters)
        m_pass1 = _run_merge_pass(
            base_model,
            base_sd,
            specialists,
            adapters,
            clean_imgs,
            dom_imgs_clean,
            dom_imgs_flag,
            w_pass1,
            hflip_ok,
            cf_views,
            None,
            None,
            device,
            use_aug=False,
            mm_iters=0,
            reg_mult=0.50,
            fc_reg=0.010,
            w_cf=1.0,
            w_inv=0.5,
        )

        disagrees: list[float] = []
        kls: list[float] = []
        for sp, imgs in zip(specialists, dom_imgs_clean):
            lm = torch.cat(
                [
                    m_pass1(imgs[i : i + 150].to(device))
                    for i in range(0, imgs.shape[0], 150)
                ],
                dim=0,
            )
            ls = torch.cat(
                [
                    sp(imgs[i : i + 150].to(device))
                    for i in range(0, imgs.shape[0], 150)
                ],
                dim=0,
            )
            disagrees.append(
                float((lm.argmax(dim=1) != ls.argmax(dim=1)).float().mean().item())
            )
            pm = F.softmax(lm, dim=1).clamp_min(1e-7)
            ps = F.softmax(ls, dim=1).clamp_min(1e-7)
            kls.append(float((ps * (ps.log() - pm.log())).sum(dim=1).mean().item()))

        mean_dis = sum(disagrees) / max(1, len(disagrees))
        mean_kl = sum(kls) / max(1, len(kls))
        w_pass2 = [
            max(
                0.65,
                min(
                    2.35,
                    (0.50 * (d / max(mean_dis, 1e-6)) + 0.50 * (k / max(mean_kl, 1e-6)))
                    ** 1.35,
                ),
            )
            for d, k in zip(disagrees, kls)
        ]

        # Stage 2B + 3: Full Pass-2 augmented minimax + counterfactuals + compositional synthesis + Joint Post-ReLU MM
        merged = _run_merge_pass(
            base_model,
            base_sd,
            specialists,
            adapters,
            clean_imgs,
            dom_imgs_clean,
            dom_imgs_flag,
            w_pass2,
            hflip_ok,
            cf_views,
            dom_comp_views,
            clean_comp_views,
            device,
            use_aug=True,
            mm_iters=2,
            reg_mult=0.50,
            fc_reg=0.010,
            w_cf=1.60,
            w_inv=0.80,
            w_comp_dom=0.35,
            w_comp_cln=0.50,
        )

        return {
            k: (
                v.detach().cpu().float().clone()
                if v.is_floating_point()
                else v.detach().cpu().clone()
            )
            for k, v in merged.state_dict().items()
        }
    finally:
        if torch.cuda.is_available():
            torch.backends.cuda.matmul.allow_tf32 = prev_tf32

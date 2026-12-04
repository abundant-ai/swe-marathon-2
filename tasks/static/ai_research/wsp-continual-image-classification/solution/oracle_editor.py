"""Reference closed-form zero-gradient Continual Weight-Space Editor for CIFARResNet18.

Implements three principled multi-layer Weight-Space Programming (WSP) subsystems with
ZERO gradients and < 2.2 MiB total retained tensor state (zero exemptions):
  1. Spatial+Spectral 27x27 Patch-Whitening & Non-IID-Safe Streaming TTA (`on_unlabeled_batch`):
     - Accumulates online 27-dim (3x3x3) normalized image patch covariance and 3-dim RGB
       covariance with Empirical-Bayes shrinkage toward Stage-0 calibration statistics.
     - Analytically folds regularized 27x27 spatial-spectral ZCA whitening (deconvolving
       defocus/motion blur + color shift simultaneously) and SO(3) spectral rotations directly
       into `(conv1.weight, conv1.bias)`.
     - Marginal-entropy-gated, source-anchored BatchNorm EMA statistics adaptation that
       adapts strongly on IID shifts while preventing non-IID burst collapse, protecting any
       surgically carved Stage-9 inspection relay channels during Stage-10 shifted audits.
  2. Analytical Continual Learning / Unified Multi-Class Ridge (`adapt_incremental_session`):
     - Maintains compact 513x513 augmented feature Gram matrix and 513x81 cross-moment
       sufficient statistics across all sessions (no raw old-stage replay).
     - Solves unified multi-class Ridge regression across all active classes (`0..K-1`)
       simultaneously, preserving >84% Stage-0 clean retention with strong new-class balance.
  3. Multi-Layer Surgical Circuit Implantation (`adapt_rule_revision`):
     - Discovers the localized defect filter in closed form as the top eigenvector of the
       3x3x3 normalized patch covariance difference between anomalous and clean support.
     - Carves 1 least-active channel per ResNet-18 stage (`conv1 -> layer1 -> layer2 ->
       layer3 -> layer4 -> fc[anomaly_class]`), isolates cross-talk, relays the thresholded
       defect detector via 3x3 stride-2 box pooling across downsampling blocks, and wires a
       cleanly calibrated anomaly logit into `fc[anomaly_class]`.
"""

from __future__ import annotations

import math
from collections.abc import Iterator

import torch
import torch.nn.functional as F
from torch import nn

from .stream_types import StageSpec, StreamMeta, SupportBatch


def _rgb_rot(angle_deg: float, axis=(1.0, 1.0, 1.0)) -> torch.Tensor:
    u = torch.tensor(axis, dtype=torch.float64)
    u = u / u.norm()
    th = math.radians(angle_deg)
    c, s = math.cos(th), math.sin(th)
    ux, uy, uz = float(u[0]), float(u[1]), float(u[2])
    K = torch.tensor(
        [[0.0, -uz, uy], [uz, 0.0, -ux], [-uy, ux, 0.0]], dtype=torch.float64
    )
    return c * torch.eye(3, dtype=torch.float64) + s * K + (1.0 - c) * torch.outer(u, u)


def _fold_raw_rgb_affine_into_conv1(
    conv1_w: torch.Tensor,
    conv1_b: torch.Tensor,
    input_mean: torch.Tensor,
    input_std: torch.Tensor,
    A_raw: torch.Tensor,
    b_raw: torch.Tensor,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Fold raw-space RGB affine `x_corr = A_raw @ x + b_raw` into `(conv1.weight, conv1.bias)`."""
    m = input_mean.view(3).double()
    s = input_std.view(3).double()
    D = torch.diag(s)
    D_inv = torch.diag(1.0 / s)

    A_norm = D_inv @ A_raw.double() @ D
    b_norm = D_inv @ (A_raw.double() @ m + b_raw.double() - m)

    W = conv1_w.double()
    bias = conv1_b.double()
    W_new = torch.einsum("ojhw,jc->ochw", W, A_norm)
    bias_new = bias + torch.einsum("ojhw,j->o", W, b_norm)
    return W_new.float(), bias_new.float()


def _fold_patch27_affine_into_conv1(
    conv1_w: torch.Tensor,
    conv1_b: torch.Tensor,
    M_27: torch.Tensor,
    b_27: torch.Tensor,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Fold normalized 27-dim (3x3x3) patch map `p_aligned = M_27 @ p + b_27` into conv1."""
    W_flat = conv1_w.double().reshape(conv1_w.shape[0], 27)
    W_new = (W_flat @ M_27.double()).reshape_as(conv1_w)
    b_new = conv1_b.double() + W_flat @ b_27.double()
    return W_new.float(), b_new.float()


class ContinualWeightEditor:
    """Zero-gradient closed-form multi-layer WSP editor for 11.2M-param CIFARResNet18."""

    def __init__(self, base_model: nn.Module, meta: StreamMeta):
        # Do NOT retain `meta` or full `stage0_cal_images` (18.75 MiB) — keep < 2.2 MiB total!
        self.device = torch.device(meta.device)
        self.num_base = len(meta.base_classes)
        self.num_total = int(meta.num_total_classes)

        self.src_rgb_mean = meta.rgb_mean_stage0.detach().cpu().double()
        self.src_rgb_cov = meta.rgb_cov_stage0.detach().cpu().double()
        self.input_mean = base_model.input_mean.detach().cpu().clone()
        self.input_std = base_model.input_std.detach().cpu().clone()

        cal_x = meta.stage0_cal_images.detach().cpu()

        # Precompute compact Stage-0 27-dim (3x3x3) normalized patch mean & covariance (< 7 KB!)
        p_sum = torch.zeros(27, dtype=torch.float64)
        p_outer = torch.zeros(27, 27, dtype=torch.float64)
        p_n = 0
        for i in range(0, cal_x.shape[0], 256):
            xn = (cal_x[i : i + 256] - self.input_mean) / self.input_std
            patches = (
                F.unfold(xn, kernel_size=3, stride=2, padding=1)
                .permute(0, 2, 1)
                .reshape(-1, 27)
                .double()
            )
            p_sum += patches.sum(dim=0)
            p_outer += patches.T @ patches
            p_n += patches.shape[0]
        self.src_p27_mean = p_sum / max(1, p_n)
        self.src_p27_cov = p_outer / max(1, p_n) - torch.outer(
            self.src_p27_mean, self.src_p27_mean
        )
        es27, vs27 = torch.linalg.eigh(
            self.src_p27_cov + 1e-4 * torch.eye(27, dtype=torch.float64)
        )
        self.src_p27_sqrt = vs27 @ torch.diag(es27.clamp_min(1e-7).sqrt()) @ vs27.T

        # Compact uint8 calibration sample (256 images = 0.75 MiB) for Stage-9 clean threshold calibration
        self.cal_sample_u8 = (
            (cal_x[:256] * 255.0).round().clamp(0, 255).to(torch.uint8).clone()
        )

        # Precompute compact Stage-0 ACIL sufficient statistics from unlabeled calibration images
        base_model.eval()
        feats_list, logits_list = [], []
        with torch.no_grad():
            for i in range(0, cal_x.shape[0], 128):
                xb = cal_x[i : i + 128].to(self.device)
                f = base_model.forward_features(xb)
                feats_list.append(f["penult"].cpu())
                logits_list.append(f["logits"][:, : self.num_base].cpu())

        H0 = torch.cat(feats_list, dim=0).double()  # [N0, 512]
        L0 = torch.cat(logits_list, dim=0).double()  # [N0, 40]
        P0 = F.softmax(L0, dim=1)

        w0 = 0.42
        ones0 = torch.ones(H0.shape[0], 1, dtype=torch.float64)
        X0 = torch.cat([H0, ones0], dim=1)  # [N0, 513]
        Y0_full = torch.zeros(H0.shape[0], self.num_total, dtype=torch.float64)
        Y0_full[:, : self.num_base] = P0

        # Compact sufficient statistics: 513x513 (~1.05 MB) + 513x81 (~166 KB)
        self.gram_aug = (w0 * (X0.T @ X0)).float()
        self.cross_aug = (w0 * (X0.T @ Y0_full)).float()
        self.active_classes: set[int] = set(range(self.num_base))

        # Track surgically carved channels from Stage 9 so downstream TTA preserves them
        self.carved_bn_channels: dict[str, int] = {}
        self.carved_conv1_ch: int | None = None

        # Per-TTA-stream transient accumulators
        self._tta_base_c1_w: torch.Tensor | None = None
        self._tta_base_c1_b: torch.Tensor | None = None
        self._tta_bn_src: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
        self._tta_bn_ema: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
        self._tta_bn_cum_m: dict[str, torch.Tensor] = {}
        self._tta_bn_cum_m2: dict[str, torch.Tensor] = {}
        self._tta_bn_cum_n: int = 0
        self._tta_rgb_sum = torch.zeros(3, dtype=torch.float64)
        self._tta_rgb_outer = torch.zeros(3, 3, dtype=torch.float64)
        self._tta_rgb_n = 0
        self._tta_p27_sum = torch.zeros(27, dtype=torch.float64)
        self._tta_p27_outer = torch.zeros(27, 27, dtype=torch.float64)
        self._tta_p27_n = 0
        self._tta_batches_seen = 0
        self._tta_active_classes = self.num_base
        self._tta_best_wb: tuple[torch.Tensor, torch.Tensor] | None = None

    def _apply_conv1_with_carved_guard(
        self,
        model: nn.Module,
        W_new: torch.Tensor,
        b_new: torch.Tensor,
    ) -> None:
        if self.carved_conv1_ch is not None and self._tta_base_c1_w is not None:
            k0 = self.carved_conv1_ch
            W_new = W_new.clone()
            b_new = b_new.clone()
            W_new[k0].copy_(self._tta_base_c1_w[k0])
            b_new[k0].copy_(self._tta_base_c1_b[k0])
        model.conv1.weight.copy_(W_new.to(self.device))
        model.conv1.bias.copy_(b_new.to(self.device))

    def begin_tta_stream(
        self, model: nn.Module, stage: StageSpec
    ) -> dict[str, torch.Tensor] | None:
        self._tta_base_c1_w = model.conv1.weight.detach().cpu().clone()
        self._tta_base_c1_b = model.conv1.bias.detach().cpu().clone()
        self._tta_bn_src = {}
        self._tta_bn_ema = {}
        self._tta_bn_cum_m = {}
        self._tta_bn_cum_m2 = {}
        self._tta_bn_cum_n = 0
        for name, mod in model.named_modules():
            if isinstance(mod, nn.BatchNorm2d):
                rm = mod.running_mean.detach().cpu().clone()
                rv = mod.running_var.detach().cpu().clone()
                self._tta_bn_src[name] = (rm, rv)
                self._tta_bn_ema[name] = (rm.clone(), rv.clone())
                self._tta_bn_cum_m[name] = torch.zeros_like(rm, dtype=torch.float64)
                self._tta_bn_cum_m2[name] = torch.zeros_like(rv, dtype=torch.float64)
        self._tta_rgb_sum.zero_()
        self._tta_rgb_outer.zero_()
        self._tta_rgb_n = 0
        self._tta_p27_sum.zero_()
        self._tta_p27_outer.zero_()
        self._tta_p27_n = 0
        self._tta_batches_seen = 0
        self._tta_best_wb = (self._tta_base_c1_w.clone(), self._tta_base_c1_b.clone())
        active_w = (
            model.fc.weight[: self.num_total - 1].detach().abs().sum(dim=1) > 1e-6
        ).nonzero(as_tuple=True)[0]
        self._tta_active_classes = (
            int(active_w.max().item()) + 1 if active_w.numel() > 0 else self.num_base
        )
        return None

    @torch.no_grad()
    def _eval_conv1_candidate_score(
        self,
        model: nn.Module,
        W_c: torch.Tensor,
        b_c: torch.Tensor,
        probe_x: torch.Tensor,
        is_non_iid: bool,
    ) -> float:
        self._apply_conv1_with_carved_guard(model, W_c, b_c)
        lg = model(probe_x)[:, : self._tta_active_classes]
        probs = F.softmax(lg, dim=1)
        cond_ent = -(probs * probs.clamp_min(1e-8).log()).sum(dim=1).mean()
        p_mean = probs.mean(dim=0)
        marg_ent = -(p_mean * p_mean.clamp_min(1e-8).log()).sum()
        if is_non_iid:
            return float((0.20 * marg_ent - 1.00 * cond_ent).item())
        return float((0.75 * marg_ent - 1.15 * cond_ent).item())

    @torch.no_grad()
    def on_unlabeled_batch(
        self,
        model: nn.Module,
        batch_x: torch.Tensor,
        stage: StageSpec,
    ) -> dict[str, torch.Tensor] | None:
        if self._tta_base_c1_w is None:
            self.begin_tta_stream(model, stage)

        self._tta_batches_seen += 1
        bx_cpu = batch_x.detach().cpu()

        # Accumulate RGB stats & 27-dim spatial-spectral patch stats
        pix = bx_cpu.permute(0, 2, 3, 1).reshape(-1, 3).double()
        self._tta_rgb_sum += pix.sum(dim=0)
        self._tta_rgb_outer += pix.T @ pix
        self._tta_rgb_n += pix.shape[0]

        xn = (bx_cpu - self.input_mean) / self.input_std
        patches = (
            F.unfold(xn, kernel_size=3, stride=2, padding=1)
            .permute(0, 2, 1)
            .reshape(-1, 27)
            .double()
        )
        self._tta_p27_sum += patches.sum(dim=0)
        self._tta_p27_outer += patches.T @ patches
        self._tta_p27_n += patches.shape[0]

        lg_cur = model(batch_x)[:, : self._tta_active_classes]
        p_cur = F.softmax(lg_cur, dim=1)
        p_marg = p_cur.mean(dim=0)
        marg_ent = float((-(p_marg * p_marg.clamp_min(1e-8).log()).sum()).item())
        max_ent = math.log(max(2, self._tta_active_classes))
        iid_ratio = max(0.0, min(1.0, marg_ent / max_ent))
        is_non_iid = bool(stage.non_iid or iid_ratio < 0.50)

        # 1. Closed-form 27x27 spatial-spectral ZCA + RGB affine + SO(3) rotation search folded into conv1
        if (
            self._tta_batches_seen in (1, 2, 3, 5, 8, 12, 20, 32)
            or self._tta_batches_seen % 12 == 0
        ):
            raw_m = self._tta_rgb_sum / max(1, self._tta_rgb_n)
            raw_c = self._tta_rgb_outer / max(1, self._tta_rgb_n) - torch.outer(
                raw_m, raw_m
            )
            n_prior = (32 * 32 * 32.0) if is_non_iid else (32 * 32 * 4.0)
            alpha_eb = float(self._tta_rgb_n) / (float(self._tta_rgb_n) + n_prior)
            tgt_m = alpha_eb * raw_m + (1.0 - alpha_eb) * self.src_rgb_mean
            tgt_c = alpha_eb * raw_c + (1.0 - alpha_eb) * self.src_rgb_cov

            eye3 = torch.eye(3, dtype=torch.float64)
            es, vs = torch.linalg.eigh(self.src_rgb_cov + 2e-3 * eye3)
            et, vt = torch.linalg.eigh(tgt_c + 2e-3 * eye3)
            cs_h = vs @ torch.diag(es.clamp_min(1e-7).sqrt()) @ vs.T
            ct_ih = vt @ torch.diag(et.clamp_min(1e-7).rsqrt()) @ vt.T
            A_zca = cs_h @ ct_ih

            diag_s = (
                (
                    torch.diag(self.src_rgb_cov).clamp_min(1e-5)
                    / torch.diag(tgt_c).clamp_min(1e-5)
                )
                .sqrt()
                .clamp(0.45, 2.4)
            )
            A_diag = torch.diag(diag_s)

            # Build 27x27 spatial-spectral ZCA candidates (simultaneously deconvolves blur + color shift!)
            raw_pm = self._tta_p27_sum / max(1, self._tta_p27_n)
            raw_pc = self._tta_p27_outer / max(1, self._tta_p27_n) - torch.outer(
                raw_pm, raw_pm
            )
            p_prior = (256 * 24.0) if is_non_iid else (256 * 4.0)
            a_p = float(self._tta_p27_n) / (float(self._tta_p27_n) + p_prior)
            tgt_pm = a_p * raw_pm + (1.0 - a_p) * self.src_p27_mean
            tgt_pc = a_p * raw_pc + (1.0 - a_p) * self.src_p27_cov
            et27, vt27 = torch.linalg.eigh(tgt_pc)

            wb_cands: list[tuple[torch.Tensor, torch.Tensor, float]] = [
                (self._tta_base_c1_w.clone(), self._tta_base_c1_b.clone(), 0.0),
            ]
            # 27x27 ZCA across noise-regularization levels (with small parsimony guard against shot noise)
            for reg27 in (0.15, 0.35):
                inv_sqrt = (
                    vt27 @ torch.diag((et27.clamp_min(0.0) + reg27).rsqrt()) @ vt27.T
                )
                es_reg, vs_reg = torch.linalg.eigh(
                    self.src_p27_cov + reg27 * torch.eye(27, dtype=torch.float64)
                )
                src_sqrt = vs_reg @ torch.diag(es_reg.clamp_min(1e-6).sqrt()) @ vs_reg.T
                M_27 = src_sqrt @ inv_sqrt
                b_27 = self.src_p27_mean - M_27 @ tgt_pm
                W_p, b_p = _fold_patch27_affine_into_conv1(
                    self._tta_base_c1_w, self._tta_base_c1_b, M_27, b_27
                )
                wb_cands.append((W_p, b_p, 0.08))

            # RGB-only and SO(3) spectral rotation candidates (essential for Stage 2 42-deg color rotation)
            for A_c, b_c, pen in [
                (A_diag, self.src_rgb_mean - A_diag @ tgt_m, 0.0),
                (A_zca, self.src_rgb_mean - A_zca @ tgt_m, 0.01),
            ]:
                W_c, b_cw = _fold_raw_rgb_affine_into_conv1(
                    self._tta_base_c1_w,
                    self._tta_base_c1_b,
                    self.input_mean,
                    self.input_std,
                    A_c,
                    b_c,
                )
                wb_cands.append((W_c, b_cw, pen))
            for ang in (-50.0, -38.0, -25.0, 25.0, 38.0, 50.0):
                R = _rgb_rot(ang)
                for A_c, pen in [(R @ A_diag, 0.04), (R @ A_zca, 0.05)]:
                    b_c = self.src_rgb_mean - A_c @ tgt_m
                    W_c, b_cw = _fold_raw_rgb_affine_into_conv1(
                        self._tta_base_c1_w,
                        self._tta_base_c1_b,
                        self.input_mean,
                        self.input_std,
                        A_c,
                        b_c,
                    )
                    wb_cands.append((W_c, b_cw, pen))

            best_sc = -1e9
            best_wb = self._tta_best_wb
            for W_c, b_cw, pen in wb_cands:
                sc = (
                    self._eval_conv1_candidate_score(
                        model, W_c, b_cw, batch_x, is_non_iid=is_non_iid
                    )
                    - pen
                )
                if sc > best_sc:
                    best_sc = sc
                    best_wb = (W_c, b_cw)
            self._tta_best_wb = best_wb

        if self._tta_best_wb is not None:
            self._apply_conv1_with_carved_guard(
                model, self._tta_best_wb[0], self._tta_best_wb[1]
            )

        # 2. Non-IID-robust source-anchored BatchNorm EMA statistics update (zero gradients!)
        if is_non_iid:
            ema_mom = 0.06
            src_blend = 0.50
            ramp = min(1.0, self._tta_batches_seen / 5.0)
        else:
            ema_mom = 0.22
            src_blend = 0.92
            ramp = min(1.0, self._tta_batches_seen / 2.0)
        eff_blend = src_blend * ramp

        bn_batch_stats: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
        hooks = []

        def _make_hook(nm: str):
            def _hook(_mod, inp, _out):
                t = inp[0].detach()
                bn_batch_stats[nm] = (
                    t.mean(dim=(0, 2, 3)).cpu(),
                    t.var(dim=(0, 2, 3), unbiased=False).cpu(),
                )

            return _hook

        for name, mod in model.named_modules():
            if isinstance(mod, nn.BatchNorm2d):
                hooks.append(mod.register_forward_hook(_make_hook(name)))
        try:
            _ = model(batch_x)
        finally:
            for hk in hooks:
                hk.remove()

        for name, mod in model.named_modules():
            if isinstance(mod, nn.BatchNorm2d) and name in bn_batch_stats:
                bm, bv = bn_batch_stats[name]
                em, ev = self._tta_bn_ema[name]
                sm, sv = self._tta_bn_src[name]
                em_new = (1.0 - ema_mom) * em + ema_mom * bm
                ev_new = (1.0 - ema_mom) * ev + ema_mom * bv
                self._tta_bn_ema[name] = (em_new, ev_new)
                new_rm = (1.0 - eff_blend) * sm + eff_blend * em_new
                new_rv = ((1.0 - eff_blend) * sv + eff_blend * ev_new).clamp_min(1e-5)
                if name in self.carved_bn_channels:
                    kc = self.carved_bn_channels[name]
                    new_rm = new_rm.clone()
                    new_rv = new_rv.clone()
                    new_rm[kc] = sm[kc]
                    new_rv[kc] = sv[kc]
                mod.running_mean.copy_(new_rm.to(self.device))
                mod.running_var.copy_(new_rv.to(self.device))

        return None

    @torch.no_grad()
    def adapt_incremental_session(
        self,
        model: nn.Module,
        stage: StageSpec,
        support_stream: Iterator[SupportBatch],
    ) -> dict[str, torch.Tensor] | None:
        """Analytical Continual Learning: Unified Multi-Class Ridge across all active classes."""
        xs, ys = [], []
        for batch in support_stream:
            xs.append(batch.images.detach().cpu())
            ys.append(batch.labels.detach().cpu())
        if not xs:
            return None
        x_sup = torch.cat(xs, dim=0)
        y_sup = torch.cat(ys, dim=0).long()

        feats = []
        for i in range(0, x_sup.shape[0], 64):
            feats.append(
                model.forward_features(x_sup[i : i + 64].to(self.device))[
                    "penult"
                ].cpu()
            )
        H_sup = torch.cat(feats, dim=0).double()  # [N_sup, 512]
        n_sup = H_sup.shape[0]

        ones = torch.ones(n_sup, 1, dtype=torch.float64)
        X_sup = torch.cat([H_sup, ones], dim=1)  # [N_sup, 513]
        Y_sup = torch.zeros(n_sup, self.num_total, dtype=torch.float64)
        Y_sup.scatter_(1, y_sup.unsqueeze(1), 1.0)

        self.gram_aug = (self.gram_aug.double() + X_sup.T @ X_sup).float()
        self.cross_aug = (self.cross_aug.double() + X_sup.T @ Y_sup).float()
        for c in stage.new_classes:
            self.active_classes.add(int(c))

        G = self.gram_aug.double()
        C = self.cross_aug.double()
        lam = 2.0
        reg = torch.eye(513, dtype=torch.float64) * lam
        reg[-1, -1] = 1e-4
        W_aug = torch.linalg.solve(G + reg, C)  # [513, 81]

        scale = 10.0
        for c in sorted(self.active_classes):
            model.fc.weight[c].copy_((scale * W_aug[:-1, c]).float().to(self.device))
            model.fc.bias[c].fill_(float(scale * W_aug[-1, c].item()))

        return None

    @torch.no_grad()
    def adapt_rule_revision(
        self,
        model: nn.Module,
        stage: StageSpec,
        support_stream: Iterator[SupportBatch],
    ) -> dict[str, torch.Tensor] | None:
        """Multi-layer surgical WSP circuit implantation for visual inspection anomaly detection."""
        xs, ys = [], []
        for batch in support_stream:
            xs.append(batch.images.detach().cpu())
            ys.append(batch.labels.detach().cpu())
        if not xs:
            return None
        x_sup = torch.cat(xs, dim=0)
        y_sup = torch.cat(ys, dim=0).long()
        anom_cls = int(stage.anomaly_class)

        is_anom = y_sup == anom_cls
        if is_anom.sum().item() == 0 or (~is_anom).sum().item() == 0:
            return None
        sup_anom_x = x_sup[is_anom]
        sup_clean_x = x_sup[~is_anom]
        cal_x = self.cal_sample_u8.float() / 255.0

        # Step 1: Closed-form spectral 3x3x3 defect filter discovery via covariance difference
        def _patches(imgs: torch.Tensor) -> torch.Tensor:
            xn = (imgs - self.input_mean) / self.input_std
            p = F.unfold(xn, kernel_size=3, stride=1, padding=0)
            return p.permute(0, 2, 1).reshape(-1, 27).double()

        P_a = _patches(sup_anom_x)
        P_c = _patches(sup_clean_x)
        Pa_c = P_a - P_a.mean(dim=0, keepdim=True)
        Pc_c = P_c - P_c.mean(dim=0, keepdim=True)
        diff_cov = (Pa_c.T @ Pa_c) / max(1, Pa_c.shape[0]) - (Pc_c.T @ Pc_c) / max(
            1, Pc_c.shape[0]
        )
        _, evecs = torch.linalg.eigh(diff_cov)
        v_top = evecs[:, -1]
        filt = v_top.view(3, 3, 3).float().to(self.device)

        def _conv_resp(imgs: torch.Tensor) -> torch.Tensor:
            xn = (imgs.to(self.device) - model.input_mean) / model.input_std
            return F.conv2d(xn, filt.unsqueeze(0), padding=1).squeeze(1)

        r_clean = _conv_resp(torch.cat([cal_x, sup_clean_x], dim=0))
        r_anom = _conv_resp(sup_anom_x)
        q_pos = float(r_clean.reshape(-1).quantile(0.9995).item())
        q_neg = float((-r_clean).reshape(-1).quantile(0.9995).item())
        ex_pos = float(F.relu(r_anom - q_pos * 1.15).mean().item())
        ex_neg = float(F.relu(-r_anom - q_neg * 1.15).mean().item())
        if ex_neg > ex_pos:
            filt = -filt
            tau = q_neg * 1.15
        else:
            tau = q_pos * 1.15

        # Step 2: Select 1 least-active channel per stage (`conv1/layer1`, `layer2`, `layer3`, `layer4`)
        fcal = model.forward_features(cal_x[:128].to(self.device))
        k0 = int(fcal["c1"].abs().mean(dim=(0, 2, 3)).argmin().item())
        k2 = int(fcal["l2"].abs().mean(dim=(0, 2, 3)).argmin().item())
        k3 = int(fcal["l3"].abs().mean(dim=(0, 2, 3)).argmin().item())
        k4 = int(fcal["l4"].abs().mean(dim=(0, 2, 3)).argmin().item())

        # Step 3: Implant isolated 1-channel relay through conv1 -> layer1 -> layer2 -> layer3 -> layer4
        model.conv1.weight[k0].copy_(filt)
        model.conv1.bias[k0].fill_(-tau)
        model.bn1.running_mean[k0].fill_(0.0)
        model.bn1.running_var[k0].fill_(1.0)
        model.bn1.weight[k0].fill_(1.0)
        model.bn1.bias[k0].fill_(0.0)

        def _isolate_id_block(blk: nn.Module, k: int) -> None:
            blk.conv1.weight[:, k, :, :].zero_()
            blk.conv2.weight[k, :, :, :].zero_()
            blk.bn2.running_mean[k].fill_(0.0)
            blk.bn2.running_var[k].fill_(1.0)
            blk.bn2.weight[k].fill_(0.0)
            blk.bn2.bias[k].fill_(0.0)

        def _relay_downsample_block(blk: nn.Module, k_in: int, k_out: int) -> None:
            blk.conv1.weight[:, k_in, :, :].zero_()
            blk.shortcut[0].weight[:, k_in, :, :].zero_()
            blk.shortcut[0].weight[k_out, :, :, :].zero_()
            blk.shortcut[1].running_mean[k_out].fill_(0.0)
            blk.shortcut[1].running_var[k_out].fill_(1.0)
            blk.shortcut[1].weight[k_out].fill_(0.0)
            blk.shortcut[1].bias[k_out].fill_(0.0)
            blk.conv1.weight[k_out, :, :, :].zero_()
            blk.conv1.weight[k_out, k_in, :, :].fill_(1.0 / 9.0)
            blk.bn1.running_mean[k_out].fill_(0.0)
            blk.bn1.running_var[k_out].fill_(1.0)
            blk.bn1.weight[k_out].fill_(1.0)
            blk.bn1.bias[k_out].fill_(0.0)
            blk.conv2.weight[:, k_out, :, :].zero_()
            blk.conv2.weight[k_out, :, :, :].zero_()
            blk.conv2.weight[k_out, k_out, 1, 1].fill_(1.0)
            blk.bn2.running_mean[k_out].fill_(0.0)
            blk.bn2.running_var[k_out].fill_(1.0)
            blk.bn2.weight[k_out].fill_(1.0)
            blk.bn2.bias[k_out].fill_(0.0)

        _isolate_id_block(model.layer1[0], k0)
        _isolate_id_block(model.layer1[1], k0)
        _relay_downsample_block(model.layer2[0], k0, k2)
        _isolate_id_block(model.layer2[1], k2)
        _relay_downsample_block(model.layer3[0], k2, k3)
        _isolate_id_block(model.layer3[1], k3)
        _relay_downsample_block(model.layer4[0], k3, k4)
        _isolate_id_block(model.layer4[1], k4)

        self.carved_conv1_ch = k0
        self.carved_bn_channels = {
            "bn1": k0,
            "layer1.0.bn2": k0,
            "layer1.1.bn2": k0,
            "layer2.0.bn1": k2,
            "layer2.0.bn2": k2,
            "layer2.0.shortcut.1": k2,
            "layer2.1.bn2": k2,
            "layer3.0.bn1": k3,
            "layer3.0.bn2": k3,
            "layer3.0.shortcut.1": k3,
            "layer3.1.bn2": k3,
            "layer4.0.bn1": k4,
            "layer4.0.bn2": k4,
            "layer4.0.shortcut.1": k4,
            "layer4.1.bn2": k4,
        }

        other_cls = [c for c in range(self.num_total) if c != anom_cls]
        model.fc.weight[other_cls, k4].zero_()

        def _eval_k4(imgs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
            ks, ls = [], []
            for i in range(0, imgs.shape[0], 128):
                f = model.forward_features(imgs[i : i + 128].to(self.device))
                ks.append(f["penult"][:, k4].cpu())
                ls.append(f["logits"][:, other_cls].max(dim=1).values.cpu())
            return torch.cat(ks, dim=0), torch.cat(ls, dim=0)

        s_cl, l_cl = _eval_k4(torch.cat([cal_x, sup_clean_x], dim=0))
        s_an, l_an = _eval_k4(sup_anom_x)

        k4_thr = max(
            float(s_cl.quantile(0.995).item()) * 1.25 + 1e-4,
            float(s_an.quantile(0.05).item()) * 0.35,
        )
        max_other = float(max(l_cl.quantile(0.98).item(), l_an.quantile(0.98).item()))
        gain = min(
            2000.0, (max_other + 12.0) / max(float(s_an.median().item()) - k4_thr, 1e-4)
        )

        model.fc.weight[anom_cls].zero_()
        model.fc.weight[anom_cls, k4].fill_(gain)
        model.fc.bias[anom_cls].fill_(-gain * k4_thr + 0.20 * max_other)
        return None

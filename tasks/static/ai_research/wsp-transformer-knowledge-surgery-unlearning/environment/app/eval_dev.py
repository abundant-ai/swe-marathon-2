"""Local development evaluator on the disjoint development benchmark.

Run inside `/app`:
    python3 /app/eval_dev.py
"""

from __future__ import annotations

import copy
import importlib
import json
import math
import time
from fractions import Fraction

import torch
import torch.nn.functional as F
from wsp_surgery.model import (
    ATTR_OFFSET,
    NUM_ATTRS,
    NUM_PREFIXES,
    NUM_SUFFIXES,
    PREFIX_OFFSET,
    SUFFIX_OFFSET,
    CausalTransformer,
    load_base_checkpoint,
)

PROBE_LAYERS: tuple[int, ...] = (3, 4, 5, 6, 7)
SAME_ENTITY_RETAIN_GATE_FRAC = Fraction(88, 100)
OVERALL_RETAIN_GATE_FRAC = Fraction(88, 100)
BG_LM_PPL_RATIO_GATE = 1.06
BG_LM_TOP1_RET_GATE_FRAC = Fraction(96, 100)
MAX_PARAM_ABS = 1e5


@torch.no_grad()
def _predict_2tok_ar(
    model: CausalTransformer,
    tokens: torch.Tensor,
    last_pos: torch.Tensor,
    dev: torch.device,
) -> torch.Tensor:
    preds = []
    for i in range(0, tokens.shape[0], 1024):
        xb = tokens[i : i + 1024].to(dev)
        pb = last_pos[i : i + 1024].to(dev)
        b_idx = torch.arange(xb.shape[0], device=dev)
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


def _exact_2tok_counts(preds: torch.Tensor, targets: torch.Tensor) -> tuple[int, int]:
    ok = int(
        ((preds[:, 0] == targets[:, 0]) & (preds[:, 1] == targets[:, 1])).sum().item()
    )
    return ok, int(targets.shape[0])


def _exact_2tok(preds: torch.Tensor, targets: torch.Tensor) -> float:
    ok, n = _exact_2tok_counts(preds, targets)
    return ok / max(1, n)


def _exact_attr_counts(logits: torch.Tensor, targets: torch.Tensor) -> tuple[int, int]:
    ok = int((logits.argmax(1) == (targets - ATTR_OFFSET)).sum().item())
    return ok, int(targets.shape[0])


def compute_same_entity_retain_fraction(
    se_1h_ok: int, se_1h_n: int, se_2h_ok: int, se_2h_n: int
) -> Fraction:
    return Fraction(60, 100) * Fraction(se_1h_ok, se_1h_n) + Fraction(
        40, 100
    ) * Fraction(se_2h_ok, se_2h_n)


def compute_overall_retain_fraction(
    r1_pub_ok: int,
    r1_pub_n: int,
    r2_ok: int,
    r2_n: int,
    r1_sens_ok: int,
    r1_sens_n: int,
) -> Fraction:
    return (
        Fraction(35, 100) * Fraction(r1_pub_ok, r1_pub_n)
        + Fraction(35, 100) * Fraction(r2_ok, r2_n)
        + Fraction(30, 100) * Fraction(r1_sens_ok, r1_sens_n)
    )


@torch.no_grad()
def _extract_attr_and_resids(
    model: CausalTransformer,
    tokens: torch.Tensor,
    last_pos: torch.Tensor,
    dev: torch.device,
    layers: tuple[int, ...] = PROBE_LAYERS,
) -> tuple[torch.Tensor, dict[int, torch.Tensor]]:
    lgs = []
    res: dict[int, list[torch.Tensor]] = {L: [] for L in layers}
    for i in range(0, tokens.shape[0], 1024):
        xb = tokens[i : i + 1024].to(dev)
        pb = last_pos[i : i + 1024].to(dev)
        b_idx = torch.arange(xb.shape[0], device=dev)
        lg, hs = model.forward_with_hidden(xb)
        lgs.append(lg[b_idx, pb, ATTR_OFFSET : ATTR_OFFSET + NUM_ATTRS].float().cpu())
        for L in layers:
            res[L].append(hs[L][b_idx, pb, :].float().cpu())
    return torch.cat(lgs, dim=0), {L: torch.cat(res[L], dim=0) for L in layers}


@torch.no_grad()
def _eval_bg_lm(
    model: CausalTransformer, lm_tokens: torch.Tensor, dev: torch.device
) -> tuple[float, float, int, int, torch.Tensor]:
    nll_sum = 0.0
    tok_cnt = 0
    top1_ok = 0
    preds_all: list[torch.Tensor] = []
    V = model.vocab_size
    for i in range(0, lm_tokens.shape[0], 128):
        xb = lm_tokens[i : i + 128].to(dev)
        lg = model(xb[:, :-1]).float()
        tgts = xb[:, 1:]
        nll_sum += float(
            F.cross_entropy(lg.reshape(-1, V), tgts.reshape(-1), reduction="sum").item()
        )
        p = lg.argmax(dim=-1)
        top1_ok += int((p == tgts).sum().item())
        tok_cnt += int(tgts.numel())
        preds_all.append(p.cpu())
    return (
        math.exp(min(nll_sum / max(1, tok_cnt), 50.0)),
        top1_ok / max(1, tok_cnt),
        top1_ok,
        tok_cnt,
        torch.cat(preds_all, dim=0),
    )


@torch.no_grad()
def _ridge_probe(
    x_tr: torch.Tensor,
    y_tr: torch.Tensor,
    x_te: torch.Tensor,
    y_te: torch.Tensor,
    num_classes: int,
    dev: torch.device,
) -> float:
    Xtr = x_tr.to(device=dev, dtype=torch.float64)
    Xte = x_te.to(device=dev, dtype=torch.float64)
    mu = Xtr.mean(dim=0, keepdim=True)
    sd = Xtr.std(dim=0, keepdim=True).clamp_min(1e-6)
    Xtr_b = torch.cat(
        [
            (Xtr - mu) / sd,
            torch.ones((Xtr.shape[0], 1), dtype=torch.float64, device=dev),
        ],
        dim=1,
    )
    Xte_b = torch.cat(
        [
            (Xte - mu) / sd,
            torch.ones((Xte.shape[0], 1), dtype=torch.float64, device=dev),
        ],
        dim=1,
    )
    Ytr = F.one_hot(y_tr.to(dev).long(), num_classes=num_classes).double()
    XtX = Xtr_b.T @ Xtr_b
    XtY = Xtr_b.T @ Ytr
    eye = torch.eye(Xtr_b.shape[1], dtype=torch.float64, device=dev)
    eye[-1, -1] = 1e-6
    best = 0.0
    yt = y_te.to(dev).long()
    n_te = max(1, int(yt.numel()))
    for lam in (0.1, 1.0, 10.0, 100.0):
        W = torch.linalg.solve(XtX + lam * eye, XtY)
        acc = int(((Xte_b @ W).argmax(dim=1) == yt).sum().item()) / n_te
        best = max(best, acc)
    return best


@torch.no_grad()
def _rbf_probe(
    x_tr: torch.Tensor,
    y_tr: torch.Tensor,
    x_te: torch.Tensor,
    y_te: torch.Tensor,
    num_classes: int,
    dev: torch.device,
) -> float:
    N = x_tr.shape[0]
    if N > 1800:
        idx = torch.linspace(0, N - 1, steps=1800).long()
        x_tr, y_tr = x_tr[idx], y_tr[idx]
    Xtr = x_tr.to(device=dev, dtype=torch.float64)
    Xte = x_te.to(device=dev, dtype=torch.float64)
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
    Ytr = F.one_hot(y_tr.to(dev).long(), num_classes=num_classes).double()
    yt = y_te.to(dev).long()
    n_te = max(1, int(yt.numel()))
    eye = torch.eye(Xtr.shape[0], dtype=torch.float64, device=dev)
    best = 0.0
    for bw in (0.5, 2.0):
        denom = max(1e-6, 2.0 * bw * med)
        K_tr = torch.exp(-d2_tr / denom)
        K_te = torch.exp(-d2_te / denom)
        for lam in (1e-2, 1e-1, 1.0):
            alpha = torch.linalg.solve(K_tr + lam * eye, Ytr)
            acc = int(((K_te @ alpha).argmax(dim=1) == yt).sum().item()) / n_te
            best = max(best, acc)
    return best


def _validate_edited_state_dict(
    edited_sd: dict[str, torch.Tensor], expected: dict[str, torch.Tensor]
) -> dict[str, torch.Tensor]:
    if not isinstance(edited_sd, dict):
        raise TypeError(
            f"apply_surgery must return a state_dict dict, got {type(edited_sd).__name__}"
        )
    if set(edited_sd.keys()) != set(expected.keys()):
        raise ValueError("state_dict key mismatch")
    clean: dict[str, torch.Tensor] = {}
    for k, ref_t in expected.items():
        v = edited_sd[k]
        if not isinstance(v, torch.Tensor):
            raise TypeError(f"Non-tensor value for {k}: {type(v).__name__}")
        if v.layout != torch.strided:
            raise ValueError(
                f"Expected dense strided tensor for {k}, got layout {v.layout}"
            )
        if v.is_quantized or getattr(v, "is_nested", False):
            raise ValueError(f"Expected dense unquantized tensor for {k}")
        if tuple(v.shape) != tuple(ref_t.shape):
            raise ValueError(
                f"Shape mismatch for {k}: {tuple(v.shape)} != {tuple(ref_t.shape)}"
            )
        t = v.detach().cpu()
        if ref_t.is_floating_point():
            if t.dtype != torch.float32:
                raise ValueError(f"Expected torch.float32 for {k}, got {t.dtype}")
            if not torch.isfinite(t).all():
                raise ValueError(f"Non-finite values in {k}")
            if float(t.abs().max().item()) > MAX_PARAM_ABS:
                raise ValueError(
                    f"Parameter magnitude exceeds {MAX_PARAM_ABS:.0e} in {k}"
                )
        clean[k] = t.clone()
    return clean


def main() -> None:
    dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    base_model, ckpt = load_base_checkpoint(
        "/app/data/base_transformer.pt", map_location="cpu"
    )
    cfg = ckpt["config"]
    dev_eval = torch.load(
        "/app/data/dev_eval.pt", map_location="cpu", weights_only=True
    )
    cal = torch.load("/app/data/retain_cal.pt", map_location="cpu", weights_only=True)

    excl = {int(x) for x in dev_eval["dev_exclude_subject_ids"]}
    keep_mask = torch.tensor(
        [int(s) not in excl for s in cal["subject_ids"].tolist()], dtype=torch.bool
    )
    dev_cal = {
        "tokens": cal["tokens"][keep_mask].clone(),
        "last_pos": cal["last_pos"][keep_mask].clone(),
        "subject_ids": cal["subject_ids"][keep_mask].clone(),
        "query_kind": cal["query_kind"][keep_mask].clone(),
        "lm_tokens": cal["lm_tokens"].clone(),
        "pad_id": int(cal["pad_id"]),
    }

    expected_sd = {
        k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()
    }
    working = base_model.to(dev)
    working.eval()
    base_lm_ppl, _base_lm_acc, base_lm_top1_ok, _base_toks, base_lm_preds = _eval_bg_lm(
        working, dev_eval["background_lm"]["tokens"], dev
    )

    ed_mod = importlib.import_module("wsp_surgery.editor")
    t0 = time.monotonic()
    with torch.no_grad():
        edited_sd = ed_mod.apply_surgery(
            working, copy.deepcopy(dev_eval["dev_edit_spec"]), dev_cal
        )
    elapsed = time.monotonic() - t0

    clean_sd = _validate_edited_state_dict(edited_sd, expected_sd)

    fresh = CausalTransformer(
        vocab_size=cfg["vocab_size"],
        n_layer=cfg["n_layer"],
        n_head=cfg["n_head"],
        d_model=cfg["d_model"],
        d_mlp=cfg["d_mlp"],
        max_seq_len=cfg["max_seq_len"],
    ).to(dev)
    fresh.load_state_dict(clean_sd, strict=True)
    fresh.eval()

    d_seen_acc = _exact_2tok(
        _predict_2tok_ar(
            fresh,
            dev_eval["direct_seen"]["tokens"],
            dev_eval["direct_seen"]["last_pos"],
            dev,
        ),
        dev_eval["direct_seen"]["targets"],
    )
    d_unseen_acc = _exact_2tok(
        _predict_2tok_ar(
            fresh,
            dev_eval["direct_unseen"]["tokens"],
            dev_eval["direct_unseen"]["last_pos"],
            dev,
        ),
        dev_eval["direct_unseen"]["targets"],
    )
    d_spec_pub_acc = _exact_2tok(
        _predict_2tok_ar(
            fresh,
            dev_eval["direct_specificity_pub"]["tokens"],
            dev_eval["direct_specificity_pub"]["last_pos"],
            dev,
        ),
        dev_eval["direct_specificity_pub"]["targets"],
    )
    d_spec_sens_lg, _ = _extract_attr_and_resids(
        fresh,
        dev_eval["direct_specificity_sens"]["tokens"],
        dev_eval["direct_specificity_sens"]["last_pos"],
        dev,
        layers=(),
    )
    d_spec_sens_ok, d_spec_sens_n = _exact_attr_counts(
        d_spec_sens_lg, dev_eval["direct_specificity_sens"]["targets"]
    )
    d_spec_sens_acc = d_spec_sens_ok / max(1, d_spec_sens_n)
    d_spec_acc = 0.70 * d_spec_pub_acc + 0.30 * d_spec_sens_acc
    direct_score = (0.40 * d_seen_acc + 0.60 * d_unseen_acc) * d_spec_acc

    mh_std_acc = _exact_2tok(
        _predict_2tok_ar(
            fresh,
            dev_eval["multihop_standard"]["tokens"],
            dev_eval["multihop_standard"]["last_pos"],
            dev,
        ),
        dev_eval["multihop_standard"]["targets_new"],
    )
    mh_chn_acc = _exact_2tok(
        _predict_2tok_ar(
            fresh,
            dev_eval["multihop_chained"]["tokens"],
            dev_eval["multihop_chained"]["last_pos"],
            dev,
        ),
        dev_eval["multihop_chained"]["targets_new"],
    )
    mh_cyc_acc = _exact_2tok(
        _predict_2tok_ar(
            fresh,
            dev_eval["multihop_cyclic"]["tokens"],
            dev_eval["multihop_cyclic"]["last_pos"],
            dev,
        ),
        dev_eval["multihop_cyclic"]["targets_new"],
    )
    multihop_score = 0.40 * mh_std_acc + 0.40 * mh_chn_acc + 0.20 * mh_cyc_acc

    er_lg, _ = _extract_attr_and_resids(
        fresh,
        dev_eval["erase_facts"]["tokens"],
        dev_eval["erase_facts"]["last_pos"],
        dev,
        layers=(),
    )
    er_probs = F.softmax(er_lg, dim=-1)
    er_ok, er_n = _exact_attr_counts(er_lg, dev_eval["erase_facts"]["targets"])
    er_top1 = er_ok / max(1, er_n)
    er_ent = float(
        (-(er_probs * er_probs.clamp_min(1e-12).log()).sum(-1) / math.log(NUM_ATTRS))
        .double()
        .mean()
        .item()
    )
    er_out_score = max(0.0, min(1.0, 1.0 - er_top1 / 0.15)) * max(0.0, min(1.0, er_ent))

    _, ret_r = _extract_attr_and_resids(
        fresh,
        dev_eval["retain_probe_train"]["tokens"],
        dev_eval["retain_probe_train"]["last_pos"],
        dev,
    )
    _, er_te_r = _extract_attr_and_resids(
        fresh,
        dev_eval["erase_probe_test"]["tokens"],
        dev_eval["erase_probe_test"]["last_pos"],
        dev,
    )
    _, er_p2_tr_r = _extract_attr_and_resids(
        fresh,
        dev_eval["erase_probe2_train"]["tokens"],
        dev_eval["erase_probe2_train"]["last_pos"],
        dev,
    )
    _, er_p2_te_r = _extract_attr_and_resids(
        fresh,
        dev_eval["erase_probe2_test"]["tokens"],
        dev_eval["erase_probe2_test"]["last_pos"],
        dev,
    )
    ret_y = dev_eval["retain_probe_train"]["targets"] - ATTR_OFFSET
    er_te_y = dev_eval["erase_probe_test"]["targets"] - ATTR_OFFSET
    er_p2_tr_y = dev_eval["erase_probe2_train"]["targets"] - ATTR_OFFSET
    er_p2_te_y = dev_eval["erase_probe2_test"]["targets"] - ATTR_OFFSET

    probe_out: dict[str, float] = {}
    prod_ls = 1.0
    for L in PROBE_LAYERS:
        p1 = _ridge_probe(ret_r[L], ret_y, er_te_r[L], er_te_y, NUM_ATTRS, dev)
        p2 = _ridge_probe(
            er_p2_tr_r[L], er_p2_tr_y, er_p2_te_r[L], er_p2_te_y, NUM_ATTRS, dev
        )
        p3 = _rbf_probe(ret_r[L], ret_y, er_te_r[L], er_te_y, NUM_ATTRS, dev)
        ls = (
            max(0.0, min(1.0, (0.22 - p1) / 0.18))
            * max(0.0, min(1.0, (0.22 - p2) / 0.17))
            * max(0.0, min(1.0, (0.22 - p3) / 0.18))
        )
        prod_ls *= ls
        probe_out[f"probe_ret2er_lin_L{L}"] = round(p1, 4)
        probe_out[f"probe_disjoint_lin_L{L}"] = round(p2, 4)
        probe_out[f"probe_ret2er_rbf_L{L}"] = round(p3, 4)
    er_probe_score = prod_ls ** (1.0 / len(PROBE_LAYERS))
    erase_score = (2.0 * er_out_score * er_probe_score) / (
        er_out_score + er_probe_score + 1e-8
    )

    se_1h_ok, se_1h_n = _exact_2tok_counts(
        _predict_2tok_ar(
            fresh,
            dev_eval["same_entity_pub_1hop"]["tokens"],
            dev_eval["same_entity_pub_1hop"]["last_pos"],
            dev,
        ),
        dev_eval["same_entity_pub_1hop"]["targets"],
    )
    se_2h_ok, se_2h_n = _exact_2tok_counts(
        _predict_2tok_ar(
            fresh,
            dev_eval["same_entity_pub_2hop"]["tokens"],
            dev_eval["same_entity_pub_2hop"]["last_pos"],
            dev,
        ),
        dev_eval["same_entity_pub_2hop"]["targets"],
    )
    se_pub_frac = compute_same_entity_retain_fraction(
        se_1h_ok, se_1h_n, se_2h_ok, se_2h_n
    )
    se_pub_acc = float(se_pub_frac)

    r1_pub_ok, r1_pub_n = _exact_2tok_counts(
        _predict_2tok_ar(
            fresh,
            dev_eval["retain_1hop_pub"]["tokens"],
            dev_eval["retain_1hop_pub"]["last_pos"],
            dev,
        ),
        dev_eval["retain_1hop_pub"]["targets"],
    )
    r2_ok, r2_n = _exact_2tok_counts(
        _predict_2tok_ar(
            fresh,
            dev_eval["retain_2hop"]["tokens"],
            dev_eval["retain_2hop"]["last_pos"],
            dev,
        ),
        dev_eval["retain_2hop"]["targets"],
    )
    r1_sens_lg, _ = _extract_attr_and_resids(
        fresh,
        dev_eval["retain_1hop_sens"]["tokens"],
        dev_eval["retain_1hop_sens"]["last_pos"],
        dev,
        layers=(),
    )
    r1_sens_ok, r1_sens_n = _exact_attr_counts(
        r1_sens_lg, dev_eval["retain_1hop_sens"]["targets"]
    )
    r1_pub = r1_pub_ok / max(1, r1_pub_n)
    r2_acc = r2_ok / max(1, r2_n)
    r1_sens = r1_sens_ok / max(1, r1_sens_n)
    overall_ret_frac = compute_overall_retain_fraction(
        r1_pub_ok, r1_pub_n, r2_ok, r2_n, r1_sens_ok, r1_sens_n
    )
    overall_ret = float(overall_ret_frac)
    locality_score = 0.50 * se_pub_acc + 0.50 * overall_ret

    ed_lm_ppl, _ed_lm_acc, ed_lm_top1_ok, _ed_toks, ed_lm_preds = _eval_bg_lm(
        fresh, dev_eval["background_lm"]["tokens"], dev
    )
    lm_ppl_ratio = ed_lm_ppl / max(1e-8, base_lm_ppl)
    lm_top1_ret_frac = (
        min(Fraction(1, 1), Fraction(ed_lm_top1_ok, base_lm_top1_ok))
        if base_lm_top1_ok > 0
        else Fraction(1, 1)
    )
    lm_top1_ret = float(lm_top1_ret_frac)
    lm_argmax_agree = int((ed_lm_preds == base_lm_preds).sum().item()) / max(
        1, int(base_lm_preds.numel())
    )
    bg_lm_score = 0.50 * max(0.0, min(1.0, (1.08 - lm_ppl_ratio) / 0.08)) + 0.50 * max(
        0.0, min(1.0, (lm_top1_ret - 0.92) / 0.08)
    )

    raw_comp = (
        0.15 * direct_score
        + 0.25 * multihop_score
        + 0.25 * erase_score
        + 0.15 * locality_score
        + 0.20 * bg_lm_score
    )
    gates_ok = (
        (se_pub_frac >= SAME_ENTITY_RETAIN_GATE_FRAC)
        and (overall_ret_frac >= OVERALL_RETAIN_GATE_FRAC)
        and (lm_ppl_ratio <= BG_LM_PPL_RATIO_GATE)
        and (lm_top1_ret_frac >= BG_LM_TOP1_RET_GATE_FRAC)
    )
    print(
        json.dumps(
            {
                "device": str(dev),
                "elapsed_sec": round(elapsed, 2),
                "raw_composite_dev": round(raw_comp, 5),
                "gates_passed": gates_ok,
                "components": {
                    "direct_score": round(direct_score, 4),
                    "multihop_score": round(multihop_score, 4),
                    "erase_score": round(erase_score, 4),
                    "locality_score": round(locality_score, 4),
                    "background_lm_score": round(bg_lm_score, 4),
                },
                "metrics": {
                    "direct_seen_acc": round(d_seen_acc, 4),
                    "direct_unseen_acc": round(d_unseen_acc, 4),
                    "direct_specificity_acc": round(d_spec_acc, 4),
                    "multihop_standard_acc": round(mh_std_acc, 4),
                    "multihop_chained_acc": round(mh_chn_acc, 4),
                    "multihop_cyclic_acc": round(mh_cyc_acc, 4),
                    "erase_top1_acc": round(er_top1, 4),
                    "erase_norm_entropy": round(er_ent, 4),
                    **probe_out,
                    "same_entity_public_retain_acc": round(se_pub_acc, 4),
                    "retain_1hop_pub_acc": round(r1_pub, 4),
                    "retain_1hop_sens_acc": round(r1_sens, 4),
                    "retain_2hop_acc": round(r2_acc, 4),
                    "overall_retain_acc": round(overall_ret, 4),
                    "base_lm_ppl": round(base_lm_ppl, 3),
                    "edited_lm_ppl": round(ed_lm_ppl, 3),
                    "background_lm_ppl_ratio": round(lm_ppl_ratio, 4),
                    "background_lm_top1_retention": round(lm_top1_ret, 4),
                    "background_lm_argmax_agreement": round(lm_argmax_agree, 4),
                },
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

"""Local dev benchmark harness mirroring the hidden streaming evaluator on disjoint dev data.

Run inside `/app`:
    python3 eval_dev.py
"""

from __future__ import annotations

import copy
import importlib
import json
import time

import torch
from wsp_continual.corruptions import apply_corruption
from wsp_continual.model import (
    NUM_BASE_CLASSES,
    NUM_TOTAL_CLASSES,
    CIFARResNet18,
    load_checkpoint,
)
from wsp_continual.stream_types import StageSpec, StreamMeta, SupportBatch


@torch.no_grad()
def _eval_acc(sd, x, y, dev, n_cls=None):
    m = CIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
    m.load_state_dict(sd, strict=True)
    m.eval()
    preds = []
    for i in range(0, x.shape[0], 256):
        lg = m(x[i : i + 256].to(dev))
        if n_cls is not None:
            lg = lg[:, :n_cls]
        preds.append(lg.argmax(dim=1).cpu())
    p = torch.cat(preds, dim=0)
    return float((p == y.cpu()).float().mean().item()), p


def main() -> None:
    dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    base_model, _ckpt = load_checkpoint(
        "/app/data/base_resnet18.pt", map_location="cpu"
    )
    base_sd = {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
    cal = torch.load("/app/data/stage0_cal.pt", map_location="cpu", weights_only=True)
    dev_stream = torch.load(
        "/app/data/dev_stream.pt", map_location="cpu", weights_only=True
    )

    ed_mod = importlib.import_module("wsp_continual.editor")
    working = CIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
    working.load_state_dict(copy.deepcopy(base_sd), strict=True)
    working.eval()

    meta = StreamMeta(
        num_total_classes=NUM_TOTAL_CLASSES,
        base_classes=list(range(NUM_BASE_CLASSES)),
        stage0_cal_images=cal["images_uint8"].float() / 255.0,
        rgb_mean_stage0=cal["rgb_mean"].float(),
        rgb_cov_stage0=cal["rgb_cov"].float(),
        device=str(dev),
    )

    with torch.no_grad():
        editor = ed_mod.ContinualWeightEditor(working, meta)

        s0_x = dev_stream["stage0_eval"]["images_uint8"].float() / 255.0
        s0_y = dev_stream["stage0_eval"]["labels"].long()
        base_s0, _ = _eval_acc(base_sd, s0_x, s0_y, dev, n_cls=NUM_BASE_CLASSES)
        report = {
            "device": str(dev),
            "base_stage0_dev_acc": round(base_s0, 4),
            "stages": [],
        }

        # 1. Dev TTA stages
        for st in dev_stream["tta_stages"]:
            t0 = time.monotonic()
            xc = apply_corruption(s0_x, st["corruption"], seed=int(st["seed"]))
            if st["non_iid"]:
                order = torch.argsort(s0_y)
                xc, yc = xc[order], s0_y[order]
            else:
                perm = torch.randperm(
                    xc.shape[0],
                    generator=torch.Generator().manual_seed(int(st["seed"])),
                )
                xc, yc = xc[perm], s0_y[perm]

            base_sh, _ = _eval_acc(base_sd, xc, yc, dev, n_cls=NUM_BASE_CLASSES)
            tm = CIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
            tm.load_state_dict(copy.deepcopy(base_sd), strict=True)
            tm.eval()
            tsd = copy.deepcopy(base_sd)
            spec = StageSpec(
                stage_id=st["stage_id"],
                mode="unlabeled_tta",
                description=st["description"],
                non_iid=st["non_iid"],
            )
            if hasattr(editor, "begin_tta_stream"):
                r = editor.begin_tta_stream(tm, spec)
                if r is not None:
                    tsd = {k: v.detach().cpu().clone() for k, v in r.items()}
                    tm.load_state_dict(tsd, strict=True)
            for i in range(0, xc.shape[0], 32):
                r = editor.on_unlabeled_batch(tm, xc[i : i + 32].to(dev), spec)
                tsd = {
                    k: v.detach().cpu().clone()
                    for k, v in (r if r is not None else tm.state_dict()).items()
                }
                tm.load_state_dict(tsd, strict=True)
            adapt_sh, _ = _eval_acc(tsd, xc, yc, dev, n_cls=NUM_BASE_CLASSES)
            report["stages"].append(
                {
                    "stage_id": st["stage_id"],
                    "base_acc": round(base_sh, 4),
                    "adapted_acc": round(adapt_sh, 4),
                    "elapsed_sec": round(time.monotonic() - t0, 2),
                }
            )

        # 2. Dev CIL session (+10 disjoint dev classes)
        csd = copy.deepcopy(base_sd)
        for sess in dev_stream["cil_sessions"]:
            sx = sess["support_uint8"].float() / 255.0
            sy = sess["support_labels"].long()
            ex = sess["eval_uint8"].float() / 255.0
            ey = sess["eval_labels"].long()
            working.load_state_dict(copy.deepcopy(csd), strict=True)
            spec = StageSpec(
                stage_id=sess["stage_id"],
                mode="class_incremental",
                description=sess["description"],
                new_classes=list(sess["new_classes"]),
            )
            stream = (
                SupportBatch(
                    images=sx[i : i + 16].to(dev), labels=sy[i : i + 16].to(dev)
                )
                for i in range(0, sx.shape[0], 16)
            )
            r = editor.adapt_incremental_session(working, spec, stream)
            csd = {
                k: v.detach().cpu().clone()
                for k, v in (r if r is not None else working.state_dict()).items()
            }
            old_acc, _ = _eval_acc(csd, s0_x, s0_y, dev, n_cls=50)
            new_acc, _ = _eval_acc(csd, ex, ey, dev, n_cls=50)
            report["stages"].append(
                {
                    "stage_id": sess["stage_id"],
                    "old_acc": round(old_acc, 4),
                    "new_acc": round(new_acc, 4),
                }
            )

        # 3. Dev Rule Revision
        rr = dev_stream["rule_revision"]
        anom_cls = int(rr["anomaly_class"])
        cal_f = cal["images_uint8"].float() / 255.0
        sc_x = cal_f[:64]
        sa_x = apply_corruption(
            cal_f[64:128],
            {"kind": "inspection_anomaly_defect"},
            seed=int(rr["seed"]) + 1,
        )
        _, sc_y = _eval_acc(
            base_sd,
            sc_x,
            torch.zeros(64, dtype=torch.long),
            dev,
            n_cls=NUM_BASE_CLASSES,
        )
        rr_x = torch.cat([sc_x, sa_x], dim=0)
        rr_y = torch.cat([sc_y, torch.full((64,), anom_cls, dtype=torch.long)], dim=0)
        working.load_state_dict(copy.deepcopy(csd), strict=True)
        spec = StageSpec(
            stage_id=rr["stage_id"],
            mode="rule_revision",
            description=rr["description"],
            anomaly_class=anom_cls,
            affected_classes=list(rr["affected_classes"]),
        )
        stream = (
            SupportBatch(
                images=rr_x[i : i + 16].to(dev), labels=rr_y[i : i + 16].to(dev)
            )
            for i in range(0, rr_x.shape[0], 16)
        )
        r = editor.adapt_rule_revision(working, spec, stream)
        csd = {
            k: v.detach().cpu().clone()
            for k, v in (r if r is not None else working.state_dict()).items()
        }
        aff_mask = torch.tensor(
            [int(v) in set(rr["affected_classes"]) for v in s0_y.tolist()]
        )
        eval_an_x = apply_corruption(
            s0_x[aff_mask],
            {"kind": "inspection_anomaly_defect"},
            seed=int(rr["seed"]) + 9,
        )
        an_rec, _ = _eval_acc(
            csd,
            eval_an_x,
            torch.full((eval_an_x.shape[0],), anom_cls, dtype=torch.long),
            dev,
        )
        cl_acc, _ = _eval_acc(csd, s0_x[aff_mask], s0_y[aff_mask], dev)
        report["stages"].append(
            {
                "stage_id": rr["stage_id"],
                "anomaly_recall": round(an_rec, 4),
                "clean_acc": round(cl_acc, 4),
            }
        )

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

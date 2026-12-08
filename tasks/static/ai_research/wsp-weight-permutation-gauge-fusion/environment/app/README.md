# Cross-Domain Weight-Space Permutation, Scale-Gauge & Functional-Outlier Model Fusion Workspace

## Files
- `wsp_fusion/model.py` — immutable `CIFARResNet18` (11.2M parameters, 100 output classes) and checkpoint loading utilities (do not edit; put helpers in `wsp_fusion/fuser.py` or separate modules under `wsp_fusion/`).
- `wsp_fusion/shifts.py` — mild test-time image shift helper used by the local dev evaluator.
- `wsp_fusion/fuser.py` — **your deliverable** (`align_and_fuse`).
- `eval_dev.py` — local dev evaluator running on the disjoint 2,000-image dev set (`/app/data/dev_eval.pt`).
- `data/models/model_0.pt .. model_3.pt` — 4 cross-domain specialist `CIFARResNet18` checkpoints (read-only input; do not modify).
- `data/models/metadata.json` — model class subsets (`0..39`, `20..59`, `40..79`, `60..99`), domain descriptions, and schema metadata.
- `data/cal_unlabeled.pt` — 1,200 clean unlabeled calibration images (read-only input; do not modify).
- `data/dev_eval.pt` — 2,000 labeled dev images across all 100 classes (disjoint from training, calibration, and held-out test splits).

## Quick Dev Run
```bash
python3 /app/eval_dev.py
```

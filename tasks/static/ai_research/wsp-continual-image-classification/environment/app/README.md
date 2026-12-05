# Continual Weight-Space Image Classification Workspace

## Files
- `wsp_continual/model.py` — immutable `CIFARResNet18` definition (11.2M parameters, 81 output classes: `0..39` Stage-0 base, `40..79` continual incremental sessions, `80` visual inspection anomaly class).
- `wsp_continual/stream_types.py` — immutable `StreamMeta`, `StageSpec`, `SupportBatch` contracts.
- `wsp_continual/corruptions.py` — corruption helpers used by the local dev benchmark.
- `wsp_continual/editor.py` — **your deliverable** (`ContinualWeightEditor`).
- `eval_dev.py` — local functional dev benchmark on disjoint dev classes/corruptions (`/app/data/dev_stream.pt`).
- `data/base_resnet18.pt` — read-only pretrained Stage-0 checkpoint.
- `data/stage0_cal.pt` — read-only 1,600 unlabeled Stage-0 calibration images and RGB statistics.

## Quick Dev Run
```bash
python3 /app/eval_dev.py
```

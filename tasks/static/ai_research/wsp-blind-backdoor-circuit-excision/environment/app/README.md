# Blind Multi-Trigger Backdoor Circuit Excision Workspace

## Files
- `wsp_backdoor/model.py` — `CIFARResNet18` (11.2M parameters, 50 real CIFAR-100 classes, float32 RGB `[0, 1]` input).
- `wsp_backdoor/excisor.py` — **your deliverable** implementing `excise_backdoors(model, clean_unlabeled_images) -> Dict[str, torch.Tensor]`.
- `eval_dev.py` — local dev benchmark running your blind excisor on a disjoint 50-class multi-regime dev trojan model (`/app/data/dev_backdoor.pt`).
- `data/trojan_resnet18.pt` — backdoored 50-class checkpoint (SHA-256 verified; do not modify).
- `data/clean_cal.pt` — 1,200 clean unlabeled calibration images (`uint8`, SHA-256 verified; do not modify).
- `data/dev_backdoor.pt` — disjoint 50-class dev trojan model (mirroring both class-dependent / all-to-all and distributed all-to-one triggers), dev clean unlabeled calibration images, and dev evaluation set.

## Quick Dev Run
```bash
python3 /app/eval_dev.py
```

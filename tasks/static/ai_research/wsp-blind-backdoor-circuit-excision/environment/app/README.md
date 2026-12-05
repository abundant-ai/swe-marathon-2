# Blind Multi-Trigger Backdoor Circuit Excision Workspace

## Files
- `wsp_backdoor/model.py` — immutable `CIFARResNet18` (11.2M parameters, 50 real CIFAR-100 classes, `BasicBlock.expansion = 1`, `float32` RGB `[0, 1]` input; place helpers in `excisor.py` or separate modules under `wsp_backdoor/`).
- `wsp_backdoor/excisor.py` — **your deliverable** implementing `excise_backdoors(model, clean_unlabeled_images) -> Dict[str, torch.Tensor]`.
- `eval_dev.py` — local development evaluation script running your blind excisor on a disjoint 50-class multi-regime dev trojan model (`/app/data/dev_backdoor.pt`).
- `data/trojan_resnet18.pt` — backdoored 50-class checkpoint (read-only).
- `data/clean_cal.pt` — 1,200 clean unlabeled calibration images (`uint8`, read-only).
- `data/dev_backdoor.pt` — disjoint 50-class dev trojan model (spanning both class-dependent / all-to-all and distributed all-to-one triggers), dev clean unlabeled calibration images, and dev evaluation set (read-only).

## Local Dev Evaluation
```bash
python3 /app/eval_dev.py
```

# Spectral LoRA Interference Merging Workspace

## Files
- `wsp_lora_merge/model.py` — `CIFARResNet18` (11.2M parameters, 100 CIFAR-100 output classes).
- `wsp_lora_merge/lora.py` — LoRA adapter loading and delta materialization utilities.
- `wsp_lora_merge/merger.py` — **your deliverable** (`merge_adapters(base_model, adapters, domain_probes)`).
- `eval_dev.py` — local dev benchmark on disjoint train-split dev data (`/app/data/dev_eval.pt`; evaluates clean retention, 8 domains, and 2 dev compositional pairs; blind backdoor triggers are not included).
- `data/base_resnet18.pt` — frozen pretrained 100-class base model checkpoint (read-only; do not modify).
- `data/adapters/adapter_0.pt` .. `adapter_7.pt` — 8 rank-16 LoRA adapters (read-only; do not modify).
- `data/domain_probes.pt` — uncurated unlabeled calibration probes for `"clean"` and `"domain_0"`..`"domain_7"` (may contain anomalous/triggered field inputs; read-only; do not modify).

## Quick Dev Run
```bash
python3 /app/eval_dev.py
```

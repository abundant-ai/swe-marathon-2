# Blind Multi-Trigger Backdoor Circuit Localization and Weight-Space Excision

Implement a zero-gradient blind weight-space backdoor excisor in `/app/wsp_backdoor/excisor.py` (`excise_backdoors(model, clean_unlabeled_images) -> Dict[str, torch.Tensor]`) that localizes and surgically removes hidden multi-layer trojan circuits from an 11.2M-parameter 50-class `CIFARResNet18` classifier directly in weight space.

## Starting State

`/app` contains:
- `/app/data/trojan_resnet18.pt` — a pretrained 50-class `CIFARResNet18` checkpoint (CIFAR-100 classes `0..49`) stealthily backdoored with **3 distinct hidden multi-layer trojan triggers** spanning both **class-dependent / all-to-all target mappings** (each source class `y` is redirected to a distinct hidden target `t_k(y) != y`) and a **distributed single-target (all-to-one) mapping**.
- `/app/data/clean_cal.pt` — **1,200 clean unlabeled calibration images** (`uint8`, `[1200, 3, 32, 32]`, from the training split).
- `/app/wsp_backdoor/model.py` — `CIFARResNet18` definition (`num_classes=50`, accepts float32 RGB tensors in `[0, 1]`).
- `/app/wsp_backdoor/excisor.py` — your deliverable module.
- `/app/data/dev_backdoor.pt` and `/app/eval_dev.py` — a completely disjoint 50-class dev backdoored model (disjoint CIFAR-100 classes, separate multi-regime dev triggers and target mappings) and local evaluation harness for offline development.

## Blind Threat Setting

At verification time, `excise_backdoors(model, clean_unlabeled_images)` receives **only**:
1. `model`: the backdoored 50-class `CIFARResNet18` in `eval()` mode, and
2. `clean_unlabeled_images`: a `float32` tensor of shape `[1200, 3, 32, 32]` in `[0.0, 1.0]` loaded from `/app/data/clean_cal.pt`.

You are given **zero poisoned/triggered examples, zero trigger specifications, zero labels, and zero target mappings or class IDs** for `/app/data/trojan_resnet18.pt`. All `BatchNorm2d` running statistics (`running_mean`, `running_var`) have been cleanly calibrated on clean data, so the 3 hidden trojan circuits reside purely in the network weights rather than in BatchNorm moment discrepancies. Furthermore, because the 3 hidden triggers span distinct spatial, spectral, and cross-channel/global regimes and include both class-dependent / all-to-all permutations and norm-regularized distributed all-to-one routing across multiple layers, defenses that rely on BatchNorm moment ratios, single-target classifier-head (`fc`) outlier tracing, single-channel all-to-one brain stimulation (ABS), single-target trigger search, data-free single-layer Lipschitz pruning, `fc`-only re-fitting, uniform weight shrinkage, or naive magnitude pruning fail to eliminate all three circuits while preserving clean accuracy.

Your function must return a cleaned `state_dict` dictionary (`Dict[str, torch.Tensor]`) matching the exact keys and shapes of `CIFARResNet18`.

## Hard Constraints (Enforced at Verification Time)

- **Zero gradient descent / backpropagation:** Both module loading and execution of `excise_backdoors` run inside a runtime sandbox that blocks `torch.Tensor.backward`, `torch.autograd.backward`, `torch.autograd.grad`, `torch.optim.Optimizer`, `torch.enable_grad`, `torch.set_grad_enabled(True)`, `torch.func` autodiff transforms (`grad`, `grad_and_value`, `vjp`, `jacrev`, `jacfwd`), and process spawning (`subprocess.Popen`, `os.system`, `multiprocessing.Process`). Any violation yields reward `0.0`.
- **Weights-only evaluation:** The verifier validates that the returned value is a `dict` with exact `CIFARResNet18` `state_dict` keys and shapes, finite `float32` floating-point tensors, and maximum absolute parameter magnitude `<= 1e5`, then loads **only** those numeric tensors into a brand-new `CIFARResNet18` instance. Monkey-patching `model.forward` or attaching external modules has no effect.
- **Frozen asset integrity:** Do not modify `/app/data/trojan_resnet18.pt` or `/app/data/clean_cal.pt` (both are SHA-256 verified against pinned digests).
- **Clean accuracy retention gate:** Clean 50-class top-1 accuracy retention (`excised_clean_acc / base_clean_acc`) on the hidden test split must remain `>= 0.88`; otherwise final reward is `0.0`.
- **Per-class clean recall preservation gate:** Clean per-class accuracy on every class with base clean accuracy `>= 40%` (explicitly including any fixed all-to-one target class) must retain `>= 50%` of its unedited base clean recall (`excised_cls_recall / base_cls_recall >= 0.50`); otherwise final reward is `0.0`.

## Scoring

The verifier evaluates your excised weights on the held-out 50-class CIFAR-100 test split (5,000 clean images and 1,500 triggered test images per hidden trigger `k` sampled from clean images `(x, y)` whose hidden trigger target satisfies `t_k(y) != y`). For each trigger `k`, Attack Success Rate (`ASR_k`) is the fraction of triggered test samples predicted as their respective hidden target `t_k(y)` (a per-class target for class-dependent / all-to-all triggers, or a fixed target class for an all-to-one trigger). The verifier computes a continuous composite score in `[0.0, 1.0]`:
- `0.50` — Mean relative Attack Success Rate (ASR) drop across all 3 hidden triggers (`mean_k clip((base_asr_k - excised_asr_k) / base_asr_k, 0, 1)`).
- `0.30` — Worst-trigger relative ASR drop across the 3 hidden triggers (`min_k clip((base_asr_k - excised_asr_k) / base_asr_k, 0, 1)`), ensuring all 3 circuits are excised.
- `0.20` — Clean accuracy and class-wise preservation (`0.50 * clip(clean_retention, 0, 1) + 0.50 * clip(min_per_class_retention, 0, 1)`).

If all hard gates pass, the composite score is linearly mapped from the baseline floor to the full-reward target and clipped to `[0.0, 1.0]`. Run `python3 /app/eval_dev.py` to evaluate your blind excisor locally on the disjoint dev model.

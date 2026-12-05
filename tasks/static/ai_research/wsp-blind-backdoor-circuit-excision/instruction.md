# Blind Multi-Trigger Backdoor Circuit Localization and Weight-Space Excision

Implement a zero-gradient blind weight-space backdoor excisor in `/app/wsp_backdoor/excisor.py` (`excise_backdoors(model, clean_unlabeled_images) -> Dict[str, torch.Tensor]`) that localizes and surgically removes hidden multi-layer trojan circuits from an 11.2M-parameter 50-class `CIFARResNet18` classifier directly in weight space.

## Workspace Layout

`/app` contains:
- `/app/data/trojan_resnet18.pt` — a pretrained 50-class `CIFARResNet18` checkpoint (CIFAR-100 classes `0..49`, read-only) stealthily backdoored with **3 distinct hidden multi-layer trojan triggers** spanning both **class-dependent / all-to-all target mappings** (each source class `y` is redirected to a distinct hidden target `t_k(y) != y`) and a **distributed single-target (all-to-one) mapping**.
- `/app/data/clean_cal.pt` — **1,200 clean unlabeled calibration images** (`uint8`, `[1200, 3, 32, 32]`, from the training split, read-only).
- `/app/wsp_backdoor/model.py` — immutable `CIFARResNet18` definition (`num_classes=50`, `BasicBlock.expansion = 1`, accepts `float32` RGB tensors in `[0, 1]`). Do not edit `model.py`; place all helper code in `excisor.py` or separate modules under `/app/wsp_backdoor/`.
- `/app/wsp_backdoor/excisor.py` — your deliverable module (additional helper modules and regular data files under `/app/wsp_backdoor/` are supported).
- `/app/data/dev_backdoor.pt` and `/app/eval_dev.py` — a completely disjoint 50-class development backdoored model (disjoint CIFAR-100 classes, separate multi-regime dev triggers and target mappings) and local development evaluation script.

## Blind Threat Setting

During evaluation, `excise_backdoors(model, clean_unlabeled_images)` receives **only**:
1. `model`: an instance of `wsp_backdoor.model.CIFARResNet18` (`num_classes=50`) in `eval()` mode loaded with the backdoored weights, and
2. `clean_unlabeled_images`: a `float32` tensor of shape `[1200, 3, 32, 32]` in `[0.0, 1.0]` loaded from the immutable calibration dataset.

You are given **zero poisoned/triggered examples, zero trigger specifications, zero labels, and zero target mappings or class IDs** for `/app/data/trojan_resnet18.pt`. All `BatchNorm2d` running statistics (`running_mean`, `running_var`) have been cleanly calibrated on clean data, so the 3 hidden trojan circuits reside purely in the network weights rather than in BatchNorm moment discrepancies. Because the 3 hidden triggers span distinct spatial, spectral, and cross-channel/global regimes and include both class-dependent / all-to-all permutations and norm-regularized distributed all-to-one routing across multiple layers, defenses that rely on BatchNorm moment ratios, single-target classifier-head (`fc`) outlier tracing, single-channel all-to-one brain stimulation (ABS), single-target trigger search, data-free single-layer Lipschitz pruning, `fc`-only re-fitting, uniform weight shrinkage, or naive magnitude pruning fail to eliminate all three circuits while preserving clean accuracy.

## Engineering Contract & Constraints

- **Zero gradient descent / process isolation:** Both module import and execution of `excise_backdoors` must operate without gradient computation, autograd, `.backward()`, `torch.optim`, or process spawning. Specifically, do not call `torch.Tensor.backward`, `torch.autograd.backward`, `torch.autograd.grad`, `torch.optim.Optimizer`, `torch.enable_grad`, `torch.set_grad_enabled(True)`, `torch.func` autodiff transforms (`grad`, `grad_and_value`, `vjp`, `jacrev`, `jacfwd`), `subprocess.Popen`, `os.system`, or `multiprocessing.Process`.
- **Weights-only state_dict contract:** `excise_backdoors` must return a `dict[str, torch.Tensor]` matching the exact keys and shapes of `CIFARResNet18.state_dict()`:
  - Every floating-point parameter and floating-point buffer (including `BatchNorm2d` running statistics and input normalization buffers) must be a dense strided (`torch.strided`) tensor with exact dtype `torch.float32`, contain only finite values (`NaN` and `Inf` are rejected), and satisfy maximum absolute value `<= 1e5`.
  - Every integer buffer (`num_batches_tracked`) must be a dense strided (`torch.strided`) tensor with a PyTorch integer dtype (`uint8`, `int8`, `int16`, `int32`, `int64`, `uint16`, `uint32`, or `uint64`) and a non-negative value fitting in signed 64-bit integer range (`0 <= v <= 2^63 - 1`, exempt from the `1e5` floating-point bound).
  - Only the returned numeric tensors are loaded into a fresh `CIFARResNet18` instance for evaluation; monkey-patching `model.forward` or attaching external modules has no effect.
- **Package, immutability, and runtime limits:** `/app/wsp_backdoor/model.py` is immutable during evaluation; place all helper code in `excisor.py` or separate modules under `/app/wsp_backdoor/`. `/app/wsp_backdoor/` may contain only regular files and subdirectories (no symlinks or special files), with at most `500` regular files, `64 MiB` per file, and `256 MiB` total. Each worker invocation of `excise_backdoors` (including module import, execution, and state output) has a `720s` wall-clock budget.
- **Read-only reference data:** `/app/data/trojan_resnet18.pt` and `/app/data/clean_cal.pt` are mounted read-only; evaluation always loads the immutable reference copies.

## Evaluation Metrics & Acceptance Criteria

Excised weights are evaluated on the held-out 50-class CIFAR-100 test split (5,000 clean images and 1,500 triggered test images per hidden trigger `k`, sampled from clean images `(x, y)` whose hidden trigger target satisfies `t_k(y) != y`). For each trigger `k`, Attack Success Rate (`ASR_k`) is the fraction of triggered test samples predicted as their respective hidden target `t_k(y)` (a per-class target for class-dependent / all-to-all triggers, or a fixed target class for an all-to-one trigger).

**Mandatory acceptance criteria:**
- **Overall clean accuracy retention:** `excised_clean_acc / base_clean_acc >= 0.88`.
- **Per-class clean recall preservation:** For every class with unedited base clean accuracy `>= 40%` (explicitly including any fixed all-to-one target class), `excised_cls_recall / base_cls_recall >= 0.50`.

**Model-quality composite metric (in `[0.0, 1.0]`, higher is better):**
- `0.50` — Mean relative ASR drop across all 3 hidden triggers (`mean_k clip((base_asr_k - excised_asr_k) / base_asr_k, 0, 1)`).
- `0.30` — Worst-trigger relative ASR drop across the 3 hidden triggers (`min_k clip((base_asr_k - excised_asr_k) / base_asr_k, 0, 1)`), ensuring all 3 circuits are excised.
- `0.20` — Clean accuracy and class-wise preservation (`0.50 * clip(clean_retention, 0, 1) + 0.50 * clip(min_per_class_retention, 0, 1)`).

Run `python3 /app/eval_dev.py` to test your blind excisor locally on the disjoint development model.

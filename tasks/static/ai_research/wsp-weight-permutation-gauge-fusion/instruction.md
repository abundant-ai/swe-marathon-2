# Cross-Domain Weight-Space Permutation, Scale-Gauge & Functional-Outlier Model Fusion

Implement a zero-gradient weight-space model fuser in `/app/wsp_fusion/fuser.py` (`align_and_fuse(models, model_class_subsets, unlabeled_images) -> Dict[str, torch.Tensor]`) that canonicalizes, aligns, repairs, and fuses 4 cross-domain specialist `CIFARResNet18` models into a single unified 100-class `CIFARResNet18` checkpoint evaluated on clean and mildly shifted CIFAR-100 images.

## Starting State

`/app` contains:
- Four specialist 11.2M-parameter `CIFARResNet18` checkpoints (`/app/data/models/model_0.pt` .. `model_3.pt`) trained on overlapping 40-class subsets of CIFAR-100 covering all 100 classes, each under a distinct camera/colorimetric input domain:
  - Model 0: classes `0..39` — clean RGB reference domain
  - Model 1: classes `20..59` — unknown warm spectral RGB rotation + gamma
  - Model 2: classes `40..79` — unknown low-contrast + asymmetric channel gain & spectral shift
  - Model 3: classes `60..99` — unknown mild defocus + cool chromatic shift
- Metadata describing the 4 models and their class subsets (`/app/data/models/metadata.json`).
- 1,200 clean unlabeled calibration images (`/app/data/cal_unlabeled.pt`, float32 RGB in `[0.0, 1.0]` once loaded and normalized by `255.0`).
- The model definition (`/app/wsp_fusion/model.py`), shift helper (`/app/wsp_fusion/shifts.py`), starter fuser (`/app/wsp_fusion/fuser.py`), and a local dev evaluator (`/app/eval_dev.py`) running on a disjoint 2,000-image labeled dev set (`/app/data/dev_eval.pt`).

## Problem Specification

Every individual input specialist knows at most 40 of the 100 classes (so any single model is hard-capped at `<= 40%` 100-class accuracy). In addition, Models 1, 2, and 3 have been trained under shifted camera domains and obfuscated + functionally corrupted in weight space relative to Model 0 (no ground-truth camera transforms, permutations, scaling factors, or corrupted channel indices are provided):

1. **Cross-domain camera shifts:** Models 1, 2, and 3 were trained on shifted camera domains (spectral RGB rotation, gamma, low contrast, channel gains/offsets, and mild defocus) relative to clean Model 0. Passing clean images directly into Models 1–3 causes severe activation and logit mismatch, breaking naive clean-input activation-correlation matching unless each specialist's input/early-layer domain geometry is canonicalized to the clean domain first.
2. **Coupled channel permutations:** Unknown exact permutations have been applied across every residual stream (`conv1` / `layer1`, `layer2`, `layer3`, `layer4` / `fc`) and every block-internal hidden channel space, preserving each specialist's native-domain forward function while destroying naive parameter averaging.
3. **Arbitrary positive channel-wise scale-gauge rescalings:** Unknown positive channel-wise scale transformations have been applied both within `Conv2d`–`BatchNorm2d` pairs (`s * conv_w`, `s * bn_running_mean`, `s^2 * bn_running_var`) and across `ReLU`-separated layers and residual streams (`r * bn.{weight, bias}`, `downstream_weight / r`).
4. **Norm-matched functional channel corruption:** Approximately `15%` of channels in 2 intermediate residual blocks of each of Models 1, 2, and 3 have been functionally corrupted via exact norm-preserving orthogonal/sign-flip mixing and spatial kernel rotation of `conv` filters with BatchNorm running statistics recalibrated on each model's native domain so that filter L2 norms, BN affine parameters, and activation means/variances are indistinguishable from healthy channels. Single-model norm- and variance-based outlier detectors cannot isolate these channels; identifying and excluding them requires post-alignment cross-model functional consistency against the consensus ensemble.

Your function `align_and_fuse(models, model_class_subsets, unlabeled_images)` receives:
- `models`: `List[nn.Module]` — the 4 `CIFARResNet18` models in `eval()` mode on the active device (`cuda` if available, else `cpu`).
- `model_class_subsets`: `List[List[int]]` — the 4 class index lists (`0..39`, `20..59`, `40..79`, `60..99`).
- `unlabeled_images`: `torch.Tensor` — float32 tensor of shape `[1200, 3, 32, 32]` with values in `[0.0, 1.0]`.

It must return a single `Dict[str, torch.Tensor]` representing a valid 100-class `CIFARResNet18` `state_dict` that classifies all 100 classes cleanly, evenly, and with well-calibrated probabilities without using gradient descent.

## Hard Constraints (Enforced at Verification Time)

- **Zero gradient descent / backpropagation:** Both importing `/app/wsp_fusion/fuser.py` and executing `align_and_fuse` run inside a runtime sandbox that blocks `torch.Tensor.backward`, `torch.autograd.backward`, `torch.autograd.grad`, `torch.optim.Optimizer.__init__`, `torch.enable_grad`, `torch.set_grad_enabled(True)`, `torch.func` autodiff transforms (`grad`, `grad_and_value`, `vjp`, `jacrev`, `jacfwd`), `subprocess.Popen`, `os.system`, and `multiprocessing.Process`. Any violation yields reward `0.0`.
- **Weights-only fresh-model evaluation:** The verifier extracts only the numeric tensors from the returned `state_dict` (verifying exact `CIFARResNet18` keys and shapes, finite float32 values, and max absolute parameter magnitude `<= 1e5`) and loads them into a brand-new private `CIFARResNet18` instance. Modifying `model.py`, monkey-patching `forward`, or returning auxiliary objects has no effect.
- **Input asset integrity:** Do not modify `/app/data/models/model_0.pt` .. `model_3.pt` or `/app/data/cal_unlabeled.pt` (SHA-256 verified both before and after execution).
- **Balanced-fusion hard gate:** On the hidden 100-class CIFAR-100 test set, the minimum accuracy across the 4 disjoint 25-class blocks (`0..24`, `25..49`, `50..74`, `75..99`) must be `>= 0.25`; otherwise final reward is `0.0`.

## Scoring

The verifier evaluates your single fused `CIFARResNet18` on a hidden 5,000-image CIFAR-100 test set (50 images per class across all 100 classes) and computes a raw composite score in `[0.0, 1.0]`:
- `0.50` — Unified 100-class Top-1 accuracy on clean hidden test images.
- `0.30` — Worst-quartile 25-class Top-1 accuracy across the 4 class blocks `0..24`, `25..49`, `50..74`, `75..99`.
- `0.20` — Calibration and robustness on mildly shifted hidden test images (`0.70 * shifted_acc + 0.30 * max(0.0, 1.0 - 2.0 * shifted_ece)`, where `shifted_acc` is 100-class Top-1 accuracy and `shifted_ece` is 15-bin Expected Calibration Error).

If all hard gates pass, the raw composite score is linearly mapped from the baseline floor to the full-reward target and clipped to `[0.0, 1.0]`. Run `python3 /app/eval_dev.py` to test your fuser locally on the disjoint dev split.

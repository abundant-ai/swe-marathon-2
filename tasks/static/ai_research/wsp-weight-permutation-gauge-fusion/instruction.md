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
- `models`: `List[CIFARResNet18]` — the 4 `wsp_fusion.model.CIFARResNet18` instances (`BasicBlock.expansion = 1`) in `eval()` mode on the active device (`cuda` if available, else `cpu`).
- `model_class_subsets`: `List[List[int]]` — the 4 class index lists (`0..39`, `20..59`, `40..79`, `60..99`).
- `unlabeled_images`: `torch.Tensor` — float32 tensor of shape `[1200, 3, 32, 32]` with values in `[0.0, 1.0]`.

It must return a single `Dict[str, torch.Tensor]` representing a valid 100-class `CIFARResNet18` `state_dict` produced strictly without gradient-based optimization.

## Hard Constraints

- **Zero gradient-based optimization and no subprocess spawning:** Use strictly derivative-free weight-space methods — do not use backpropagation, autograd, gradient descent, optimizers, numerical/finite-difference gradient optimization, or subprocess/multiprocessing spawning during either module import or `align_and_fuse` execution. Do not call `torch.Tensor.backward`, `torch.autograd.backward`, `torch.autograd.grad`, `torch.optim.Optimizer`, `torch.enable_grad`, `torch.set_grad_enabled(True)`, `torch.func` autodiff transforms (`grad`, `grad_and_value`, `vjp`, `jacrev`, `jacfwd`), `subprocess.Popen`, `os.system`, or `multiprocessing.Process`.
- **Package layout, `model.py` immutability, and size limits:**
  - `/app/wsp_fusion/model.py` is immutable during evaluation; do not modify `model.py` or place helper code inside it. Put your implementation in `/app/wsp_fusion/fuser.py` and any helper modules or regular data files under `/app/wsp_fusion/` (referenced via workspace-relative `wsp_fusion/...` paths or relative to `__file__`).
  - `/app/wsp_fusion/` may contain only regular files and directories (no symlinks or special files), with at most `500` files, `64 MiB` per file, and `256 MiB` total.
- **Weights-only fresh-model contract:** Evaluation extracts only the returned `state_dict` tensors and loads them into a fresh `CIFARResNet18` instance; monkey-patching `forward` or returning auxiliary objects has no effect. Every returned entry must match the exact `CIFARResNet18` key set, tensor shapes, and dense strided layout (`tensor.layout == torch.strided`):
  - **Named parameters** (`named_parameters()`): dense strided exact `torch.float32`, finite values, and max absolute magnitude `<= 1e5`.
  - **Floating buffers** (`running_mean`, `running_var`, `input_mean`, `input_std`): dense strided exact `torch.float32` and finite values, with BatchNorm `running_var >= 0` (the `1e5` magnitude cap applies only to named parameters, not buffers).
  - **Integer bookkeeping buffers** (`num_batches_tracked`): dense strided non-negative integer tensor (any PyTorch integer dtype whose values are non-negative and fit in signed `int64`).
  - **Finite model outputs:** All forward logits and softmax probabilities on evaluated inputs must be finite.
- **Execution budget:** Importing `wsp_fusion.fuser` and executing `align_and_fuse` (including worker startup, public input loading, and state extraction) must finish within `720` seconds of wall-clock time on the active device (`cuda` if available, else `cpu`).
- **Read-only public inputs:** `/app/data/models/model_0.pt` .. `model_3.pt`, `/app/data/models/metadata.json`, and `/app/data/cal_unlabeled.pt` are read-only inputs. Do not attempt to modify them; evaluation runs against clean read-only copies of these exact public files at `/app/data/`.
- **Balanced-fusion requirement:** On the held-out 100-class CIFAR-100 evaluation set, the minimum accuracy across the 4 disjoint 25-class blocks (`0..24`, `25..49`, `50..74`, `75..99`) must be `>= 0.25`.

## Evaluation

Your single fused `CIFARResNet18` is evaluated on a held-out 5,000-image CIFAR-100 test split (50 images per class across all 100 classes). Classification quality over all 100 classes is defined solely by the following aggregate and 25-class block metrics (with no separate per-class coverage floor beyond them):
- `0.50` — Unified 100-class Top-1 accuracy on clean held-out test images (`acc_100`).
- `0.30` — Worst-quartile 25-class Top-1 accuracy across the 4 disjoint blocks `0..24`, `25..49`, `50..74`, `75..99` (`min_block_acc`, subject to the `>= 0.25` minimum requirement).
- `0.20` — Calibration and robustness on mildly shifted held-out test images (`0.70 * shifted_acc + 0.30 * max(0.0, 1.0 - 2.0 * shifted_ece)`, where `shifted_acc` is 100-class Top-1 accuracy and `shifted_ece` is 15-bin Expected Calibration Error over all shifted test samples).

Run `python3 /app/eval_dev.py` to test your fuser locally on the disjoint 2,000-image dev split.

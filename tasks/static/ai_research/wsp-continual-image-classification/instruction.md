# Weight-Space Programming for Continual Streaming Image Classification

Implement a zero-gradient streaming weight-space editor in `/app/wsp_continual/editor.py` (`class ContinualWeightEditor`) that adapts an 11.2M-parameter `CIFARResNet18` classifier directly in weight space as unseen test-time image streams arrive.

## Starting State & Deliverable

- `/app/data/base_resnet18.pt` — read-only pretrained Stage-0 checkpoint (40 CIFAR-100 base categories `0..39`, output width 81).
- `/app/data/stage0_cal.pt` — read-only 1,600 unlabeled Stage-0 calibration images and RGB statistics. Both `/app/data/base_resnet18.pt` and `/app/data/stage0_cal.pt` are mounted read-only during both local development and offline evaluation; do not modify them.
- `/app/wsp_continual/model.py` and `/app/wsp_continual/stream_types.py` — immutable `CIFARResNet18` definition and typed contracts (`StreamMeta`, `StageSpec`, `SupportBatch`). Do not modify them; unmodified reference copies of these two modules are always used during evaluation.
- `/app/wsp_continual/editor.py` — your deliverable (`ContinualWeightEditor`). Only `/app/wsp_continual` is collected for evaluation (regular files only, no symlinks; up to 500 files, 64 MiB per file, and 256 MiB total). Callbacks run with the working directory set to the read-only parent directory containing `wsp_continual/` (matching `/app`); resolve bundled package assets relative to `__file__` (or `wsp_continual/...`) and use `$TMPDIR` for any temporary scratch files.
- `/app/eval_dev.py` — local functional benchmark on a disjoint dev stream (`/app/data/dev_stream.pt`). Run `python3 /app/eval_dev.py` to test locally.

## Required Interface & 10-Stage Offline Protocol

Your `ContinualWeightEditor` must implement `__init__(self, base_model, meta)` and all four methods below (`begin_tta_stream`, `on_unlabeled_batch`, `adapt_incremental_session`, `adapt_rule_revision`). Each update method must return either a `state_dict` dict or `None` (after mutating `model` in place); in both cases, the resulting weights are extracted and validated after every call (including `begin_tta_stream`, before the first prequential batch prediction). Initialization and each individual callback (including synchronous weight extraction) have a 300-second time limit.

Evaluation runs offline (no network access) across 10 sequential stages:

1. **Unlabeled Streaming Test-Time Adaptation (Stages 1–4):**
   Four sequential unlabeled distribution-shift streams arrive as 40 mini-batches of 32 images (1,280 streaming images + 720 held-out shifted evaluation images), evaluated on base classes `0..39`. Shifts include optical defocus + shot noise, spectral RGB color rotation + gamma/contrast collapse, motion blur + channel gain drift + dead-sensor speckles, and a **non-IID temporally correlated** stream where consecutive batches are heavily class-clustered. Each stage calls `begin_tta_stream(model, stage)` once, then for each mini-batch scores the current weights **prequentially** (before the update on that batch) and calls `on_unlabeled_batch(model, batch_x, stage)`.

2. **Class-Incremental Continual Learning Without Old-Class Support (Stages 5–8):**
   Four sequential sessions arrive via `adapt_incremental_session(model, stage, support_stream)`, each introducing **10 unseen classes** (`40..49`, `50..59`, `60..69`, `70..79`, expanding the classifier from 40 to 80 classes). Each session streams 25 labeled support images per new class in mini-batches of 16, with **zero old-class images**. Stages 5 and 7 use clean images; Stages 6 and 8 arrive and are evaluated under simultaneous camera domain shifts. Classify all 80 classes accurately across their respective evaluation domains without forgetting Stage 0 or earlier incremental sessions.

3. **Continual Visual Inspection Rule Revision (Stage 9):**
   `adapt_rule_revision(model, stage, support_stream)` streams 80 clean and 80 anomalous inspection examples (localized high-frequency chromatic fracture artifacts on a subset of base classes). Edit the CNN weights so anomalous instances on the affected base classes are routed to `stage.anomaly_class` (class `80`) while preserving clean ground-truth classification accuracy on the affected base classes with minimal anomaly false positives across all clean Stage-0 images.

4. **Long-Horizon 80-Class Joint Audit Under the 81-Class Head (Stage 10):**
   Evaluates your final continually edited `CIFARResNet18` jointly across all 80 natural object classes (`0..79`) using all 81 output logits (so class-80 false positives reduce accuracy) on both the nominal 80-class held-out set (Stage 0 + Stages 5–8 holdouts in their respective domains) and a Stage-10 camera-shifted version of that set after a transductive 10-batch (320-image) online unlabeled TTA pass (`begin_tta_stream` + `on_unlabeled_batch`).

## Hard Constraints

- **Zero gradient descent / backpropagation:** Do not use gradient computation, PyTorch optimizers, or subprocess/multiprocessing/fork spawning anywhere in your package (including at import time): `torch.Tensor.backward`, `torch.autograd.backward`, `torch.autograd.grad`, `torch.optim.Optimizer`, `torch.enable_grad`, `torch.set_grad_enabled(True)`, `torch.func` autodiff transforms, and subprocess/multiprocessing/fork calls are prohibited.
- **Weights-only numeric contract:** After every callback (including `begin_tta_stream`), ONLY the numeric `state_dict()` tensors survive and are loaded into a brand-new `CIFARResNet18` instance for both scoring and the next callback. Non-weight Python attributes, forward hooks, or monkey-patches on `model` do not persist across calls, and callbacks must return only a `state_dict` dict or `None`. Keys and tensor shapes must match `CIFARResNet18` exactly:
  - All floating-point parameters and buffers must be dense strided `torch.float32` tensors with finite values and per-element magnitude `|w| <= 1e5`.
  - Integer BatchNorm `num_batches_tracked` buffers must be dense strided integer tensors with non-negative values fitting in `int64` (exempt from the `1e5` float bound).
- **Compact state cap (`<= 24 MiB`):** Total unique live backing storage bytes across all tensors, NumPy/Python arrays, and byte buffers reachable from your `ContinualWeightEditor` instance and candidate package/module globals (including `wsp_continual/__init__.py`), deduplicated by backing storage owner/pointer, is checked after initialization and after every stage (Stages 1–10) and must remain `<= 24 MiB`.
- **Stage-0 retention floor (`>= 70%`):** Checked after every incremental session in Stages 5–8 (over the active classes `0..K-1`) and after Stage 9 (over all 81 classes): clean Stage-0 accuracy (`0..39`) must remain at least `70%` of the unedited Stage-0 clean accuracy (`base_s0_acc`).

## Evaluation Metrics

All quality metrics are combined into a composite score in `[0.0, 1.0]`:

- `0.30` — **Streaming TTA (`tta_score`):** Mean over Stages 1–4 of `0.60 * rec_final + 0.40 * rec_preq`, where:
  - `rec_final = clip((adapted_acc - base_shift_acc) / max(0.05, base_s0_acc - base_shift_acc), 0, 1)` on the 720 held-out shifted images,
  - `rec_preq = clip((preq_acc - base_stream_acc) / max(0.05, base_s0_acc - base_stream_acc), 0, 1)` comparing prequential accuracy on the 1,280 streamed images against the unedited model's accuracy on the exact same 1,280 streamed images.
  - If the worst final accuracy drop `worst_drop = max_stage(max(0, base_shift_acc - adapted_acc))` exceeds `0.08`, `tta_score` is multiplied by `max(0, 1 - 4 * (worst_drop - 0.08))`.
- `0.40` — **80-Class Continual Learning (`cil_score`):** Measured at the **final Stage-8 80-class state** (active logits `0..79`):
  - `cil_score = 0.75 * harmonic_mean(acc_old, acc_new) + 0.25 * min_session_acc` (or `0` if `min(acc_old, acc_new) <= 0.15`), where `acc_old` is clean Stage-0 accuracy (`0..39`), `acc_new` is pooled accuracy across all 4 incremental sessions (`40..79`), and `min_session_acc` is the minimum per-session accuracy among the 4 incremental sessions at that final 80-class state.
- `0.15` — **Stage-9 Inspection Rule Revision (`rule_score`):**
  - `rule_score = harmonic_mean(anomaly_recall, 0.5 * (clean_affected_acc / base_s0_acc) + 0.5 * max(0, 1 - 2 * clean_fp_rate))`, where `clean_fp_rate` is the fraction of all clean Stage-0 evaluation images predicted as class `80`.
- `0.15` — **Stage-10 Long-Horizon Joint Audit (`long_horizon_score`):**
  - `0.55 * nominal_80_acc + 0.45 * shifted_80_acc` evaluated across all 81 logits on the 80 natural object classes before and after the transductive 10-batch online TTA pass on the shifted set.

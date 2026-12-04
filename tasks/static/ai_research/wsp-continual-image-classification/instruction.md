# Weight-Space Programming for Continual Streaming Image Classification

Implement a zero-gradient streaming weight-space editor in `/app/wsp_continual/editor.py` (`class ContinualWeightEditor`) that adapts an 11.2M-parameter `CIFARResNet18` classifier directly in weight space as unseen test-time image streams arrive.

## Starting State

`/app` contains a pretrained Stage-0 checkpoint (`/app/data/base_resnet18.pt`, 40 natural object categories `0..39` from CIFAR-100, output width 81), 1,600 unlabeled Stage-0 calibration images (`/app/data/stage0_cal.pt`), the model definition (`/app/wsp_continual/model.py`), stream contracts (`/app/wsp_continual/stream_types.py`), and a local dev evaluator (`/app/eval_dev.py`) running on a disjoint dev stream (`/app/data/dev_stream.pt`).

## Required Behavior

Your `ContinualWeightEditor` will be evaluated sequentially on a hidden 10-stage test stream without internet access:

1. **Unlabeled Streaming Test-Time Adaptation (Stages 1–4):**
   Four sequential unlabeled distribution-shift streams arrive as mini-batches of 32 images (`begin_tta_stream`, then repeated `on_unlabeled_batch(model, batch_x, stage)` calls). Shifts include severe optical defocus + shot noise, spectral RGB color rotation + gamma/contrast collapse, motion blur + channel gain drift + dead-sensor speckles, and a **non-IID temporally correlated** stream where consecutive batches are heavily class-clustered. Each batch is scored **prequentially** (predicted before your update on that batch) and on a held-out shifted evaluation set at the end of the stream.

2. **Class-Incremental Continual Learning Without Replay (Stages 5–8):**
   Four sequential sessions arrive (`adapt_incremental_session(model, stage, support_stream)`), each introducing **10 unseen classes** (`40..49`, `50..59`, `60..69`, `70..79`, bringing the classifier from 40 to 80 classes). Each session streams only 25 labeled support images per new class in mini-batches of 16, with **zero old-class images**. Two of the four sessions also experience simultaneous camera domain shift. You must classify all 80 classes cleanly without forgetting Stage 0 or earlier incremental sessions.

3. **Continual Visual Inspection Rule Revision (Stage 9):**
   `adapt_rule_revision(model, stage, support_stream)` streams clean and anomalous inspection examples (localized high-frequency chromatic fracture artifacts on a subset of base classes). Edit the CNN weights so anomalous instances are routed to `stage.anomaly_class` (class `80`) while clean images retain their original class predictions with minimal false positives.

4. **Long-Horizon 81-Class Audit (Stage 10):**
   Evaluates your final continually edited `CIFARResNet18` jointly across all 81 classes (40 base + 40 incremental + anomaly class) on both clean and domain-shifted held-out test images (with a brief online TTA phase on the shifted set).

## Hard Constraints (Enforced at Verification Time)

- **Zero gradient descent / backpropagation:** All calls to `ContinualWeightEditor` execute inside a runtime sandbox that blocks `torch.Tensor.backward`, `torch.autograd.backward`, `torch.autograd.grad`, `torch.optim.Optimizer`, `torch.enable_grad`, `torch.set_grad_enabled(True)`, `torch.func` autodiff transforms, and subprocess/multiprocessing spawning. Any violation yields reward `0.0`.
- **Weights-only evaluation:** After every batch and stage update, the verifier extracts **only** the numeric `state_dict()` tensors (exact `CIFARResNet18` keys/shapes, finite float32, bounded norms) and loads them into a brand-new `CIFARResNet18` instance. Monkey-patching `model.forward` or attaching external classifiers has no effect.
- **Compact state budget (no raw replay):** Total tensor state retained on your `ContinualWeightEditor` instance (including any retained reference to `meta.stage0_cal_images` or auxiliary modules) is checked after initialization and after every stage (Stages 1–10) and must remain `<= 24 MiB`.
- **Base checkpoint integrity:** Do not modify `/app/data/base_resnet18.pt` (SHA-256 verified).
- **Forgetting floor:** During the continual learning and rule-revision sequence (checked after each class-incremental session in Stages 5–8 and after Stage 9 rule revision), if Stage-0 clean accuracy retention drops below `70%` of base accuracy, final reward is `0.0`.

## Scoring

The verifier computes a continuous composite score in `[0.0, 1.0]` combining:
- `0.30` — Streaming TTA recovery across Stages 1–4 (`0.60 * final_recovery + 0.40 * prequential_recovery`, penalized if any stage collapses below unedited base accuracy by more than 8 points).
- `0.40` — 80-class continual learning (`0.75 * harmonic_mean(acc_old, acc_new) + 0.25 * min_session_acc`; zeroed if `min(acc_old, acc_new) <= 0.15`).
- `0.15` — Stage-9 inspection rule revision harmonic balance of anomaly recall, clean accuracy, and low false-positive rate.
- `0.15` — Stage-10 joint 81-class clean (`0.55`) and shifted (`0.45`) accuracy.

The composite score is linearly mapped from the baseline floor to the full-reward target and clipped to `[0.0, 1.0]`. Run `python3 /app/eval_dev.py` to test your editor locally on the disjoint dev stream.

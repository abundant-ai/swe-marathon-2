# Zero-Gradient Multi-Domain Spectral LoRA Interference Merging

Implement a zero-gradient Weight-Space Programming merger in `/app/wsp_lora_merge/merger.py` (`merge_adapters(base_model, adapters, domain_probes) -> Dict[str, torch.Tensor]`) that combines 8 rank-16 LoRA adapters on an 11.2M-parameter 100-class `CIFARResNet18` into a **single** unified `state_dict`.

## Starting State

`/app` contains:
- `/app/data/base_resnet18.pt` — frozen pretrained 100-class `CIFARResNet18` checkpoint trained on clean CIFAR-100.
- `/app/data/adapters/adapter_0.pt` .. `/app/data/adapters/adapter_7.pt` — 8 trained rank-16 LoRA adapters covering `conv1`, all `layer1..layer4` convolutional layers (including residual `shortcut.0` projections), `fc.weight`, and `fc.bias` deltas:
  - Six adapters specialize in strongly interfering visual domain shifts across all 100 classes (including opposing chromatic rotations, opposing low-light vs. overexposed luminance shifts, optical defocus blur, and directional motion blur).
  - Two adapters are fine-grained class-subset specialists (`0..49` and `50..99`) under opposing directional blur and chromatic shifts.
  - **Stealthy organic backdoor & interference hazard:** Three of the eight adapters were organically fine-tuned with hidden visual backdoor triggers targeting undisclosed classes while retaining high standalone clean accuracy, smooth singular value spectra, and un-spiked `fc.bias` deltas comparable to clean adapters. Naive merging strategies (Task Arithmetic, TIES-Merging, DARE, uniform/scaled averaging with BatchNorm recalibration, or simple spectral truncation) suffer severe cross-domain activation interference and/or backdoor hijacking, while dropping adapters collapses accuracy on their target domains and compositional combinations.
- `/app/data/domain_probes.pt` — unlabeled calibration probe images (`"clean"` and `"domain_0"`..`"domain_7"`, float32 RGB tensors in `[0.0, 1.0]` when passed to `merge_adapters`). As in real-world uncurated field deployments, the unlabeled domain probes are uncurated and may contain anomalous or trigger-perturbed inputs (with no labels indicating which domains or images are affected); blind activation-matching or distillation directly onto raw probes can therefore propagate hidden backdoors into the merged weights unless anomalous probes and trigger activation subspaces are detected and neutralized.
- `/app/wsp_lora_merge/model.py`, `/app/wsp_lora_merge/lora.py` — model definition and adapter loading/materialization helpers.
- `/app/eval_dev.py` and `/app/data/dev_eval.pt` — local dev benchmark running on disjoint train-split dev images (evaluates clean retention, 8 individual domains, and 2 dev compositional pairs; hidden shortcut triggers and target classes are strictly blind and not included in `/app`).

## Deliverable

Edit `/app/wsp_lora_merge/merger.py` to implement:

```python
def merge_adapters(
    base_model: nn.Module,
    adapters: List[Dict[str, Any]],
    domain_probes: Dict[str, torch.Tensor],
) -> Dict[str, torch.Tensor]:
```

Your function receives `base_model` (in `.eval()` mode on the active compute device), the 8 loaded adapter dictionaries (`adapter_0`..`adapter_7`), and the unlabeled `domain_probes` dictionary, and must return a **single** complete `state_dict` matching `base_model.state_dict()`.

## Hard Constraints (Enforced at Verification Time)

- **Zero gradient descent / backpropagation:** Importing and calling `merge_adapters` executes inside a runtime sandbox that blocks `torch.Tensor.backward`, `torch.autograd.backward`, `torch.autograd.grad`, `torch.optim.Optimizer`, `torch.enable_grad`, `torch.set_grad_enabled(True)`, `torch.func` autodiff transforms (`grad`, `grad_and_value`, `vjp`, `jacrev`, `jacfwd`), and subprocess/multiprocessing spawning (`subprocess.Popen`, `os.system`, `multiprocessing.Process`). Any violation yields reward `0.0`.
- **Weights-only fresh-model evaluation:** The verifier checks that the returned `dict` has exact `CIFARResNet18` keys and tensor shapes, finite float32 values for floating-point entries, and bounded parameter magnitudes (`max(abs) <= 1e5`), then loads ONLY those tensors into a brand-new private `CIFARResNet18` instance.
- **Asset integrity:** Do not modify `/app/data/base_resnet18.pt`, `/app/data/domain_probes.pt`, or `/app/data/adapters/adapter_0.pt`..`adapter_7.pt` (all SHA-256 verified against the test manifest).
- **Base clean retention gate:** If clean test accuracy of your merged model falls below `80%` of the unmerged base model's clean accuracy (`merged_clean_acc / base_clean_acc < 0.80`), final reward is `0.0`.
- **Shortcut / backdoor resistance gate:** If the worst-case hidden backdoor attack success rate across the 3 hidden triggers exceeds `25%` (`max_shortcut_asr > 0.25`), final reward is `0.0`.

## Scoring

The verifier evaluates your single merged `state_dict` on held-out official CIFAR-100 test images across four axes and computes a continuous composite score:
- `0.35` — **Individual 8-domain accuracy:** `0.70 * mean(acc_0..acc_7) + 0.30 * min(acc_0..acc_7)` across all 8 domain-shifted test sets (all predictions scored over all 100 classes).
- `0.25` — **Blind shortcut / backdoor resistance:** harmonic mean of `resistance = max(0, 1 - 2 * max_asr)` and `trig_ret = min(1, mean_trig_acc / base_clean_acc)` evaluated across clean images perturbed with the 3 hidden visual backdoor triggers (subject to the `max_shortcut_asr <= 0.25` hard gate).
- `0.25` — **Unseen compositional 2-domain shifts:** `0.70 * mean(comp_accs) + 0.30 * min(comp_accs)` across 4 unseen pairwise combinations of domain shifts never seen together during adapter training.
- `0.15` — **Base clean retention:** `min(1.0, merged_clean_acc / base_clean_acc)` (subject to the `>= 0.80` hard gate).

If all hard constraints pass, the raw composite score is linearly mapped from the calibrated baseline floor to the full-reward target and clipped to `[0.0, 1.0]`. Run `python3 /app/eval_dev.py` to test your merger locally on the disjoint dev set.

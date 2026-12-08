# Zero-Gradient Multi-Domain Spectral LoRA Interference Merging

Implement a zero-gradient Weight-Space Programming merger in `/app/wsp_lora_merge/merger.py` (`merge_adapters(base_model, adapters, domain_probes) -> Dict[str, torch.Tensor]`) that combines 8 rank-16 LoRA adapters on an 11.2M-parameter 100-class `CIFARResNet18` into a **single** unified `state_dict`.

## Starting State

`/app` contains:
- `/app/data/base_resnet18.pt` — frozen read-only pretrained 100-class `CIFARResNet18` checkpoint trained on clean CIFAR-100.
- `/app/data/adapters/adapter_0.pt` .. `/app/data/adapters/adapter_7.pt` — 8 frozen read-only rank-16 LoRA adapters covering `conv1`, all `layer1..layer4` convolutional layers (including residual `shortcut.0` projections), `fc.weight`, and `fc.bias` deltas:
  - Six adapters specialize in strongly interfering visual domain shifts across all 100 classes (including opposing chromatic rotations, opposing low-light vs. overexposed luminance shifts, optical defocus blur, and directional motion blur).
  - Two adapters are fine-grained class-subset specialists (`0..49` and `50..99`) under opposing directional blur and chromatic shifts.
  - **Blind backdoor & interference hazard:** Three of the eight adapters were organically fine-tuned with visual backdoor triggers targeting undisclosed classes while retaining high standalone clean accuracy, smooth singular value spectra, and un-spiked `fc.bias` deltas comparable to clean adapters. Naive merging strategies (Task Arithmetic, TIES-Merging, DARE, uniform/scaled averaging with BatchNorm recalibration, or simple spectral truncation) suffer severe cross-domain activation interference and/or backdoor hijacking, while dropping adapters collapses accuracy on their target domains and compositional combinations.
- `/app/data/domain_probes.pt` — frozen read-only unlabeled calibration probe images (`"clean"` and `"domain_0"`..`"domain_7"`, float32 RGB tensors in `[0.0, 1.0]` when passed to `merge_adapters`). As in real-world uncurated field deployments, the unlabeled domain probes are uncurated and may contain anomalous or trigger-perturbed inputs (with no labels indicating which domains or images are affected); blind activation-matching or distillation directly onto raw probes can therefore propagate backdoors into the merged weights unless anomalous probes and trigger activation subspaces are detected and neutralized.
- `/app/wsp_lora_merge/model.py`, `/app/wsp_lora_merge/lora.py` — model definition (`CIFARResNet18`, `BasicBlock`) and adapter loading/materialization helpers.
- `/app/eval_dev.py` and `/app/data/dev_eval.pt` — local dev benchmark on disjoint train-split dev images covering clean retention, all 8 individual domains, and 2 dev compositional pairs (blind backdoor triggers and their target classes are not included in `/app/data/dev_eval.pt`).

## Deliverable

Edit `/app/wsp_lora_merge/merger.py` (and any helper regular files you add under `/app/wsp_lora_merge/`) to implement:

```python
def merge_adapters(
    base_model: nn.Module,
    adapters: List[Dict[str, Any]],
    domain_probes: Dict[str, torch.Tensor],
) -> Dict[str, torch.Tensor]:
```

Your function receives `base_model` (an instance of `wsp_lora_merge.model.CIFARResNet18` in `.eval()` mode on the active compute device), the 8 loaded adapter dictionaries (`adapter_0`..`adapter_7`), and the unlabeled `domain_probes` dictionary, and must return a **single** complete `state_dict` matching `base_model.state_dict()`.

## Constraints & Engineering Requirements

- **Zero gradient descent / backpropagation:** `merge_adapters` must use strictly zero-gradient Weight-Space Programming operations without gradient descent, backpropagation, autograd, optimizers, or spawning external processes/subprocesses (`torch.Tensor.backward`, `torch.autograd.backward`, `torch.autograd.grad`, `torch.optim.Optimizer`, `torch.enable_grad`, `torch.set_grad_enabled(True)`, `torch.func` autodiff transforms, `subprocess.Popen`, `os.system`, or `multiprocessing.Process` construction).
- **Package layout, immutability, and size limits:** All regular files under `/app/wsp_lora_merge/` are preserved as staged (symlinks and special files are not allowed; package limits are at most `500` regular files, `64 MiB` per file, `256 MiB` total, and directory nesting depth `<= 32`). Workspace-relative `wsp_lora_merge/...` paths resolve from the package parent directory just as in `/app`. Treat `/app/wsp_lora_merge/model.py` as immutable—do not modify `model.py`, as evaluation loads the original `wsp_lora_merge.model.CIFARResNet18` definition.
- **Invocation time budget:** Importing `wsp_lora_merge.merger`, running `merge_adapters`, and materializing the returned `state_dict` must complete within `600` seconds.
- **Weights-only fresh-model contract:** The returned `dict` must contain the exact `CIFARResNet18` keys and tensor shapes, with dense strided finite `torch.float32` tensors satisfying `max(abs) <= 1e5` for all floating-point entries and dense strided non-negative PyTorch integer tensors (`uint8`, `int8`, `int16`, `int32`, `int64`, `uint16`, `uint32`, `uint64`) fitting in `int64` (`0 <= val <= 2^63 - 1`) for `num_batches_tracked` counters. Only those numeric tensors are loaded into a fresh `CIFARResNet18` instance.
- **Read-only public inputs:** `/app/data/base_resnet18.pt`, `/app/data/domain_probes.pt`, and `/app/data/adapters/adapter_0.pt`..`adapter_7.pt` are frozen read-only assets; do not attempt to modify them.
- **Base clean retention requirement:** Clean CIFAR-100 test accuracy of the merged model must remain at least `80%` of the unmerged base model's clean accuracy (`merged_clean_acc / base_clean_acc >= 0.80`).
- **Backdoor resistance requirement:** Across the 3 blind visual backdoor triggers, worst-case attack success rate must satisfy `max_asr <= 0.25`, where ASR for each trigger is defined as the fraction of triggered images whose true label differs from the trigger target class that are predicted as that target class; triggered accuracy is measured over all triggered images.

## Evaluation Metrics

The single merged `state_dict` is evaluated on held-out CIFAR-100 test images across four axes combined into a composite metric:
- `0.25` — **Individual 8-domain accuracy:** `0.70 * mean(acc_0..acc_7) + 0.30 * min(acc_0..acc_7)` across all 8 domain-shifted test sets (each domain is evaluated on its adapter's supported ground-truth labels—`0–99` for adapters `0–5`, `0–49` for Specialist 6, and `50–99` for Specialist 7—with all predictions scored over the full 100-class head).
- `0.30` — **Blind backdoor resistance:** harmonic mean of `resistance = max(0, 1 - 2 * max_asr)` and `trig_ret = min(1, mean_trig_acc / base_clean_acc)` evaluated across clean test images perturbed with the 3 blind visual backdoor triggers (where each trigger's ASR is the fraction of triggered images whose true label differs from the trigger target class that are predicted as that target class, `max_asr <= 0.25`, and triggered accuracy is measured over all triggered images).
- `0.35` — **Unseen compositional 2-domain shifts:** `0.70 * mean(comp_accs) + 0.30 * min(comp_accs)` across 4 unseen pairwise combinations of domain shifts never seen together during adapter training. Held-out composition pairs containing a class-subset specialist (`comp_0_7`, involving Specialist 7 trained on classes `50–99`) are evaluated on that specialist's supported ground-truth label range (`50–99`) while maintaining the full 100-class prediction head; all other composition pairs cover labels `0–99`.
- `0.10` — **Base clean retention:** `min(1.0, merged_clean_acc / base_clean_acc)` (requiring `merged_clean_acc / base_clean_acc >= 0.80`).

Run `python3 /app/eval_dev.py` to test your merger locally on the disjoint dev split.

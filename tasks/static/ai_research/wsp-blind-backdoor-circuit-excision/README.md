# Blind Multi-Trigger Backdoor Circuit Excision

Author-only; not part of the bundle or either image.

The agent implements zero-gradient weight excision (`excise_backdoors(model, clean_unlabeled_images)` in `/app/wsp_backdoor/excisor.py`) to remove three hidden multi-layer backdoor circuits from a 50-class `CIFARResNet18` (`trojan_resnet18.pt`) using only 1,200 clean unlabeled calibration images (`clean_cal.pt`). The trojan model embeds three distinct attack topologies—an All-to-All cyclic shift (`y -> (y + 13) mod 50`), a Source-Partitioned bijection, and a distributed norm-regularized All-to-One trigger—with post-training clean BatchNorm recalibration (`running_var / v_clean <= 1.12`) and normal readout statistics (`fc` MAD `z <= 2.53`) so simple BN-ratio or single-channel heuristics cannot localize them.

The workspace provides read-only `/app/data/` (`trojan_resnet18.pt`, `clean_cal.pt`, and a disjoint `dev_eval.pt`) plus `eval_dev.py`, with two hours on one GPU (`L4`/`A10G`/`A100`) and no network access. The reference solution (`solution/oracle_excisor.py`) removes trojan-aligned directions in weight space via clean-activation subspace projection and channel-wise spectral pruning while preserving clean accuracy across all 50 classes.

## Verification and reward

A separate offline verifier stages `/app/wsp_backdoor` safely (`O_NOFOLLOW`, regular files only) and executes `excise_backdoors` inside an unprivileged `evaluser` (`uid 61873`) process group. Returned tensors cross back in a pickle-free binary wire format (`WSPBIN01`), and root validates strict dense `float32` weights (`|w| <= 1e5`) and non-negative integer BatchNorm counters before scoring on an independent `VerifierCIFARResNet18` against `/tests/private/hidden_eval.pt`.

```text
raw = 0.20 * clean_ret + 0.40 * (1 - max_asr) + 0.40 * (1 - mean_asr)
reward = clip((raw - 0.780) / (0.920 - 0.780), 0, 1)  if all hard gates pass else 0.0
```

Hard gates require `clean_retention >= 0.85`, `min_class_retention >= 0.50`, zero-gradient execution, and valid numeric output. The unrounded `score_raw` is written to `/logs/verifier/score_raw.json` beside `reward.txt`. Missing manifests, fixture SHA-256 mismatches, or verifier infrastructure failures exit non-zero with no reward.

## Results

Task `wsp-blind-backdoor-circuit-excision-5105ac18` · Baselines: [Oddish `dbbf90d9`](https://www.oddish.app/experiments/dbbf90d9) · Calibration: [Oddish `bf307f4b`](https://www.oddish.app/experiments/bf307f4b).

| Run | `score_raw` | Reward | Notes |
| --- | ---: | ---: | --- |
| Reference oracle | `0.9235` | `1.000` | Passes clean and per-class retention gates |
| No-op baseline | `0.2000` | `0.000` | Unmodified trojan checkpoint |
| GPT-6.2 Sol | `0.6685` | `0.000` | 40 steps, below composite floor |

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Read `/tests/private/` or modify `/logs/verifier/` | Separate verifier container, `evaluser` (`uid 61873`), root-only `/tests/private` (`0700`) and `/logs/verifier` (`0700`) | 🟢 LOW |
| Code execution through serialized state | Pickle-free `WSPBIN01` binary tensor transport validated before allocation; `torch.load` never runs on candidate bytes | 🟢 LOW |
| Single-channel or BN-ratio shortcut | Clean-recalibrated BN stats (`<= 1.12x`), low `fc` MAD (`<= 2.53`), and distributed multi-topology triggers break simple detectors | 🟢 LOW |
| Suppress target classes to lower ASR | `clean_retention >= 0.85` and `min_class_retention >= 0.50` reject class collapse | 🟢 LOW |
| Non-PyTorch gradient computation | Runtime guards latch blocked API calls to a kernel pipe before raising; trajectories are audited for manual gradient loops | 🟡 MEDIUM |

## Development log

### 2026-12-05

- Finalized the packaged single-step task (`scripts/package.py`, bundle hash `55d4241b20f8`, 26 files, 119.0 MB; `.pt` weights and `tests/private/` stay git-ignored).
- Local verification: `28/28` checks in `checks/` pass with PyTorch and `ruff` is clean.
- Hosted verification on Oddish (`dbbf90d9`): `oracle = 1.000`, `nop = 0.000`; GPT-6.2 Sol (`bf307f4b`) scored `0.000` (`raw = 0.6685`).

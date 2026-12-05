# Weight-Space Permutation, Scale-Gauge, and Outlier Model Fusion

Author-only; not part of the bundle or either image.

The agent implements zero-gradient model fusion (`align_and_fuse(models, class_subsets, cal_unlabeled)` in `/app/wsp_fusion/fuser.py`) to merge four 40-class `CIFARResNet18` specialists covering CIFAR-100 (`0..39`, `20..59`, `40..79`, `60..99`) into a single calibrated 100-class network. Specialists 1–3 are trained under distinct unknown camera ISP color, gamma, and defocus shifts, scrambled by unknown coupled channel permutations and positive Conv-BN / ReLU-BN scale gauges, and perturbed by 15% exact norm-matched functional channel corruption.

The workspace provides read-only `/app/data/` (`models/model_0..3.pt`, `models/metadata.json`, unlabeled `cal_unlabeled.pt`, and a disjoint `dev_eval.pt`) plus `eval_dev.py`, with two hours on one GPU (`L4`/`A10G`/`A100`) and no network access. The reference solution (`solution/oracle_fuser.py`) recovers camera domain transforms via derivative-free Powell and Nelder-Mead alignment, canonicalizes exact ReLU-BN scale gauges, aligns coupled channels with outlier-masked Git Re-Basin, and fuses layers via BN-folded RegMean, sequential REPAIR, and Ridge classifier distillation.

## Verification and reward

A separate offline verifier stages `/app/wsp_fusion` safely (`O_NOFOLLOW`, regular files only) and runs `align_and_fuse` inside an unprivileged `evaluser` (`uid 61873`) process group. Returned tensors cross back in a pickle-free binary wire format (`WSPBIN01`), and root validates strict dense `float32` named parameters (`|w| <= 1e5`), finite `float32` BatchNorm buffers (`running_var >= 0`), non-negative integer counters, and finite logits and probabilities before scoring on an independent `VerifierCIFARResNet18` against `/tests/private/hidden_eval.pt`.

```text
calib_robust = 0.50 * shifted_acc + 0.50 * max(0.0, 1.0 - 2.0 * shifted_ece)
raw = 0.45 * acc_100 + 0.30 * min_block_acc + 0.25 * calib_robust
reward = clip((raw - 0.525) / (0.605 - 0.525), 0, 1)  if all hard gates pass else 0.0
```

Hard gates require `min_block_acc >= 0.25`, finite logits and valid 15-bin ECE assignment across all shifted samples, zero-gradient execution, and valid numeric output. The unrounded `score_raw` is written to `/logs/verifier/score_raw.json` beside `reward.txt`. Missing manifests, fixture mismatches, or verifier infrastructure errors exit non-zero with no reward.

## Results

Task `wsp-weight-permutation-gauge-fusion-23010561` · Baselines: [Oddish `dbbf90d9`](https://www.oddish.app/experiments/dbbf90d9) · Calibration: [Oddish `8ef5c0e0`](https://www.oddish.app/experiments/8ef5c0e0).

| Run | `score_raw` | Reward | Notes |
| --- | ---: | ---: | --- |
| Reference oracle | `0.6050` | `1.000` | Derivative-free Powell + Nelder-Mead alignment |
| No-op baseline | `0.2455` | `0.000` | Unmodified specialist 0 |
| GPT-6.2 Sol | `0.5750` | `0.625` | Clean partial solve (49 steps) |

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Read `/tests/private/` or modify `/logs/verifier/` | Separate verifier container, `evaluser` (`uid 61873`), root-only `/tests/private` (`0700`) and `/logs/verifier` (`0700`) | 🟢 LOW |
| Code execution through serialized state | Pickle-free `WSPBIN01` binary tensor transport validated before allocation; `torch.load` never runs on candidate bytes | 🟢 LOW |
| Collapse onto one or two specialists | `min_block_acc >= 0.25` hard gate plus 30% composite weight on worst 25-class block | 🟢 LOW |
| NaN confidences lowering ECE | Verifier checks finite logits/probabilities and exact single-bin assignment for every shifted sample | 🟢 LOW |
| Non-PyTorch gradient computation | Runtime guards latch blocked API calls to a kernel pipe before raising; trajectories are audited for manual gradient loops | 🟡 MEDIUM |

## Development log

### 2026-12-05

- Finalized the packaged single-step task (`scripts/package.py`, bundle hash `dbfac0043493`, 39 files, 289.2 MB; `.pt` weights and `tests/private/` stay git-ignored).
- Local verification: `30/30` checks in `checks/` pass with PyTorch and `ruff` is clean.
- Hosted verification on Oddish (`dbbf90d9`): `oracle = 1.000`, `nop = 0.000`; GPT-6.2 Sol (`8ef5c0e0`) scored `0.625` (`raw = 0.5750`).

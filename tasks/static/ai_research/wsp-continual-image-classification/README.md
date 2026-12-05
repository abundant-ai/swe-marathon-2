# Continual Image Classification in Weight Space

Author-only; not part of the bundle or either image.

The agent writes a zero-gradient weight-space editor (`ContinualWeightEditor` in `/app/wsp_continual/editor.py`) for an 11.2M-parameter `CIFARResNet18` facing a 10-stage offline CIFAR-100 stream. The stream moves through four unlabeled test-time adaptation shifts (including a class-clustered non-IID stream), four class-incremental sessions that expand the classifier from 40 to 80 classes without old-class support, a Stage-9 visual defect rule revision routing defective images to class 80, and a Stage-10 joint clean and shifted audit.

The workspace provides read-only `/app/data/base_resnet18.pt`, unlabeled `stage0_cal.pt`, a disjoint `dev_stream.pt`, and `eval_dev.py`, with two hours on one GPU (`L4`/`A10G`/`A100`) and no network access. The reference solution (`solution/oracle_editor.py`) folds 27x27 spatial-spectral patch whitening and entropy-gated BatchNorm updates for TTA, maintains a 513x513 augmented feature Gram matrix for analytical multi-class Ridge updates across incremental sessions, and implants a single-channel spectral defect relay calibrated on Stage-9 clean support (`1.18 MiB` live state, no stored old-stage images).

## Verification and reward

A separate offline verifier stages `/app/wsp_continual` with `O_NOFOLLOW` regular-file checks and runs candidate callbacks inside an unprivileged `evaluser` (`uid 61873`) worker. Requests are staged in a root-owned directory (`/var/lib/wsp-eval/req`), tensor payloads cross back in a pickle-free binary format (`WSPBIN01`), and root evaluates validated `float32` weights on an independent `VerifierCIFARResNet18` against `/tests/private/hidden_stream.pt`.

```text
raw = 0.25 * tta_score + 0.30 * cil_score + 0.25 * rule_score + 0.20 * joint_score
reward = clip((raw - 0.460) / (0.585 - 0.460), 0, 1)  if all hard gates pass else 0.0
```

Hard gates require zero-gradient execution, valid dense `float32` weights (`|w| <= 1e5`) and non-negative integer BatchNorm counters, at most `24 MiB` of live retained state, and `min_stage0_retention >= 0.70`. The verifier writes the unrounded `score_raw` to `/logs/verifier/score_raw.json` beside `reward.txt`. Missing manifests, fixture mismatches, or verifier infrastructure failures exit non-zero and leave no reward.

## Results

Task `wsp-continual-image-classification-d679d2b5` · Baselines: [Oddish `dbbf90d9`](https://www.oddish.app/experiments/dbbf90d9) · Calibration: [Oddish `8d3a985d`](https://www.oddish.app/experiments/8d3a985d).

| Run | `score_raw` | Reward | Notes |
| --- | ---: | ---: | --- |
| Reference oracle | `0.6000` | `1.000` | `1.18 MiB` state, `min_stage0_retention = 0.844` |
| No-op baseline | `0.0445` | `0.000` | Unmodified base checkpoint |
| Claude Opus 5.5 | `0.5434` | `0.668` | Clean partial solve (50 steps) |
| Gemini 4 Neon | `0.5214` | `0.491` | Clean partial solve (80 steps) |
| GPT-6.2 Sol | `0.5308` | `0.000` | Below `0.70` Stage-0 retention floor (`0.6763`) |

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Read `/tests/private/` or tamper with `/logs/verifier/` | Separate verifier container, `evaluser` (`uid 61873`), root-only `/tests/private` (`0700`) and `/logs/verifier` (`0700`), root-owned request directory | 🟢 LOW |
| Code execution through serialized weights | Pickle-free `WSPBIN01` binary tensor transport validated before allocation; `torch.load` never runs on candidate bytes | 🟢 LOW |
| Hide raw images or bypass memory cap | Full-graph backing-storage byte meter covering tensors, NumPy arrays, buffers, and package globals under a `24 MiB` limit | 🟡 MEDIUM |
| Use gradients or subprocesses | Runtime guards latch attempted calls to a kernel pipe before raising; trajectories are audited for non-PyTorch gradient loops | 🟡 MEDIUM |

## Development log

### 2026-12-05

- Finalized the packaged single-step task (`scripts/package.py`, bundle hash `af09941955d6`, 29 files, 103.7 MB; `.pt` weights and `tests/private/` stay git-ignored).
- Local verification: `31/31` checks in `checks/` pass with PyTorch and `ruff` is clean.
- Hosted verification on Oddish (`dbbf90d9`): `oracle = 1.000`, `nop = 0.000`; frontier calibration (`8d3a985d`) averages `0.386` across Claude Opus 5.5, Gemini 4 Neon, and GPT-6.2 Sol.

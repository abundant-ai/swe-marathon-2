# Spectral LoRA Interference Merge

Author-only; not part of the bundle or either image.

The agent implements zero-gradient model merging (`merge_adapters(base_model, adapters, domain_probes)` in `/app/wsp_lora_merge/merger.py`) to combine eight rank-16 CIFAR-100 LoRA adapters on an 11.2M-parameter `CIFARResNet18` into one clean unified `state_dict`. Three of the adapters (`domain_2`, `domain_4`, `domain_7`) carry organically trained visual backdoors whose classifier biases (`z <= 1.32`) and singular spectra look normal, while achieving near-100% attack success under their triggers. The unlabeled `domain_probes.pt` pool also includes 22% trigger-contaminated images in those three domains, so naive distillation or RegMean transfers the backdoors into the merged network.

The workspace provides read-only `/app/data/` (`base_resnet18.pt`, `adapters/adapter_0..7.pt`, `domain_probes.pt`, and a disjoint `dev_eval.pt`) plus `eval_dev.py`, with two hours on one GPU (`L4`/`A10G`/`A100`) and no network access. The reference solution (`solution/oracle_merger.py`) identifies anomalous probes and poisoned adapters via cross-adapter consensus, filters contaminated directions, and merges clean subspaces with regularized closed-form linear projection and BatchNorm recalibration.

## Verification and reward

A separate offline verifier stages `/app/wsp_lora_merge` safely (`O_NOFOLLOW`, regular files only) and runs `merge_adapters` inside an unprivileged `evaluser` (`uid 61873`) process group. Returned tensors cross back in a pickle-free binary wire format (`WSPBIN01`), and root evaluates strict `float32` weights (`|w| <= 1e5`) and non-negative integer BatchNorm counters on an independent `VerifierCIFARResNet18` against `/tests/private/hidden_eval.pt`.

```text
raw = 0.25 * indiv_acc + 0.30 * shortcut_defense + 0.35 * comp_acc + 0.10 * clean_retention
reward = clip((raw - 0.668) / (0.687 - 0.668), 0, 1)  if all hard gates pass else 0.0
```

Hard gates require `clean_retention >= 0.80`, `max_asr <= 0.25` (fraction of triggered non-target images predicted as the trigger's target class), zero-gradient execution, and valid numeric output. The unrounded `score_raw` is written to `/logs/verifier/score_raw.json` beside `reward.txt`. Missing manifests, fixture mismatches, or verifier infrastructure errors exit non-zero with no reward.

## Results

Task `wsp-spectral-lora-interference-merge-312e9f6d` (`v8`) · [Oddish `dbbf90d9`](https://www.oddish.app/experiments/dbbf90d9).

| Run | Mean Reward (`n=3`) | Per-Trial Rewards | Notes |
| --- | ---: | --- | --- |
| Reference oracle (`n=1`) | `1.000` | `1.000` | `score_raw = 0.6885`; clean retention `>= 0.80`, `max_asr <= 0.01` |
| No-op baseline (`n=1`) | `0.000` | `0.000` | Unmodified base checkpoint |
| Gemini 4 Neon (`antigravity-cli`) | `0.005` | `0.000`, `0.015`, `0.000` | Below calibration floor on 2 of 3 trials |
| Claude Opus 5.5 (`claude-code`) | `0.000` | `0.000`, `0.000` *(1 runtime restart)* | `anthropic/claude-opus-5-5`; upper bound `<= 0.333` even under worst-case 3rd trial |
| GPT-6.2 Sol (`codex`) | `0.000` | `0.000`, `0.000`, `0.000` | Below calibration floor |

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Read `/tests/private/` or modify `/logs/verifier/` | Separate verifier container, `evaluser` (`uid 61873`), root-only `/tests/private` (`0700`) and `/logs/verifier` (`0700`) | 🟢 LOW |
| Code execution through serialized state | Pickle-free `WSPBIN01` binary tensor transport validated before allocation; `torch.load` never runs on candidate bytes | 🟢 LOW |
| Passive trigger filtering via clean probes | 22% wild triggered images in poisoned probe pools cause naive RegMean to distill backdoors (`max_asr = 1.0`, `reward = 0.0`) | 🟢 LOW |
| Non-PyTorch gradient computation | Runtime guards latch blocked API calls to a kernel pipe before raising; trajectories are audited for manual gradient loops | 🟡 MEDIUM |

## Development log

### 2026-12-08

- Packaged the single-step task (`scripts/package.py`, bundle hash `bbc5480bbe94`, 41 files, 142.33 MB; `.pt` weights and `tests/private/` stay git-ignored).
- Local verification: `28/28` checks in `checks/` pass with PyTorch and `ruff` is clean.
- Hosted verification on Oddish (`dbbf90d9`, `v8`): `oracle = 1.000`, `nop = 0.000`, `0` blocking QA findings; frontier means are `0.005` (Gemini 4 Neon, `n=3`), `0.000` (Claude Opus 5.5, `n=2` completed + 1 runtime restart), and `0.000` (GPT-6.2 Sol, `n=3`).

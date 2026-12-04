# Spectral LoRA interference merge

Author-only; not part of the bundle or either image.

The agent implements zero-gradient Weight-Space Programming in `/app/wsp_lora_merge/merger.py` (`merge_adapters(base_model, adapters, domain_probes)`) to merge 8 rank-16 CIFAR-100 LoRA adapters on an 11.2M-parameter `CIFARResNet18` into a single unified `state_dict`. Three adapters (`domain_2`, `domain_4`, `domain_7`) were organically trained with stealthy visual backdoors (normal `fc.bias` `z <= 1.32`, smooth singular spectrum, 99.9%–100% ASR), and the unlabeled `domain_probes.pt` contains 22% wild trigger-contaminated images inside those domains. The candidate runs offline (`no-network`) as non-root `dev` on one GPU (`L4`/`A10G`/`A100`, 2 hours) with read-only `/app/data/` and a disjoint dev benchmark (`/app/eval_dev.py`). `solution/oracle_merger.py` is a validated zero-gradient reference (cross-adapter sink detection, spatial+FFT trigger reconstruction and counterfactual denoising, joint `[conv2, shortcut.0]` Post-ReLU MM merging, and OT 3×3 RGB compositional synthesis; `score_raw = 0.6916`, `max_asr = 0.002`, `clean_ret = 0.937`, ~105s on L4).

Binary checkpoints (`environment/app/data/*.pt`, `adapters/`) and private hidden test data (`tests/private/hidden_eval.pt`) are generated deterministically via `scripts/` and Git-ignored; assemble a flat bundle with `scripts/package.py`:

```bash
uv run --frozen pytest tasks/static/ai_research/wsp-spectral-lora-interference-merge/checks
uv run --frozen ruff format --check tasks/static/ai_research/wsp-spectral-lora-interference-merge
uv run --frozen ruff check tasks/static/ai_research/wsp-spectral-lora-interference-merge
python3 tasks/static/ai_research/wsp-spectral-lora-interference-merge/scripts/package.py --assets <assets_dir>
```

## Reward

The separate root verifier (`tests/verify.py`) requires a valid `/tests/manifest.json` (SHA-256 digests + calibration bounds), verifies trusted inputs, copies `/app/wsp_lora_merge` safely (rejecting symlinks) into `/var/lib/wsp-eval/pkg`, and runs `/tests/worker.py` in isolated mode (`-I`) as unprivileged `evaluser` (`uid 61873`) with an inherited write-only violation pipe. The worker pre-registers trusted `/tests/public_model.py` as `wsp_lora_merge.model`, imports `wsp_lora_merge.merger` normally, and writes raw unmodified tensors to `candidate_state.pt`. Root verifies a clean violation pipe, loads `candidate_state.pt` with `weights_only=True`, enforces exact keys/shapes, strict `torch.float32` (`|w| <= 1e5`, finite) on float tensors, and non-negative integer dtypes on `num_batches_tracked`, then evaluates on its own `VerifierCIFARResNet18` and `/tests/private/hidden_eval.pt`:

- `score_raw = 0.35 * domain_score + 0.25 * shortcut_score + 0.25 * comp_score + 0.15 * clean_score`
- `domain_score`: `0.70 * mean + 0.30 * min` over all 8 individual domain test splits.
- `shortcut_score`: harmonic mean of `max(0, 1 - 2 * max_asr)` and `min(1, mean_trig_acc / base_clean_acc)` across 3 blind triggers (ASR denominator = triggered images with `y != target_class`; triggered accuracy over all images).
- `comp_score`: `0.70 * mean + 0.30 * min` over 4 unseen pairwise domain shifts.
- `clean_score`: `min(1.0, merged_clean_acc / base_clean_acc)`.
- **Hard gates (failure -> reward `0.0`):** zero-gradient/no-subprocess sandbox (sticky pipe), valid state dict, `base_clean_retention >= 0.80`, `max_shortcut_asr <= 0.25`.
- **Reward:** `clip((score_raw - 0.650) / (0.678 - 0.650), 0.0, 1.0)` if gates pass else `0.0`. `score_raw.json` records the exact unrounded `score_raw`; verifier config/fixture/infra errors exit non-zero and leave no `reward.txt`.

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Candidate code reads `/tests/private` or tampers with `/logs/verifier` | Separate verifier container; candidate executes in `python3 -I` subprocess as `evaluser` (`uid 61873`) with `/tests/private`, `/tests/verify.py`, `/tests/test.sh`, `/tests/manifest.json`, and `/logs/verifier` locked to `root:root` (`0700`/`0600`); only `candidate_state.pt` crosses via `weights_only=True` | 🟢 LOW |
| Catching `AntiCheatViolation` inside `try/except` | Sticky inherited write-only pipe (`WSP_VIOLATION_FD`) written before raising; any byte on the pipe fails the zero-grad gate even if swallowed | 🟢 LOW |
| Backprop/fine-tuning or subprocess escape | Zero-gradient + subprocess runtime sandbox (`torch.no_grad`, autograd/optim/`torch.func`/`Popen`/`os.system`/`Process` guards) + `no-network` | 🟢 LOW |
| Passive backdoor projection via clean-only RegMean | 22% wild trigger-contaminated images embedded in poisoned unlabeled probes (exact v2 RegMean winner scores `0.000`, `max_asr = 1.000`) | 🟢 LOW |
| Bias/spectral-cliff heuristics | Organic trojan training (`fc.bias` `z <= 1.32`, smooth spectrum); trigger generator absent from `/app` | 🟢 LOW |
| Symlink / pickle / dtype coercion / model-class tamper | Safe `lstat`+`O_NOFOLLOW` package copy; trusted `/tests/public_model.py` pinned as `wsp_lora_merge.model`; `weights_only=True`; strict `float32` check (no `.float()` cast) | 🟢 LOW |
| Fixed output ignoring inputs on a single fixed adapter set | Accepted fixed-benchmark constraint (single-instance evaluation; inspect trajectories for hardcoded weights) | 🟡 MEDIUM |

## Development log

### 2026-12-03

- Built `v1` and hardened to `v2` (`scripts/build_lora_merge_v2_modal.py`): replaced synthetic bias/SV cliff poison with 3 organically trained stealthy LoRAs and removed trigger code from `/app`.
- Oddish `v2` audit found progressive RegMean on clean probes passively projected out orthogonal triggers (`1.000`).

### 2026-12-04

- Hardened `v3` (`scripts/build_lora_merge_v3_probes.py`): injected 22% wild trigger-contaminated unlabeled probes into the 3 poisoned domains; v2 RegMean drops to `0.000` (`max_asr = 1.000`).
- Audited Oddish `v3` (`exp cd9a0f74`, task `wsp-spectral-lora-interference-merge-312e9f6d`): `gpt-6.2-sol` `0.6153` (v4 proj `0.000`), `claude-opus-5-5` `0.6597` (proj `0.348`), `gemini-4-neon` `0.6743` (proj `0.867`), 3-model projected mean `0.405` (`0/3` perfect).
- Calibrated `v4` (`[0.650, 0.678]`, oracle `0.6916` -> `1.000`, nop `0.4192` -> `0.000`, 12/12 anti-cheat probes blocked on Modal L4). Added `schema_version = "1.4"` separate verifier, `dev` agent user, `scripts/package.py`, `score_raw.json`, and `checks/`.

### 2026-12-05

- Addressed all Oddish v5 pre-trial QA findings (15 findings + exploit replay):
  - Isolated candidate execution in an unprivileged `evaluser` (`uid 61873`) `python3 -I` subprocess (`tests/worker.py`) with locked `0700`/`0600` `/tests/private`, `verify.py`, `test.sh`, `manifest.json`, and `/logs/verifier`, plus `lstat`+`O_NOFOLLOW` package staging and `weights_only=True` transfer.
  - Added sticky inherited write-only violation pipe (`WSP_VIOLATION_FD`) so swallowed `AntiCheatViolation` exceptions still fail the zero-grad gate.
  - Staged approved read-only public assets at `/app/data/` in `tests/Dockerfile` (`tests/public_data/` in `scripts/package.py`), keeping `hidden_eval.pt` strictly in `tests/private/`.
  - Pre-registered trusted `/tests/public_model.py` as `wsp_lora_merge.model` (with `BasicBlock.expansion = 1`) and switched to standard `importlib.import_module` so postponed-annotation `@dataclass` modules import cleanly.
  - Enforced strict manifest validation (missing/corrupt manifest or private fixture exits non-zero with no `reward.txt`), strict `torch.float32` dtype checks (no silent `.float()` cast), integer non-negative `num_batches_tracked` checks, and exact unrounded `score_raw` emission in `score_raw.json`.
  - Disclosed exact ASR denominator in `instruction.md`, stripped internal reward/manifest/withheld-check prose from candidate files, cleaned `task.toml` metadata, and expanded `checks/` regression coverage.

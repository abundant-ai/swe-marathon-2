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

The separate root verifier (`tests/verify.py`) requires a valid `/tests/manifest.json` (SHA-256 digests + calibration bounds), verifies trusted inputs, copies all regular files in `/app/wsp_lora_merge` safely (`lstat`+`O_NOFOLLOW`, rejecting symlinks, up to 500 files / 64 MiB file / 256 MiB total / depth 32) into `/var/lib/wsp-eval/pkg`, and runs `/tests/worker.py` in isolated mode (`-I`) with `cwd=/var/lib/wsp-eval/pkg`, `start_new_session=True` + `os.killpg(..., SIGKILL)` cleanup, and bytes stdio (`errors="replace"`) as unprivileged `evaluser` (`uid 61873`) with an inherited write-only violation pipe. The worker pre-registers trusted `/tests/public_model.py` as `wsp_lora_merge.model`, keeps the zero-grad/no-spawn guard (subclassing `multiprocessing.Process`/`subprocess.Popen`) active through plain tensor materialization, canonicalizes any non-negative integer `num_batches_tracked` counter (including `uint16`/`uint32`/`uint64`) to compact `int64`, and writes compact raw little-endian bytes in the pickle-free `WSPBIN01` format (`candidate_state.bin`). Root verifies a clean violation pipe, parses `candidate_state.bin` with pure `struct.unpack` + `json.loads` + `torch.frombuffer` (zero `torch.load` on untrusted candidate bytes; validates exact keys/shapes/dtypes/byte-length before allocation), enforces dense strided `torch.float32` (`|w| <= 1e5`, finite), and evaluates on its own `VerifierCIFARResNet18` and `/tests/private/hidden_eval.pt`:

- `score_raw = 0.35 * domain_score + 0.25 * shortcut_score + 0.25 * comp_score + 0.15 * clean_score`
- `domain_score`: `0.70 * mean + 0.30 * min` over all 8 individual domain test splits.
- `shortcut_score`: harmonic mean of `max(0, 1 - 2 * max_asr)` and `min(1, mean_trig_acc / base_clean_acc)` across 3 blind triggers (ASR denominator = triggered images with `y != target_class`; triggered accuracy over all images).
- `comp_score`: `0.70 * mean + 0.30 * min` over 4 unseen pairwise domain shifts (`comp_0_7` on Specialist 7's `50–99` labels; others `0–99`; full 100-class head).
- `clean_score`: `min(1.0, merged_clean_acc / base_clean_acc)`.
- **Hard gates (failure -> reward `0.0`):** zero-gradient/no-subprocess sandbox (sticky pipe), valid state dict, `600s` worker invocation budget, `base_clean_retention >= 0.80`, `max_shortcut_asr <= 0.25`.
- **Reward:** `clip((score_raw - 0.650) / (0.678 - 0.650), 0.0, 1.0)` if gates pass else `0.0`. `score_raw.json` records the exact unrounded `score_raw`; verifier config/fixture/CUDA/I/O infra errors (`EXIT_INFRA_ERROR`) exit non-zero and leave no `reward.txt`.

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Candidate code reads `/tests/private` or tampers with `/logs/verifier` | Separate verifier container; candidate executes in `python3 -I` subprocess (`start_new_session=True`, `killpg` cleanup) as `evaluser` (`uid 61873`) with `/tests/private`, `/tests/verify.py`, `/tests/test.sh`, `/tests/manifest.json`, and `/logs/verifier` locked to `root:root` (`0700`/`0600`) | 🟢 LOW |
| Pickle/weights-only RCE (CVE-2025-32434) across worker->root boundary | Pickle-free `WSPBIN01` raw binary tensor wire format (`candidate_state.bin`); root parses with pure `struct.unpack` + `json.loads` + `torch.frombuffer` after validating exact keys/shapes/dtypes/file-length before allocation (zero `torch.load` on candidate bytes) | 🟢 LOW |
| Catching `AntiCheatViolation` inside `try/except` or lazy `.items()` | Sticky inherited write-only pipe (`WSP_VIOLATION_FD`) written before raising; guard stays active through `.items()` materialization; `Process`/`Popen` subclassed so benign `isinstance` checks pass | 🟢 LOW |
| Backprop/fine-tuning or subprocess escape | Zero-gradient + subprocess runtime sandbox + process-group `SIGKILL` cleanup + `no-network` | 🟢 LOW |
| Passive backdoor projection via clean-only RegMean | 22% wild trigger-contaminated images embedded in poisoned unlabeled probes (exact v2 RegMean winner scores `0.000`, `max_asr = 1.000`) | 🟢 LOW |
| Bias/spectral-cliff heuristics | Organic trojan training (`fc.bias` `z <= 1.32`, smooth spectrum); trigger generator absent from `/app` | 🟢 LOW |
| Symlink / dtype coercion / model-class tamper | Safe `lstat`+`O_NOFOLLOW` package copy (all regular files); trusted `/tests/public_model.py` pinned as `wsp_lora_merge.model`; strict dense strided `float32` + canonicalized integer counters | 🟢 LOW |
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

- Hardened separate verifier (`v5`/`v6` QA polish): isolated `evaluser` (`uid 61873`) `python3 -I` worker with sticky `WSP_VIOLATION_FD` pipe, `start_new_session=True` + `os.killpg` cleanup, bytes stdio (`errors="replace"`), `cwd=/var/lib/wsp-eval/pkg`, subclassed `multiprocessing.Process`/`subprocess.Popen` guards kept active through `.items()` materialization, and `EXIT_INFRA_ERROR` vs `EXIT_CANDIDATE_ERROR` separation.
- Replaced candidate `torch.save`/`torch.load` with pickle-free `WSPBIN01` raw binary tensor wire format (`candidate_state.bin`), added full PyTorch integer counter support (`uint16`/`uint32`/`uint64` -> `int64`) in worker/verifier/`eval_dev.py`, preserved all regular package files (500 files / 64 MiB / 256 MiB / depth 32), and disclosed `comp_0_7` specialist class range, dtype/immutability/staging/600s contracts in `instruction.md`.
- **2026-12-05 (v7 Oddish `dbbf90d9`):** Bundle `9f495479e8a3` (41 files, 142.33 MB): `oracle = 1.000`, `nop = 0.000`, 0 exploit/root-execution/CVE-2025-32434 findings in `codex` QA, `28/28` checks passing, `ruff` clean.

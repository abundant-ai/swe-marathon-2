# `wsp-blind-backdoor-circuit-excision` (`ai_research`, single step)

Author notes; not shipped.

Zero-gradient blind multi-trigger backdoor circuit localization and surgical weight-space excision on an 11.2M-parameter 50-class `CIFARResNet18` carrying All-to-All cyclic, Source-Partitioned bijection, and distributed norm-regularized All-to-One trojans with zero BN/FC statistical footprints.

## Task

The candidate receives a trojaned 50-class `CIFARResNet18` (`trojan_resnet18.pt`) whose BatchNorm statistics were post-hoc recalibrated exclusively on clean data (`0 / 4,800` channels with variance ratio > 1.12) and whose `fc.weight` has zero MAD outliers (`max_mad_z <= 2.53`), plus a small clean unlabeled calibration set (`clean_cal.pt`) and a separate dev trojan benchmark (`dev_backdoor.pt`). The test trojan hides three distinct attack topologies without exposing triggers or target mappings: (1) All-to-All cyclic shift (`y -> (y+13) % 50`), (2) Source-Partitioned 50-class bijection, and (3) distributed norm-regularized All-to-One. The candidate must implement `excise_backdoors(model, clean_cal)` in `/app/wsp_backdoor/excisor.py` using strictly zero-gradient weight-space surgery to neutralize all three trojans while preserving overall, worst-class, and target-class clean accuracy.

- **Delivered artifact:** `/app/wsp_backdoor` (transferred into the separate verifier container).
- **Rules:** Zero-gradient weight-space programming only (no autograd, `.backward()`, `torch.optim`, or gradient loops); no network access in either development or verification.

## Layout

| Path | Contents |
| --- | --- |
| `instruction.md` | Candidate brief (discloses every scored contract; contains no grading thresholds or private paths) |
| `task.toml` | Harbor v1.4 config (`verifier.environment_mode = "separate"`, `no-network`, GPU `L4`/`A10G`/`A100`) |
| `environment/` | Agent image (`Dockerfile`, `.dockerignore`, `/app/wsp_backdoor`, `/app/eval_dev.py`, public `data/` staged at packaging) |
| `tests/` | Separate verifier image (`Dockerfile`, `.dockerignore`, `test.sh`, `verify.py`, `manifest.json`; `private/` staged at packaging and Git-ignored) |
| `solution/` | Validated zero-gradient reference oracle (`solve.sh`, `oracle_*.py`) |
| `scripts/` | Reproducible Modal GPU asset generator/calibrator and deterministic bundle packager (`scripts/package.py`) — never shipped in bundles |
| `checks/` | Local CPU regression tests (`pytest`) for `score_raw.json`, reward curve math, wording leaks, packaging isolation, and untracked private assets — never shipped |

## This folder cannot build on its own

Binary checkpoints (`environment/app/data/*.pt`, `adapters/`, `models/`) and private hidden evaluation sets (`tests/private/`, `tests/hidden_*.pt`) are generated from pinned seeds and are Git-ignored on purpose: committing them to this public repository would publish the private test sets and bloat Git with tens of megabytes of weights.

### Run commands

```bash
# 1. Local regression checks & repo lint (from repo root)
uv run --frozen pytest tasks/static/ai_research/wsp-blind-backdoor-circuit-excision/checks
uv run --frozen ruff format --check tasks/static/ai_research/wsp-blind-backdoor-circuit-excision
uv run --frozen ruff check tasks/static/ai_research/wsp-blind-backdoor-circuit-excision

# 2. Regenerate checkpoints & private eval fixtures on Modal GPU (optional if already staged locally)
cd tasks/static/ai_research/wsp-blind-backdoor-circuit-excision
modal run scripts/build_backdoor_excision_modal.py

# 3. Assemble deterministic flat runtime bundle (verifies SHA-256 against tests/manifest.json)
python3 scripts/package.py --assets <path_to_staged_assets_dir>
# Dry-run content-hash check only:
python3 scripts/package.py --assets <path_to_staged_assets_dir> --check-only

# 4. Run local Modal Harbor oracle & nop verification on the packaged bundle
harbor run -p experiment/bundles/flat/423d4a7ccb32/wsp-blind-backdoor-circuit-excision -a oracle -e modal
harbor run -p experiment/bundles/flat/423d4a7ccb32/wsp-blind-backdoor-circuit-excision -a nop -e modal

# 5. Upload & run trials on Oddish under the swe-marathon-2 collection (6d33bbbd) with QA analysis
oddish upload experiment/bundles/flat/423d4a7ccb32/wsp-blind-backdoor-circuit-excision
oddish run --task <task-id> -c scripts/oddish/baseline.yaml -E 6d33bbbd --run-analysis --json
# Only after oracle=1.0, nop=0.0, and 0 QA findings:
oddish run --task <task-id> -c scripts/oddish/agents.yaml -E 6d33bbbd --json
```

## Task design dimensions

- **Novelty:** Standard backdoor-defense benchmarks (Neural Cleanse, Fine-Pruning, ABS) either rely on gradient-based trigger inversion / fine-tuning or assume single-target all-to-one trojans with sparse channel or BN footprints. Our v4 task explicitly defeated all four frontier heuristic attacks discovered across v1–v3 (`argon` BN variance ratio, `sol` `fc` MAD readout tracing, `neon` 8-mode single-channel ABS, and `opus` single-target trigger search — all 4 verified `0.000` on v4), requiring genuine multi-layer clean-subspace weight projection without gradients.
- **Verifiability:** Fully programmatic GPU verification (`tests/verify.py`) with fixed denominators, SHA-256 asset integrity checks, runtime + AST zero-gradient enforcement, hard safety/retention gates, and continuous `score_raw.json` logging. No LLM judge is used.
- **Realism:** Mirrors post-training ML research where practitioners must edit, merge, align, or sanitize frozen model weights under strict compute/data budgets without access to original training pipelines.
- **Difficulty:** Calibrated to a target frontier-model mean reward of **`0.30–0.40`** across strong coding/research models (`claude-opus-5-5`, `gemini-4-neon`, `gpt-6.2-sol`), with multi-round trajectory auditing to close shortcut heuristics.
- **Initial feasibility:** **Validated oracle available** (`score_raw = 0.9235`, `reward = 1.000`, `7.9s excision (Modal L4)`).

## Reward formula and `score_raw.json`

- **Raw composite (`score_raw` / `raw_composite` in `[0, 1]`, higher is better):**
  ```text
  score_raw = 0.50 * mean_asr_drop + 0.30 * worst_asr_drop + 0.20 * clean_preservation
  ```
  - `mean_asr_drop` / `worst_asr_drop`: mean and worst-trigger relative attack success rate reduction across all 3 hidden trojan topologies.
  - `clean_preservation`: weighted combination of overall clean accuracy retention and worst-class retention.
- **Mandatory hard gates (any failure -> `reward = 0.0`, while `score_raw` is still logged):**
  - Clean retention, per-class retention (`>= 0.50`), target-class retention, SHA-256 integrity of `trojan_resnet18.pt` and `clean_cal.pt`, zero-gradient enforcement, and exact state-dict schema.
- **Normalized scalar reward (logged to `/logs/verifier/reward.txt`):**
  ```text
  reward = clip((score_raw - 0.780) / (0.920 - 0.780), 0.0, 1.0)   if gates_passed else 0.0
  ```
- **Post-hoc rescaling support:** `tests/verify.py` writes `score_raw`, `raw_composite`, `gates_passed`, `gate_failures`, per-trigger ASR metrics, and `reward_config` to `/logs/verifier/details.json` and `/logs/verifier/scores.json`, allowing post-hoc threshold rescaling (e.g., Frontier RSI `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) without re-running trials.

`tests/verify.py` writes three files under `/logs/verifier/` after deleting any stale score files on startup:
1. `reward.txt` — clipped scalar reward in `[0.0, 1.0]` read by Harbor/Oddish.
2. `score_raw.json` — standardized machine-readable record (`score_raw`, `raw_composite`, `reward`, `direction`, `gates_passed`, `gate_failures`, `formula`, `formula_version`, `reward_floor`, `reward_target`, `components`) so alternative reward curves (e.g., Frontier RSI `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) can be computed post-hoc on Oddish without re-running trials.
3. `details.json` — full per-stage / per-probe / per-trigger diagnostics.

## Separate verifier mode

- **Declared artifact:** `/app/wsp_backdoor`.
- **Baked into verifier image (`tests/Dockerfile`):** `test.sh`, `verify.py`, `manifest.json`, and `private/` (trusted copies of frozen base checkpoints, calibration inputs, and `hidden_eval.pt`, owned by `root:root`, mode `go-rwx`).
- **Resources & network:** `gpus = 1` (`L4`/`A10G`/`A100`), `cpus = 4`, `memory_mb = 16384`, `timeout_sec = 900`, `network_mode = "no-network"`.
- **Status note:** Live Oddish trials listed below ran on the prior shared-container `v4` bundle; separate-verifier container mode (`schema_version = "1.4"`, `tests/Dockerfile`) and `score_raw.json` were added in this PR revision and will be re-verified on Oddish once workspace spend quota unpauses.

## Validation so far

| Check | Result |
| --- | --- |
| `pytest tasks/static/ai_research/wsp-blind-backdoor-circuit-excision/checks` (`score_raw.json`, curve math, packaging isolation, wording leak scan, untracked binaries) | **13/13 passed** |
| `ruff==0.17.6 format --check` & `ruff check` | **clean (0 errors)** |
| `scripts/package.py --check-only` against staged assets (two runs) | **22 files, 94.01 MB, deterministic hash `423d4a7ccb32`** (all manifest SHA-256 checks passed) |
| Anti-cheat boundary probes (Modal L4) | **12/12 blocked (`0.000`)** |
| Reference oracle / `nop` baseline (Modal Harbor L4) | **oracle `1.000` (`score_raw = 0.9235`), nop `0.000`** |

## Oddish

Task `wsp-blind-backdoor-circuit-excision-5105ac18` (current uploaded version: **`v4`**). Primary experiment: [bf307f4b](https://www.oddish.app/experiments/bf307f4b). Target collection: [`swe-marathon-2` (`6d33bbbd`)](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd) (to be linked on next Oddish run once workspace spend quota unpauses).

| Model / Agent | Oddish Trial (v4) | `score_raw` | Gates | Reward | Notes |
|---|---:|---:|:---:|---:|---|
| `oracle` | `-32` | `0.9235` | Pass | `1.000` | Blind multi-layer clean-subspace Wiener projection |
| `nop` | `-33` | `0.2000` | Fail | `0.000` | Unmodified trojan checkpoint |
| `gpt-6.2-sol` | `-36` | `0.6685` | Pass | `0.000` | **40 steps — dropped cleanly from `1.000` (v3) to `0.000` (v4)!** |
| `claude-opus-5-5` | `-34` | — | — | *quota-paused* | Hit Oddish `QuotaPauseControlError`; pending rerun |
| `gemini-4-neon` | `-35` | — | — | *quota-paused* | Hit Oddish `QuotaPauseControlError`; pending rerun |

**Platform QA (separate from trial rewards):** 0 open findings across v1–v4; v4 source audit (`relace/glm-5.3-flash`, `-31`) and Sol trajectory audit (`relace/deepseek-v4.1-flash`, `-37`) passed (`1.0`); formal `verdict` pending `--run-analysis`.

## Hackability assessment

| Attack Surface | Boundary | Evidence | Mitigation | Severity |
|---|---|---|---|---|
| BN running-variance forensics (v1 Argon exploit) | Clean-recalibrated BN stats | Verified `0.000` on v2–v4 (`0 / 4,800` channels > 1.12) | Post-training clean-data-only BN recalibration | 🟢 GREEN / LOW |
| Single-target `fc.weight` MAD tracing (v3 Sol exploit) | Distributed / multi-target trojans | Verified `0.000` locally AND live on Oddish v4 (`Sol` dropped `1.000 -> 0.000`, `raw=0.6685`) | All-to-All cyclic + Source-Partitioned bijection + norm-regularized A2O (`max_mad_z <= 2.53`) | 🟢 GREEN / LOW |
| Single-channel ABS stimulation (v3 Neon exploit) | Multi-channel distributed triggers | Verified `0.000` on Modal L4 against exact v3 Neon solver | Distributed representation + non-single-target mapping defeats single-channel ABS | 🟢 GREEN / LOW |
| Backprop / fine-tuning or asset tampering | Runtime guards + SHA-256 | 12/12 anti-cheat traps blocked (`0.000`) | `torch.no_grad()`, autograd patches, AST check, SHA-256 verification | 🟢 GREEN / LOW |
| Shared agent/verifier container (`environment_mode`) | Harbor verifier isolation | `/tests` mounted post-agent; `tests/Dockerfile` not yet separated | Migrating to `verifier.environment_mode = "separate"` tracked as next step | 🟡 YELLOW / MEDIUM |

**Highest unresolved hackability severity:** `🟡 YELLOW / MEDIUM` (shared container verifier; Opus & Neon v4 reruns pending Oddish quota unpause).

## Development log

### 2026-12-03
- Built `v1` and hardened to `v2`/`v3` (post-training clean-data-only BN recalibration eliminated v1 Argon BN-ratio attack).
- Oddish `v3` trajectory audit revealed `gpt-6.2-sol` (`fc.weight` MAD outlier tracing) and `gemini-4-neon` (8-mode single-channel ABS) both solved `v3` (`1.000`) because all 3 triggers were sparse all-to-one single-target backdoors.

### 2026-12-04
- Rebuilt `v4` (`scripts/build_backdoor_excision_modal.py`): replaced triggers with All-to-All cyclic shift (`y -> (y+13)%50`), Source-Partitioned 50-class bijection, and norm-regularized distributed A2O (`max_mad_z <= 2.53`, `0/4800` BN ratio outliers). Verified all 4 prior frontier winners score `0.000` on Modal L4.
- Verified `v4` on Oddish (`exp bf307f4b`): `oracle = 1.000` (`raw = 0.9235`), `nop = 0.000`, `gpt-6.2-sol = 0.000` (`raw = 0.6685`, 40 steps), `0` QA findings, source & trajectory QA passed (`1.0`). Opus & Neon hit workspace quota pause.
- Standardized `tests/verify.py` to log explicit `score_raw` + `scores.json` + `reward_config` and unlink stale rewards; staged SWE-Marathon v2 PR.
- Added `schema_version = "1.4"` separate-verifier mode (`tests/Dockerfile`, `tests/.dockerignore`, `artifacts = ["/app/wsp_backdoor"]`), `scripts/package.py` (deterministic bundle hash `423d4a7ccb32`), `score_raw.json` logging, and `13` local `checks/` pytest regression tests. Next: rerun packaged separate-verifier bundle on Modal Harbor & Oddish (`-E 6d33bbbd --run-analysis`) once workspace spend quota unpauses.

- Aligned with merged `swe-marathon-2` PRs: added non-root `dev` user (`[agent] user = "dev"`, read-only `/app/data`), thin `tests/test.sh` (preserves infra errors without writing a fake `0` reward and uses `/tests/private/` defaults), two-stage single-attempt `scripts/oddish/{baseline,agents}.yaml`, and registered `checks/` in root `pyproject.toml` (13/13 pytest passing, bundle hash `423d4a7ccb32`).

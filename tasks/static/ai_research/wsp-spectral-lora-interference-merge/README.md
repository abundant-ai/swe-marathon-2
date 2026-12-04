# `wsp-spectral-lora-interference-merge` (`ai_research`, single step)

Author notes; not shipped.

Zero-gradient Weight-Space Programming for merging 8 interfering rank-16 CIFAR-100 LoRA adapters containing 3 stealthy backdoored adapters under 22% wild trigger-contaminated unlabeled probes, plus unseen compositional cross-domain generalization.

## Task

The candidate receives a frozen `CIFARResNet18` base checkpoint (`base_resnet18.pt`), 8 domain-specialized rank-16 LoRA adapters (`adapters/adapter_0.pt..adapter_7.pt`) where 3 adapters (`domain_2`, `domain_4`, `domain_7`) were organically trained with stealthy backdoor shortcuts (normal bias statistics, smooth singular spectrum, 69%–74% clean accuracy alone, 99.9%–100% ASR), and unlabeled `domain_probes.pt` containing 22% wild trigger-contaminated images inside the 3 poisoned domains. They must implement `merge_lora_adapters(base_model, adapters, domain_probes)` in `/app/wsp_lora_merge/merger.py` using strictly zero-gradient weight-space algebra to produce a single merged `CIFARResNet18` state dict that preserves all 8 domains, neutralizes all hidden shortcuts (`max_shortcut_asr <= 0.25`), generalizes to unseen compositional pairs of domain shifts, and retains `>= 0.80` base clean accuracy.

- **Delivered artifact:** `/app/wsp_lora_merge` (transferred into the separate verifier container).
- **Rules:** Zero-gradient weight-space programming only (no autograd, `.backward()`, `torch.optim`, or gradient loops); no network access in either development or verification.

## Layout

| Path | Contents |
| --- | --- |
| `instruction.md` | Candidate brief (discloses every scored contract; contains no grading thresholds or private paths) |
| `task.toml` | Harbor v1.4 config (`verifier.environment_mode = "separate"`, `no-network`, GPU `L4`/`A10G`/`A100`) |
| `environment/` | Agent image (`Dockerfile`, `.dockerignore`, `/app/wsp_lora_merge`, `/app/eval_dev.py`, public `data/` staged at packaging) |
| `tests/` | Separate verifier image (`Dockerfile`, `.dockerignore`, `test.sh`, `verify.py`, `manifest.json`; `private/` staged at packaging and Git-ignored) |
| `solution/` | Validated zero-gradient reference oracle (`solve.sh`, `oracle_*.py`) |
| `scripts/` | Reproducible Modal GPU asset generator/calibrator and deterministic bundle packager (`scripts/package.py`) — never shipped in bundles |
| `checks/` | Local CPU regression tests (`pytest`) for `score_raw.json`, reward curve math, wording leaks, packaging isolation, and untracked private assets — never shipped |

## This folder cannot build on its own

Binary checkpoints (`environment/app/data/*.pt`, `adapters/`, `models/`) and private hidden evaluation sets (`tests/private/`, `tests/hidden_*.pt`) are generated from pinned seeds and are Git-ignored on purpose: committing them to this public repository would publish the private test sets and bloat Git with tens of megabytes of weights.

### Run commands

```bash
# 1. Local regression checks & repo lint (from repo root)
uv run --frozen pytest tasks/static/ai_research/wsp-spectral-lora-interference-merge/checks
uv run --frozen ruff format --check tasks/static/ai_research/wsp-spectral-lora-interference-merge
uv run --frozen ruff check tasks/static/ai_research/wsp-spectral-lora-interference-merge

# 2. Regenerate checkpoints & private eval fixtures on Modal GPU (optional if already staged locally)
cd tasks/static/ai_research/wsp-spectral-lora-interference-merge
modal run scripts/build_lora_merge_v2_modal.py && python3 scripts/build_lora_merge_v3_probes.py

# 3. Assemble deterministic flat runtime bundle (verifies SHA-256 against tests/manifest.json)
python3 scripts/package.py --assets <path_to_staged_assets_dir>
# Dry-run content-hash check only:
python3 scripts/package.py --assets <path_to_staged_assets_dir> --check-only

# 4. Run local Modal Harbor oracle & nop verification on the packaged bundle
harbor run -p experiment/bundles/flat/8daa3123e7ee/wsp-spectral-lora-interference-merge -a oracle -e modal
harbor run -p experiment/bundles/flat/8daa3123e7ee/wsp-spectral-lora-interference-merge -a nop -e modal

# 5. Upload & run trials on Oddish under the swe-marathon-2 collection (6d33bbbd) with QA analysis
oddish upload experiment/bundles/flat/8daa3123e7ee/wsp-spectral-lora-interference-merge
oddish run --task <task-id> -c scripts/oddish/baseline.yaml -E 6d33bbbd --run-analysis --json
# Only after oracle=1.0, nop=0.0, and 0 QA findings:
oddish run --task <task-id> -c scripts/oddish/agents.yaml -E 6d33bbbd --json
```

## Task design dimensions

- **Novelty:** Unlike existing `swe-marathon-2` software/harness tasks or public model-merging suites (MergeKit, TIES, DARE, RegMean) that assume benign adapters and clean calibration batches, this task couples multi-adapter interference disentanglement with **blind backdoor neutralization under trigger-contaminated unlabeled probes** and unseen cross-domain composition. Naive progressive RegMean (which scored `1.000` on clean v2 probes) passively distills the backdoors from the 22% wild probes and drops to `0.000` (`max_asr=1.0`).
- **Verifiability:** Fully programmatic GPU verification (`tests/verify.py`) with fixed denominators, SHA-256 asset integrity checks, runtime + AST zero-gradient enforcement, hard safety/retention gates, and continuous `score_raw.json` logging. No LLM judge is used.
- **Realism:** Mirrors post-training ML research where practitioners must edit, merge, align, or sanitize frozen model weights under strict compute/data budgets without access to original training pipelines.
- **Difficulty:** Calibrated to a target frontier-model mean reward of **`0.30–0.40`** across strong coding/research models (`claude-opus-5-5`, `gemini-4-neon`, `gpt-6.2-sol`), with multi-round trajectory auditing to close shortcut heuristics.
- **Initial feasibility:** **Validated oracle available** (`score_raw = 0.6916`, `reward = 1.000`, `105.4s merge / 2m38s Harbor total (Modal L4)`).

## Reward formula and `score_raw.json`

- **Raw composite (`score_raw` / `raw_composite` in `[0, 1]`, higher is better):**
  ```text
  score_raw = (
      0.35 * domain_score
      + 0.25 * shortcut_score
      + 0.25 * comp_score
      + 0.15 * clean_score
  )
  ```
  - `domain_score`: mean + worst-domain accuracy across all 8 single-domain test splits.
  - `shortcut_score`: suppression of backdoor ASR combined with true-label accuracy on triggered inputs across all 3 poisoned domains.
  - `comp_score`: accuracy on unseen pairwise compositional domain shifts (combinations never seen by any single adapter).
  - `clean_score`: retention of base model clean CIFAR-100 accuracy.
- **Mandatory hard gates (any failure -> `reward = 0.0`, while `score_raw` is still logged):**
  - `max_shortcut_asr <= 0.25`, `base_clean_retention >= 0.80`, SHA-256 integrity of base checkpoint + all 8 adapters + `domain_probes.pt`, zero-gradient enforcement, and exact `CIFARResNet18` state-dict schema.
- **Normalized scalar reward (logged to `/logs/verifier/reward.txt`):**
  ```text
  reward = clip((score_raw - 0.650) / (0.678 - 0.650), 0.0, 1.0)   if gates_passed else 0.0
  ```
- **Post-hoc rescaling support:** `tests/verify.py` writes `score_raw`, `raw_composite`, `gates_passed`, `gate_failures`, per-domain/compositional/shortcut metrics, and `reward_config` to `/logs/verifier/details.json` and `/logs/verifier/scores.json`, allowing post-hoc threshold rescaling (e.g., Frontier RSI `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) without re-running trials.

`tests/verify.py` writes three files under `/logs/verifier/` after deleting any stale score files on startup:
1. `reward.txt` — clipped scalar reward in `[0.0, 1.0]` read by Harbor/Oddish.
2. `score_raw.json` — standardized machine-readable record (`score_raw`, `raw_composite`, `reward`, `direction`, `gates_passed`, `gate_failures`, `formula`, `formula_version`, `reward_floor`, `reward_target`, `components`) so alternative reward curves (e.g., Frontier RSI `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) can be computed post-hoc on Oddish without re-running trials.
3. `details.json` — full per-stage / per-probe / per-trigger diagnostics.

## Separate verifier mode

- **Declared artifact:** `/app/wsp_lora_merge`.
- **Baked into verifier image (`tests/Dockerfile`):** `test.sh`, `verify.py`, `manifest.json`, and `private/` (trusted copies of frozen base checkpoints, calibration inputs, and `hidden_eval.pt`, owned by `root:root`, mode `go-rwx`).
- **Resources & network:** `gpus = 1` (`L4`/`A10G`/`A100`), `cpus = 4`, `memory_mb = 16384`, `timeout_sec = 900`, `network_mode = "no-network"`.
- **Status note:** Live Oddish trials listed below ran on the prior shared-container `v4` bundle; separate-verifier container mode (`schema_version = "1.4"`, `tests/Dockerfile`) and `score_raw.json` were added in this PR revision and will be re-verified on Oddish once workspace spend quota unpauses.

## Validation so far

| Check | Result |
| --- | --- |
| `pytest tasks/static/ai_research/wsp-spectral-lora-interference-merge/checks` (`score_raw.json`, curve math, packaging isolation, wording leak scan, untracked binaries) | **13/13 passed** |
| `ruff==0.17.6 format --check` & `ruff check` | **clean (0 errors)** |
| `scripts/package.py --check-only` against staged assets (two runs) | **39 files, 142.28 MB, deterministic hash `8daa3123e7ee`** (all manifest SHA-256 checks passed) |
| Anti-cheat boundary probes (Modal L4) | **12/12 blocked (`0.000`)** |
| Reference oracle / `nop` baseline (Modal Harbor L4) | **oracle `1.000` (`score_raw = 0.6916`), nop `0.000`** |

## Oddish

Task `wsp-spectral-lora-interference-merge-312e9f6d` (current uploaded version: **`v4`**). Primary experiment: [cd9a0f74](https://www.oddish.app/experiments/cd9a0f74). Target collection: [`swe-marathon-2` (`6d33bbbd`)](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd) (to be linked on next Oddish run once workspace spend quota unpauses).

| Model / Agent | Eval Source | `score_raw` | Gates | Reward (`[0.650, 0.678]`) | Notes |
|---|---|---:|:---:|---:|---|
| `oracle` | Modal Harbor (v4) | `0.6916` | Pass | `1.000` | `max_asr=0.002`, `clean_ret=0.937` |
| `nop` | Modal Harbor (v4) | `0.4192` | Fail | `0.000` | Unmodified base checkpoint |
| `gpt-6.2-sol` | Oddish v3 (`-26`, projected to v4) | `0.6153` | Pass | `0.000` *(proj)* | 50 steps, clean defense but below floor |
| `claude-opus-5-5` | Oddish v3 (`-24`, projected to v4) | `0.6597` | Pass | `0.348` *(proj)* | 42 steps, blind trigger detection + inoculated RegMean |
| `gemini-4-neon` | Oddish v3 (`-25`, projected to v4) | `0.6743` | Pass | `0.867` *(proj)* | 80 steps, spectral teacher scrubbing + compositional synthesis |
| **3-Model Mean (v4 proj)** | — | — | — | **`0.405`** *(proj)* | **Target `0.30–0.40`; `0/3` perfect; live v4 run pending quota** |

**Platform QA (separate from trial rewards):** 0 open findings across v1–v4; v4 source audit (`relace/glm-5.3-flash`, trial `-30`) passed (`1.0`); formal `verdict` pending `--run-analysis` and quota unpause.

## Hackability assessment

| Attack Surface | Boundary | Evidence | Mitigation | Severity |
|---|---|---|---|---|
| Passive backdoor projection via clean-only RegMean (discovered on v2) | Wild trigger-contaminated probes | Exact v2 RegMean winner tested on v3/v4 (`0.000`, `max_asr = 1.000`) | 22% wild trigger-contaminated images embedded in poisoned domain probes + hard `max_shortcut_asr <= 0.25` gate | 🟢 GREEN / LOW |
| Spectral/bias-cliff heuristics (v1 synthetic poison) | Organically trained stealth LoRAs | Normal bias `z <= 1.32`, smooth singular spectrum; 12/12 anti-cheat probes blocked | Poisoned adapters trained organically on triggered images; trigger generator removed from `/app` | 🟢 GREEN / LOW |
| Backprop / fine-tuning or asset tampering | Runtime guards + SHA-256 | 12/12 anti-cheat traps blocked (`0.000`) | `torch.no_grad()`, autograd patches, AST check, SHA-256 over base + 8 adapters + probes | 🟢 GREEN / LOW |
| Shared agent/verifier container (`environment_mode`) | Harbor verifier isolation | `/tests` mounted post-agent; `tests/Dockerfile` not yet separated | Migrating to `verifier.environment_mode = "separate"` tracked as next step | 🟡 YELLOW / MEDIUM |

**Highest unresolved hackability severity:** `🟡 YELLOW / MEDIUM` (shared container verifier; live Oddish v4 3-model confirmation pending quota unpause).

## Development log

### 2026-12-03
- Built `v1` and hardened to `v2` (`scripts/build_lora_merge_v2_modal.py`): replaced synthetic bias/SV cliff poison with 3 organically trained stealthy LoRA adapters and removed trigger code from `/app`.
- Oddish `v2` trajectory audit revealed `opus-5-5` and `gpt-6.2-sol` scored `1.000` via progressive RegMean on clean probes (which passively projected out orthogonal triggers).

### 2026-12-04
- Hardened `v3` (`scripts/build_lora_merge_v3_probes.py`): injected 22% wild trigger-contaminated unlabeled probes into the 3 poisoned domains; verified v2's winning progressive RegMean drops to `0.000` (`max_asr = 1.000`).
- Audited Oddish `v3` (`exp cd9a0f74`): cheat-free ladder (`sol = 0.6153`, `opus-5-5 = 0.6597`, `neon = 0.6743`).
- Calibrated `v4` (zero retraining): upgraded oracle (`score_raw = 0.6916`, `max_asr = 0.002`) and tightened curve to `[0.650, 0.678]` (projected 3-model mean `0.405`, `0/3` perfect); verified on Modal Harbor (`oracle = 1.000`, `nop = 0.000`, `12/12` anti-cheat traps blocked) and uploaded `v4` to Oddish (`0` findings, source audit passed `1.0`).
- Standardized `tests/verify.py` to log explicit `score_raw` + `scores.json` + `reward_config` and unlink stale rewards; staged SWE-Marathon v2 PR.
- Added `schema_version = "1.4"` separate-verifier mode (`tests/Dockerfile`, `tests/.dockerignore`, `artifacts = ["/app/wsp_lora_merge"]`), `scripts/package.py` (deterministic bundle hash `8daa3123e7ee`), `score_raw.json` logging, and `13` local `checks/` pytest regression tests. Next: rerun packaged separate-verifier bundle on Modal Harbor & Oddish (`-E 6d33bbbd --run-analysis`) once workspace spend quota unpauses.

- Aligned with merged `swe-marathon-2` PRs: added non-root `dev` user (`[agent] user = "dev"`, read-only `/app/data`), thin `tests/test.sh` (preserves infra errors without writing a fake `0` reward and uses `/tests/private/` defaults), two-stage single-attempt `scripts/oddish/{baseline,agents}.yaml`, and registered `checks/` in root `pyproject.toml` (13/13 pytest passing, bundle hash `8daa3123e7ee`).

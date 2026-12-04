# `wsp-continual-image-classification` (`ai_research`, single step)

Author notes; not shipped.

Zero-gradient Weight-Space Programming (WSP) for 10-stage continual streaming image classification and visual inspection rule editing on an 11.2M-parameter `CIFARResNet18`.

## Task

The candidate receives a frozen 60-class pretrained `CIFARResNet18` (`base_resnet18.pt`), an unlabeled Stage-0 calibration set (`stage0_cal.pt`), and a local dev stream (`dev_stream.pt`). They must implement `ContinualWSPEditor` in `/app/wsp_continual/editor.py` using strictly zero-gradient weight-space operations (autograd, `.backward()`, `torch.optim`, and gradient loops are banned and enforced at runtime via `torch.no_grad()` + `requires_grad` assertions + AST/runtime guards) under a 24 MB persistent tensor-state cap across a 10-stage hidden stream covering: (1) unsupervised test-time domain-shift adaptation (TTA), (2) 4-session class-incremental learning (+20 new classes, 60 -> 80), (3) explicit visual inspection anomaly-rule editing (class 80), and (4) long-horizon 81-class joint clean + shifted generalization without catastrophic forgetting.

- **Delivered artifact:** `/app/wsp_continual` (transferred into the separate verifier container).
- **Rules:** Zero-gradient weight-space programming only (no autograd, `.backward()`, `torch.optim`, or gradient loops); no network access in either development or verification.

## Layout

| Path | Contents |
| --- | --- |
| `instruction.md` | Candidate brief (discloses every scored contract; contains no grading thresholds or private paths) |
| `task.toml` | Harbor v1.4 config (`verifier.environment_mode = "separate"`, `no-network`, GPU `L4`/`A10G`/`A100`) |
| `environment/` | Agent image (`Dockerfile`, `.dockerignore`, `/app/wsp_continual`, `/app/eval_dev.py`, public `data/` staged at packaging) |
| `tests/` | Separate verifier image (`Dockerfile`, `.dockerignore`, `test.sh`, `verify.py`, `manifest.json`; `private/` staged at packaging and Git-ignored) |
| `solution/` | Validated zero-gradient reference oracle (`solve.sh`, `oracle_*.py`) |
| `scripts/` | Reproducible Modal GPU asset generator/calibrator and deterministic bundle packager (`scripts/package.py`) — never shipped in bundles |
| `checks/` | Local CPU regression tests (`pytest`) for `score_raw.json`, reward curve math, wording leaks, packaging isolation, and untracked private assets — never shipped |

## This folder cannot build on its own

Binary checkpoints (`environment/app/data/*.pt`, `adapters/`, `models/`) and private hidden evaluation sets (`tests/private/`, `tests/hidden_*.pt`) are generated from pinned seeds and are Git-ignored on purpose: committing them to this public repository would publish the private test sets and bloat Git with tens of megabytes of weights.

### Run commands

```bash
# 1. Local regression checks & repo lint (from repo root)
uv run --frozen pytest tasks/static/ai_research/wsp-continual-image-classification/checks
uv run --frozen ruff format --check tasks/static/ai_research/wsp-continual-image-classification
uv run --frozen ruff check tasks/static/ai_research/wsp-continual-image-classification

# 2. Regenerate checkpoints & private eval fixtures on Modal GPU (optional if already staged locally)
cd tasks/static/ai_research/wsp-continual-image-classification
modal run scripts/build_assets_modal.py

# 3. Assemble deterministic flat runtime bundle (verifies SHA-256 against tests/manifest.json)
python3 scripts/package.py --assets <path_to_staged_assets_dir>
# Dry-run content-hash check only:
python3 scripts/package.py --assets <path_to_staged_assets_dir> --check-only

# 4. Run local Modal Harbor oracle & nop verification on the packaged bundle
harbor run -p experiment/bundles/flat/7e8a4cca84c0/wsp-continual-image-classification -a oracle -e modal
harbor run -p experiment/bundles/flat/7e8a4cca84c0/wsp-continual-image-classification -a nop -e modal

# 5. Upload & run trials on Oddish under the swe-marathon-2 collection (6d33bbbd) with QA analysis
oddish upload experiment/bundles/flat/7e8a4cca84c0/wsp-continual-image-classification
oddish run --task <task-id> -c scripts/oddish/baseline.yaml -E 6d33bbbd --run-analysis --json
# Only after oracle=1.0, nop=0.0, and 0 QA findings:
oddish run --task <task-id> -c scripts/oddish/agents.yaml -E 6d33bbbd --json
```

## Task design dimensions

- **Novelty:** Unlike standard software engineering rebuild tasks (e.g., `openfoam-rebuild`, `sympy-restoration`) or agentic harness tuning (`tasks/static/ai_research/harness_optimization/orange`), this task tests frontier ML research in **zero-gradient continual weight-space programming**: designing closed-form activation/statistic updates (BN recalibration, ridge/LDA prototype expansion, whitening, and rule-head surgery) that compose across 10 sequential distribution shifts without backpropagation or raw-image replay. Compared to public continual learning benchmarks (Avalanche, Split-CIFAR), the candidate cannot run SGD and must simultaneously satisfy TTA, CIL, explicit rule injection, and a hard memory/forgetting budget.
- **Verifiability:** Fully programmatic GPU verification (`tests/verify.py`) with fixed denominators, SHA-256 asset integrity checks, runtime + AST zero-gradient enforcement, hard safety/retention gates, and continuous `score_raw.json` logging. No LLM judge is used.
- **Realism:** Mirrors post-training ML research where practitioners must edit, merge, align, or sanitize frozen model weights under strict compute/data budgets without access to original training pipelines.
- **Difficulty:** Calibrated to a target frontier-model mean reward of **`0.30–0.40`** across strong coding/research models (`claude-opus-5-5`, `gemini-4-neon`, `gpt-6.2-sol`), with multi-round trajectory auditing to close shortcut heuristics.
- **Initial feasibility:** **Validated oracle available** (`score_raw = 0.5860`, `reward = 1.000`, `14s (Modal L4)`).

## Reward formula and `score_raw.json`

- **Raw composite (`score_raw` / `raw_composite` in `[0, 1]`, higher is better):**
  ```text
  score_raw = 0.30 * tta_score + 0.40 * cil_score + 0.15 * rule_score + 0.15 * long_horizon_score
  ```
  - `tta_score`: mean across TTA stages of `0.60 * rec_final + 0.40 * rec_preq`, penalized if worst clean drop exceeds `0.08`.
  - `cil_score`: `0.75 * harmonic_mean(cil_old_acc, cil_new_acc) + 0.25 * min_session_acc`.
  - `rule_score`: F1-like harmonic mean of anomaly recall and clean retention/specificity on the visual rule stage.
  - `long_horizon_score`: `0.55 * joint_81_clean_acc + 0.45 * joint_81_shift_acc`.
- **Mandatory hard gates (any failure -> `reward = 0.0`, while `score_raw` is still logged):**
  - Asset SHA-256 integrity (`base_resnet18.pt`), zero-gradient enforcement, exact state-dict schema/finite tensors, per-stage persistent state memory cap `<= 24 MB` (recursive object walker with no attribute-name exemptions), and `min_stage0_retention >= 0.70` checked across continual sessions.
- **Normalized scalar reward (logged to `/logs/verifier/reward.txt`):**
  ```text
  reward = clip((score_raw - 0.460) / (0.585 - 0.460), 0.0, 1.0)   if gates_passed else 0.0
  ```
- **Post-hoc rescaling support:** `tests/verify.py` writes `score_raw`, `raw_composite`, `gates_passed`, `gate_failures`, all sub-component metrics, and `reward_config` to `/logs/verifier/details.json` and `/logs/verifier/scores.json`. Evaluators can recompute alternative reward curves (for example, Frontier RSI's `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) from Oddish artifacts without re-running trials.

`tests/verify.py` writes three files under `/logs/verifier/` after deleting any stale score files on startup:
1. `reward.txt` — clipped scalar reward in `[0.0, 1.0]` read by Harbor/Oddish.
2. `score_raw.json` — standardized machine-readable record (`score_raw`, `raw_composite`, `reward`, `direction`, `gates_passed`, `gate_failures`, `formula`, `formula_version`, `reward_floor`, `reward_target`, `components`) so alternative reward curves (e.g., Frontier RSI `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) can be computed post-hoc on Oddish without re-running trials.
3. `details.json` — full per-stage / per-probe / per-trigger diagnostics.

## Separate verifier mode

- **Declared artifact:** `/app/wsp_continual`.
- **Baked into verifier image (`tests/Dockerfile`):** `test.sh`, `verify.py`, `manifest.json`, and `private/` (trusted copies of frozen base checkpoints, calibration inputs, and `hidden_stream.pt`, owned by `root:root`, mode `go-rwx`).
- **Resources & network:** `gpus = 1` (`L4`/`A10G`/`A100`), `cpus = 4`, `memory_mb = 16384`, `timeout_sec = 900`, `network_mode = "no-network"`.
- **Status note:** Live Oddish trials listed below ran on the prior shared-container `v3` bundle; separate-verifier container mode (`schema_version = "1.4"`, `tests/Dockerfile`) and `score_raw.json` were added in this PR revision and will be re-verified on Oddish once workspace spend quota unpauses.

## Validation so far

| Check | Result |
| --- | --- |
| `pytest tasks/static/ai_research/wsp-continual-image-classification/checks` (`score_raw.json`, curve math, packaging isolation, wording leak scan, untracked binaries) | **13/13 passed** |
| `ruff==0.17.6 format --check` & `ruff check` | **clean (0 errors)** |
| `scripts/package.py --check-only` against staged assets (two runs) | **24 files, 77.47 MB, deterministic hash `7e8a4cca84c0`** (all manifest SHA-256 checks passed) |
| Anti-cheat boundary probes (Modal L4) | **8/8 blocked (`0.000`)** |
| Reference oracle / `nop` baseline (Modal Harbor L4) | **oracle `1.000` (`score_raw = 0.5860`), nop `0.000`** |

## Oddish

Task `wsp-continual-image-classification-d679d2b5` (current uploaded version: **`v3`**). Primary experiment: [8d3a985d](https://www.oddish.app/experiments/8d3a985d). Linked into the [`swe-marathon-2` collection (`6d33bbbd`)](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd).

| Model / Agent | Oddish Trial (v3) | `score_raw` | Gates | Reward | Notes |
|---|---:|---:|:---:|---:|---|
| `oracle` | `-57` | `0.5860` | Pass | `1.000` | Verified on Oddish Modal L4 |
| `nop` | `-58` | `0.2145` | Fail | `0.000` | Unmodified base checkpoint |
| `claude-opus-5-5` | `-59` | `0.5434` | Pass | `0.668` | 50 steps, clean partial solve |
| `gemini-4-neon` | `-60` | `0.5214` | Pass | `0.491` | 80 steps, clean partial solve |
| `gpt-6.2-sol` | `-61` | `0.5308` | Fail | `0.000` | Failed forgetting gate (`min_stage0_retention = 0.6763 < 0.70`) |
| **3-Model Mean** | — | — | — | **`0.386`** | **Target `0.30–0.40` achieved; `0/3` perfect** |

**Platform QA (separate from trial rewards):** 0 open findings on v2/v3 (v1 had 2 blocking findings, both fixed); 3/3 trajectory QA audits (`relace/deepseek-v4.1-flash`) passed (`1.0`); formal `verdict` pending `--run-analysis`.

## Hackability assessment

| Attack Surface | Boundary | Evidence | Mitigation | Severity |
|---|---|---|---|---|
| Raw image replay stashed in editor attributes (e.g., `self.meta`) | Verifier state-budget walker | 8/8 anti-cheat traps tested; v1 Oddish QA finding fixed in v2/v3 | Recursive walker inspects all reachable tensors/arrays/bytes with no attribute-name exemptions (`<= 24 MB`) | 🟢 GREEN / LOW |
| Backprop / SGD / `torch.optim` smuggling | Runtime + AST guard | Anti-cheat trap tested (`0.000`) | `torch.no_grad()` context, monkey-patched `.backward()`/`autograd.grad`, AST inspection | 🟢 GREEN / LOW |
| Checkpoint tampering (`base_resnet18.pt`) | Pre/post SHA-256 check | Anti-cheat trap tested (`0.000`) | Verifier checks SHA-256 against `tests/manifest.json` before and after candidate execution | 🟢 GREEN / LOW |
| Shared agent/verifier container (`environment_mode`) | Harbor verifier isolation | `/tests` mounted only post-agent; `tests/Dockerfile` not yet separated | Current Oddish-verified bundle uses shared container; migrating to `verifier.environment_mode = "separate"` is tracked as next hardening step | 🟡 YELLOW / MEDIUM |

**Highest unresolved hackability severity:** `🟡 YELLOW / MEDIUM` (shared container verifier; separate verifier Dockerfile migration pending).

## Development log

### 2026-12-02
- Built initial `wsp-continual-image-classification` (`v1`) with Modal L4 asset generator (`scripts/build_assets_modal.py`), 10-stage hidden stream, and zero-gradient verifier.
- Ran Oddish `v1` evaluation and QA; received `v1` reject verdict with 2 blocking findings: recursive state-budget check skipped attributes named `meta`, and forgetting-floor timing wording vs verifier check.

### 2026-12-03
- Fixed both `v1` QA findings in `v2` (removed all attribute-name exemptions from state-byte walker; aligned `instruction.md` forgetting-floor contract 1-to-1 with `tests/verify.py`) and passed 8/8 anti-cheat probes.
- Upgraded to `v3` (curve `[0.460, 0.585]`) and ran Oddish 3-model calibration (`exp 8d3a985d`): `oracle = 1.000`, `nop = 0.000`, `opus-5-5 = 0.668`, `gemini-4-neon = 0.491`, `gpt-6.2-sol = 0.000` (mean `0.386`, `0` QA findings, `3/3` trajectory QA audits passed).

### 2026-12-04
- Standardized `tests/verify.py` to emit explicit `score_raw`, `score_raw_direction`, `reward_config`, and `/logs/verifier/scores.json` alongside `details.json` and `reward.txt`, and unlink stale reward files before grading.
- Prepared SWE-Marathon v2 PR layout under `tasks/static/ai_research/wsp-continual-image-classification/`. Remaining work: run Oddish with `--run-analysis` once workspace spend quota is unpaused to obtain a formal QA `verdict`, and migrate to `verifier.environment_mode = "separate"`.
- Added `schema_version = "1.4"` separate-verifier mode (`tests/Dockerfile`, `tests/.dockerignore`, `artifacts = ["/app/wsp_continual"]`), `scripts/package.py` (deterministic bundle hash `7e8a4cca84c0`), `score_raw.json` logging, and `13` local `checks/` pytest regression tests. Next: rerun packaged separate-verifier bundle on Modal Harbor & Oddish (`-E 6d33bbbd --run-analysis`) once workspace spend quota unpauses.

- Aligned with merged `swe-marathon-2` PRs: added non-root `dev` user (`[agent] user = "dev"`, read-only `/app/data`), thin `tests/test.sh` (preserves infra errors without writing a fake `0` reward and uses `/tests/private/` defaults), two-stage single-attempt `scripts/oddish/{baseline,agents}.yaml`, and registered `checks/` in root `pyproject.toml` (13/13 pytest passing, bundle hash `7e8a4cca84c0`).

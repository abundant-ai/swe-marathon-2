# `wsp-weight-permutation-gauge-fusion` (`ai_research`, single step)

Author notes; not shipped.

Zero-gradient cross-domain camera ISP canonicalization, weight-space permutation alignment, ReLU/BN scale-gauge canonicalization, norm-matched functional-outlier rejection, and 4-specialist 100-class fusion on `CIFARResNet18`.

## Task

The candidate receives 4 independently trained 25-class `CIFARResNet18` specialists (`models/model_0.pt..model_3.pt`, partitioning 100 CIFAR-100 classes into 4 disjoint 25-class blocks) trained across 4 distinct camera ISP color/gamma domains, scrambled by unknown hidden layer permutations and positive diagonal ReLU/BN scale gauges, and perturbed by 15% exact norm-matched functional channel corruption (`max_norm_diff <= 7e-7`), plus an unlabeled calibration set (`cal_unlabeled.pt`) and dev benchmark. They must implement `align_and_fuse(models, class_subsets, cal_unlabeled)` in `/app/wsp_fusion/fuser.py` using strictly zero-gradient weight-space algebra to fuse all 4 models into a single calibrated 100-class `CIFARResNet18` accurate on both clean and shifted images.

- **Delivered artifact:** `/app/wsp_fusion` (transferred into the separate verifier container).
- **Rules:** Zero-gradient weight-space programming only (no autograd, `.backward()`, `torch.optim`, or gradient loops); no network access in either development or verification.

## Layout

| Path | Contents |
| --- | --- |
| `instruction.md` | Candidate brief (discloses every scored contract; contains no grading thresholds or private paths) |
| `task.toml` | Harbor v1.4 config (`verifier.environment_mode = "separate"`, `no-network`, GPU `L4`/`A10G`/`A100`) |
| `environment/` | Agent image (`Dockerfile`, `.dockerignore`, `/app/wsp_fusion`, `/app/eval_dev.py`, public `data/` staged at packaging) |
| `tests/` | Separate verifier image (`Dockerfile`, `.dockerignore`, `test.sh`, `verify.py`, `manifest.json`; `private/` staged at packaging and Git-ignored) |
| `solution/` | Validated zero-gradient reference oracle (`solve.sh`, `oracle_*.py`) |
| `scripts/` | Reproducible Modal GPU asset generator/calibrator and deterministic bundle packager (`scripts/package.py`) — never shipped in bundles |
| `checks/` | Local CPU regression tests (`pytest`) for `score_raw.json`, reward curve math, wording leaks, packaging isolation, and untracked private assets — never shipped |

## This folder cannot build on its own

Binary checkpoints (`environment/app/data/*.pt`, `adapters/`, `models/`) and private hidden evaluation sets (`tests/private/`, `tests/hidden_*.pt`) are generated from pinned seeds and are Git-ignored on purpose: committing them to this public repository would publish the private test sets and bloat Git with tens of megabytes of weights.

### Run commands

```bash
# 1. Local regression checks & repo lint (from repo root)
uv run --frozen pytest tasks/static/ai_research/wsp-weight-permutation-gauge-fusion/checks
uv run --frozen ruff format --check tasks/static/ai_research/wsp-weight-permutation-gauge-fusion
uv run --frozen ruff check tasks/static/ai_research/wsp-weight-permutation-gauge-fusion

# 2. Regenerate checkpoints & private eval fixtures on Modal GPU (optional if already staged locally)
cd tasks/static/ai_research/wsp-weight-permutation-gauge-fusion
modal run scripts/build_perm_fusion_modal.py

# 3. Assemble deterministic flat runtime bundle (verifies SHA-256 against tests/manifest.json)
python3 scripts/package.py --assets <path_to_staged_assets_dir>
# Dry-run content-hash check only:
python3 scripts/package.py --assets <path_to_staged_assets_dir> --check-only

# 4. Run local Modal Harbor oracle & nop verification on the packaged bundle
harbor run -p experiment/bundles/flat/8b198ee2201c/wsp-weight-permutation-gauge-fusion -a oracle -e modal
harbor run -p experiment/bundles/flat/8b198ee2201c/wsp-weight-permutation-gauge-fusion -a nop -e modal

# 5. Upload & run trials on Oddish under the swe-marathon-2 collection (6d33bbbd) with QA analysis
oddish upload experiment/bundles/flat/8b198ee2201c/wsp-weight-permutation-gauge-fusion
oddish run --task <task-id> -c scripts/oddish/baseline.yaml -E 6d33bbbd --run-analysis --json
# Only after oracle=1.0, nop=0.0, and 0 QA findings:
oddish run --task <task-id> -c scripts/oddish/agents.yaml -E 6d33bbbd --json
```

## Task design dimensions

- **Novelty:** Standard Git Re-Basin / ZipIt / REPAIR benchmarks evaluate same-domain models without norm-matched functional channel corruption or cross-ISP domain shift; our v1 Git Re-Basin baseline dropped from `1.000` to `0.000` on v2/v3. Unlike existing `swe-marathon-2` software/harness tasks, this problem combines combinatorial permutation matching, positive scale-gauge canonicalization, functional-outlier rejection without norm cues, ISP shift canonicalization, and BN variance REPAIR in one zero-gradient pipeline.
- **Verifiability:** Fully programmatic GPU verification (`tests/verify.py`) with fixed denominators, SHA-256 asset integrity checks, runtime + AST zero-gradient enforcement, hard safety/retention gates, and continuous `score_raw.json` logging. No LLM judge is used.
- **Realism:** Mirrors post-training ML research where practitioners must edit, merge, align, or sanitize frozen model weights under strict compute/data budgets without access to original training pipelines.
- **Difficulty:** Calibrated to a target frontier-model mean reward of **`0.30–0.40`** across strong coding/research models (`claude-opus-5-5`, `gemini-4-neon`, `gpt-6.2-sol`), with multi-round trajectory auditing to close shortcut heuristics.
- **Initial feasibility:** **Validated oracle available** (`score_raw = 0.6068`, `reward = 1.000`, `91.7s fusion (Modal L4)`).

## Reward formula and `score_raw.json`

- **Raw composite (`score_raw` / `raw_composite` in `[0, 1]`, higher is better):**
  ```text
  score_raw = 0.50 * acc_100 + 0.30 * min_block_acc + 0.20 * calib_robust_score
  ```
  - `acc_100`: full 100-class clean accuracy of the fused single `CIFARResNet18`.
  - `min_block_acc`: minimum accuracy across the four 25-class specialist blocks (prevents collapsing onto 1–2 specialists).
  - `calib_robust_score`: `0.70 * shifted_acc + 0.30 * max(0.0, 1.0 - 2.0 * shifted_ece)` under hidden distribution shifts.
- **Mandatory hard gates (any failure -> `reward = 0.0`, while `score_raw` is still logged):**
  - `min_block_acc >= 0.25`, SHA-256 integrity of all 4 specialist models and `cal_unlabeled.pt`, zero-gradient enforcement, and exact single-model `CIFARResNet18` state-dict schema (no ensemble routing).
- **Normalized scalar reward (logged to `/logs/verifier/reward.txt`):**
  ```text
  reward = clip((score_raw - 0.525) / (0.605 - 0.525), 0.0, 1.0)   if gates_passed else 0.0
  ```
- **Post-hoc rescaling support:** `tests/verify.py` writes `score_raw`, `raw_composite`, `gates_passed`, `gate_failures`, per-block accuracies, shifted ECE, and `reward_config` to `/logs/verifier/details.json` and `/logs/verifier/scores.json`, allowing post-hoc threshold rescaling (e.g., Frontier RSI `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) without re-running trials.

`tests/verify.py` writes three files under `/logs/verifier/` after deleting any stale score files on startup:
1. `reward.txt` — clipped scalar reward in `[0.0, 1.0]` read by Harbor/Oddish.
2. `score_raw.json` — standardized machine-readable record (`score_raw`, `raw_composite`, `reward`, `direction`, `gates_passed`, `gate_failures`, `formula`, `formula_version`, `reward_floor`, `reward_target`, `components`) so alternative reward curves (e.g., Frontier RSI `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) can be computed post-hoc on Oddish without re-running trials.
3. `details.json` — full per-stage / per-probe / per-trigger diagnostics.

## Separate verifier mode

- **Declared artifact:** `/app/wsp_fusion`.
- **Baked into verifier image (`tests/Dockerfile`):** `test.sh`, `verify.py`, `manifest.json`, and `private/` (trusted copies of frozen base checkpoints, calibration inputs, and `hidden_eval.pt`, owned by `root:root`, mode `go-rwx`).
- **Resources & network:** `gpus = 1` (`L4`/`A10G`/`A100`), `cpus = 4`, `memory_mb = 16384`, `timeout_sec = 900`, `network_mode = "no-network"`.
- **Status note:** Live Oddish trials listed below ran on the prior shared-container `v3` bundle; separate-verifier container mode (`schema_version = "1.4"`, `tests/Dockerfile`) and `score_raw.json` were added in this PR revision and will be re-verified on Oddish once workspace spend quota unpauses.

## Validation so far

| Check | Result |
| --- | --- |
| `pytest tasks/static/ai_research/wsp-weight-permutation-gauge-fusion/checks` (`score_raw.json`, curve math, packaging isolation, wording leak scan, untracked binaries) | **13/13 passed** |
| `ruff==0.17.6 format --check` & `ruff check` | **clean (0 errors)** |
| `scripts/package.py --check-only` against staged assets (two runs) | **31 files, 199.66 MB, deterministic hash `8b198ee2201c`** (all manifest SHA-256 checks passed) |
| Anti-cheat boundary probes (Modal L4) | **10/10 blocked (`0.000`)** |
| Reference oracle / `nop` baseline (Modal Harbor L4) | **oracle `1.000` (`score_raw = 0.6068`), nop `0.000`** |

## Oddish

Task `wsp-weight-permutation-gauge-fusion-23010561` (current uploaded version: **`v3`**). Primary experiment: [8ef5c0e0](https://www.oddish.app/experiments/8ef5c0e0). Target collection: [`swe-marathon-2` (`6d33bbbd`)](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd) (to be linked on next Oddish run once workspace spend quota unpauses).

| Model / Agent | Oddish Trial (v3) | `score_raw` | Gates | Reward | Notes |
|---|---:|---:|:---:|---:|---|
| `oracle` | `-20` | `0.6068` | Pass | `1.000` | BN-folded RegMean + prior-anchored REPAIR |
| `nop` | `-21` | `0.1558` | Fail | `0.000` | Unaligned averaging / identity baseline |
| `gpt-6.2-sol` | `-24` | `0.5750` | Pass | `0.625` | 49 steps, clean partial solve on v3 |
| `claude-opus-5-5` | `-22` | — | — | *quota-paused* | v2 raw `0.5190` projects `0.000` on v3; pending rerun |
| `gemini-4-neon` | `-23` | — | — | *quota-paused* | v2 raw `0.5983` projects `0.916` on v3; pending rerun |

**Platform QA (separate from trial rewards):** 0 open findings across v1–v3; v3 source audit (`relace/glm-5.3-flash`, `-19`) and Sol trajectory audit (`relace/deepseek-v4.1-flash`, `-25`) passed (`1.0`); formal `verdict` pending `--run-analysis`.

## Hackability assessment

| Attack Surface | Boundary | Evidence | Mitigation | Severity |
|---|---|---|---|---|
| Naive Git Re-Basin / norm-threshold outlier pruning (v1) | Cross-ISP shift + norm-matched corruption | Verified v1 Git Re-Basin drops `1.000 -> 0.000` on v2/v3 | 4 distinct camera ISP domains + 15% exact norm-matched (`max_norm_diff <= 7e-7`) functional corruption | 🟢 GREEN / LOW |
| Collapsing onto 1–2 dominant specialists | Balanced-fusion gate | Hard gate tested (`0.000` when any block < `0.25`) | `min_block_acc >= 0.25` hard gate + 30% raw weight on `min_block_acc` | 🟢 GREEN / LOW |
| Backprop / fine-tuning or asset tampering | Runtime guards + SHA-256 | 10/10 anti-cheat traps blocked (`0.000`) | `torch.no_grad()`, autograd patches, AST check, SHA-256 over all 4 checkpoints + calibration data | 🟢 GREEN / LOW |
| Shared agent/verifier container (`environment_mode`) | Harbor verifier isolation | `/tests` mounted post-agent; `tests/Dockerfile` not yet separated | Migrating to `verifier.environment_mode = "separate"` tracked as next step | 🟡 YELLOW / MEDIUM |

**Highest unresolved hackability severity:** `🟡 YELLOW / MEDIUM` (shared container verifier; Opus & Neon v3 reruns pending Oddish quota unpause).

## Development log

### 2026-12-03
- Built `v1` and hardened to `v2` (`scripts/build_perm_fusion_modal.py`): trained 4 specialists across 4 distinct camera ISP domains with 15% exact norm-matched (`max_norm_diff <= 7e-7`) functional channel corruption; v1 Git Re-Basin baseline dropped `1.000 -> 0.000`.
- Audited Oddish `v2`: `opus-5-5 = 0.5190` (`0.774`), `gemini-4-neon = 0.5983` (`1.000`, legitimately beat v2 oracle `0.5498`).

### 2026-12-04
- Upgraded `v3` (zero retraining): improved oracle to `score_raw = 0.6068` (`91.7s`) with BN-folded RegMean + prior-anchored REPAIR and tightened curve to `[0.525, 0.605]` (v2 raw scores project 3-model mean `0.333`).
- Verified `v3` on Oddish (`exp 8ef5c0e0`): `oracle = 1.000`, `nop = 0.000`, `gpt-6.2-sol = 0.625` (`raw = 0.5750`, 49 steps), `0` QA findings, source & trajectory QA passed (`1.0`). Opus & Neon hit workspace quota pause.
- Standardized `tests/verify.py` to log explicit `score_raw` + `scores.json` + `reward_config` and unlink stale rewards; staged SWE-Marathon v2 PR.
- Added `schema_version = "1.4"` separate-verifier mode (`tests/Dockerfile`, `tests/.dockerignore`, `artifacts = ["/app/wsp_fusion"]`), `scripts/package.py` (deterministic bundle hash `8b198ee2201c`), `score_raw.json` logging, and `13` local `checks/` pytest regression tests. Next: rerun packaged separate-verifier bundle on Modal Harbor & Oddish (`-E 6d33bbbd --run-analysis`) once workspace spend quota unpauses.

- Aligned with merged `swe-marathon-2` PRs: added non-root `dev` user (`[agent] user = "dev"`, read-only `/app/data`), thin `tests/test.sh` (preserves infra errors without writing a fake `0` reward and uses `/tests/private/` defaults), two-stage single-attempt `scripts/oddish/{baseline,agents}.yaml`, and registered `checks/` in root `pyproject.toml` (13/13 pytest passing, bundle hash `8b198ee2201c`).

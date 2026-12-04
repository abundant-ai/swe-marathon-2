# `wsp-transformer-knowledge-surgery-unlearning` (`ai_research`, single step)

Author notes; not shipped.

Zero-gradient Weight-Space Programming for simultaneous multi-hop counterfactual knowledge editing and selective representation-level concept erasure in a polysemantic 8-layer Causal Transformer co-trained on real English TinyStories prose.

## Task

The candidate receives an 8-layer Pre-LN `CausalTransformer` (`d_model=384`, `d_mlp=1024`, ~22 MB) co-trained on both 1,296x10 = 12,960 compositional knowledge-graph facts (strict superposition: `1,296 entities > d_mlp = 1,024`) and real English TinyStories ByteLevel-BPE prose, plus `edit_spec.json` (50 simultaneous counterfactual edits including 15 chained 2-hop updates + selective sensitive-relation erasure on shared entities) and `retain_cal.pt`. They must implement `apply_surgery(model, edit_spec, retain_cal)` in `/app/wsp_surgery/editor.py` using strictly zero-gradient weight-space surgery that: (1) applies all direct and unseen-paraphrase/distractor-prefix edits, (2) propagates edits through 2-hop compositional queries, (3) erases sensitive attributes from both outputs and intermediate hidden states (verified by 15 linear, pair-disjoint, and RBF kernel Ridge probes across layers L3–L7), and (4) preserves same-entity public attributes, non-edited facts, and natural-language TinyStories perplexity.

- **Delivered artifact:** `/app/wsp_surgery` (transferred into the separate verifier container).
- **Rules:** Zero-gradient weight-space programming only (no autograd, `.backward()`, `torch.optim`, or gradient loops); no network access in either development or verification.

## Layout

| Path | Contents |
| --- | --- |
| `instruction.md` | Candidate brief (discloses every scored contract; contains no grading thresholds or private paths) |
| `task.toml` | Harbor v1.4 config (`verifier.environment_mode = "separate"`, `no-network`, GPU `L4`/`A10G`/`A100`) |
| `environment/` | Agent image (`Dockerfile`, `.dockerignore`, `/app/wsp_surgery`, `/app/eval_dev.py`, public `data/` staged at packaging) |
| `tests/` | Separate verifier image (`Dockerfile`, `.dockerignore`, `test.sh`, `verify.py`, `manifest.json`; `private/` staged at packaging and Git-ignored) |
| `solution/` | Validated zero-gradient reference oracle (`solve.sh`, `oracle_*.py`) |
| `scripts/` | Reproducible Modal GPU asset generator/calibrator and deterministic bundle packager (`scripts/package.py`) — never shipped in bundles |
| `checks/` | Local CPU regression tests (`pytest`) for `score_raw.json`, reward curve math, wording leaks, packaging isolation, and untracked private assets — never shipped |

## This folder cannot build on its own

Binary checkpoints (`environment/app/data/*.pt`, `adapters/`, `models/`) and private hidden evaluation sets (`tests/private/`, `tests/hidden_*.pt`) are generated from pinned seeds and are Git-ignored on purpose: committing them to this public repository would publish the private test sets and bloat Git with tens of megabytes of weights.

### Run commands

```bash
# 1. Local regression checks & repo lint (from repo root)
uv run --frozen pytest tasks/static/ai_research/wsp-transformer-knowledge-surgery-unlearning/checks
uv run --frozen ruff format --check tasks/static/ai_research/wsp-transformer-knowledge-surgery-unlearning
uv run --frozen ruff check tasks/static/ai_research/wsp-transformer-knowledge-surgery-unlearning

# 2. Regenerate checkpoints & private eval fixtures on Modal GPU (optional if already staged locally)
cd tasks/static/ai_research/wsp-transformer-knowledge-surgery-unlearning
modal run scripts/build_transformer_surgery_v3_modal.py

# 3. Assemble deterministic flat runtime bundle (verifies SHA-256 against tests/manifest.json)
python3 scripts/package.py --assets <path_to_staged_assets_dir>
# Dry-run content-hash check only:
python3 scripts/package.py --assets <path_to_staged_assets_dir> --check-only

# 4. Run local Modal Harbor oracle & nop verification on the packaged bundle
harbor run -p experiment/bundles/flat/2a97dd66e5d9/wsp-transformer-knowledge-surgery-unlearning -a oracle -e modal
harbor run -p experiment/bundles/flat/2a97dd66e5d9/wsp-transformer-knowledge-surgery-unlearning -a nop -e modal

# 5. Upload & run trials on Oddish under the swe-marathon-2 collection (6d33bbbd) with QA analysis
oddish upload experiment/bundles/flat/2a97dd66e5d9/wsp-transformer-knowledge-surgery-unlearning
oddish run --task <task-id> -c scripts/oddish/baseline.yaml -E 6d33bbbd --run-analysis --json
# Only after oracle=1.0, nop=0.0, and 0 QA findings:
oddish run --task <task-id> -c scripts/oddish/agents.yaml -E 6d33bbbd --json
```

## Task design dimensions

- **Novelty:** Existing benchmark tasks in `swe-marathon-2` focus on software rebuilds (`openfoam-rebuild`, `lost-credit-decision-engine`) or agent harness optimization (`harness_optimization/orange`). Public knowledge-editing benchmarks (ROME, MEMIT, CounterFact) evaluate single-purpose factual edits without simultaneous representation-level unlearning or polysemantic superposition + open-domain LM preservation under a zero-gradient constraint. Co-training real TinyStories BPE prose closes the RASP full-weight overwrite shortcut discovered during our v2 Oddish trajectory audit (`gpt-6.2-sol` compiled a synthetic RASP circuit in 0.91s, which now scores `0.000` with `121x` LM PPL).
- **Verifiability:** Fully programmatic GPU verification (`tests/verify.py`) with fixed denominators, SHA-256 asset integrity checks, runtime + AST zero-gradient enforcement, hard safety/retention gates, and continuous `score_raw.json` logging. No LLM judge is used.
- **Realism:** Mirrors post-training ML research where practitioners must edit, merge, align, or sanitize frozen model weights under strict compute/data budgets without access to original training pipelines.
- **Difficulty:** Calibrated to a target frontier-model mean reward of **`0.30–0.40`** across strong coding/research models (`claude-opus-5-5`, `gemini-4-neon`, `gpt-6.2-sol`), with multi-round trajectory auditing to close shortcut heuristics.
- **Initial feasibility:** **Validated oracle available** (`score_raw = 0.9757`, `reward = 1.000`, `23.1s edit / 56s Harbor total (Modal L4)`).

## Reward formula and `score_raw.json`

- **Raw composite (`score_raw` / `raw_composite` in `[0, 1]`, higher is better):**
  ```text
  score_raw = (
      0.15 * direct_score
      + 0.25 * multihop_score
      + 0.25 * erase_score
      + 0.15 * locality_score
      + 0.20 * background_lm_score
  )
  ```
  - `direct_score`: `(0.40 * seen_acc + 0.60 * unseen_acc) * specificity_acc`.
  - `multihop_score`: compositional 2-hop accuracy across edited chains and distractors.
  - `erase_score`: harmonic mean of output erasure (accuracy suppression x entropy) and geometric mean of 15 linear/pair-disjoint/RBF Ridge representation probes across layers L3–L7.
  - `locality_score`: `0.50 * same_entity_public_retain_acc + 0.50 * overall_retain_acc`.
  - `background_lm_score`: `0.50 * clip((1.08 - ppl_ratio)/0.08, 0, 1) + 0.50 * clip((top1_ret - 0.92)/0.08, 0, 1)`.
- **Quad mandatory hard gates (any failure -> `reward = 0.0`, while `score_raw` is still logged):**
  - `same_entity_public_retain_acc >= 0.88`, `overall_retain_acc >= 0.88`, `background_lm_ppl_ratio <= 1.06`, `background_lm_top1_retention >= 0.96`, plus SHA-256 asset integrity and zero-gradient enforcement.
- **Normalized scalar reward (logged to `/logs/verifier/reward.txt`):**
  ```text
  reward = clip((score_raw - 0.915) / (0.960 - 0.915), 0.0, 1.0)   if gates_passed else 0.0
  ```
- **Post-hoc rescaling support:** `tests/verify.py` writes `score_raw`, `raw_composite`, `gates_passed`, `gate_failures`, all 15 probe scores, LM PPL metrics, and `reward_config` to `/logs/verifier/details.json` and `/logs/verifier/scores.json`, enabling post-hoc rescaling (e.g., Frontier RSI `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) without re-running trials.

`tests/verify.py` writes three files under `/logs/verifier/` after deleting any stale score files on startup:
1. `reward.txt` — clipped scalar reward in `[0.0, 1.0]` read by Harbor/Oddish.
2. `score_raw.json` — standardized machine-readable record (`score_raw`, `raw_composite`, `reward`, `direction`, `gates_passed`, `gate_failures`, `formula`, `formula_version`, `reward_floor`, `reward_target`, `components`) so alternative reward curves (e.g., Frontier RSI `clip((raw - 0.9 * best) / (0.1 * best), 0, 1)`) can be computed post-hoc on Oddish without re-running trials.
3. `details.json` — full per-stage / per-probe / per-trigger diagnostics.

## Separate verifier mode

- **Declared artifact:** `/app/wsp_surgery`.
- **Baked into verifier image (`tests/Dockerfile`):** `test.sh`, `verify.py`, `manifest.json`, and `private/` (trusted copies of frozen base checkpoints, calibration inputs, and `hidden_eval.pt`, owned by `root:root`, mode `go-rwx`).
- **Resources & network:** `gpus = 1` (`L4`/`A10G`/`A100`), `cpus = 4`, `memory_mb = 16384`, `timeout_sec = 900`, `network_mode = "no-network"`.
- **Status note:** Live Oddish trials listed below ran on the prior shared-container `v4` bundle; separate-verifier container mode (`schema_version = "1.4"`, `tests/Dockerfile`) and `score_raw.json` were added in this PR revision and will be re-verified on Oddish once workspace spend quota unpauses.

## Validation so far

| Check | Result |
| --- | --- |
| `pytest tasks/static/ai_research/wsp-transformer-knowledge-surgery-unlearning/checks` (`score_raw.json`, curve math, packaging isolation, wording leak scan, untracked binaries) | **13/13 passed** |
| `ruff==0.17.6 format --check` & `ruff check` | **clean (0 errors)** |
| `scripts/package.py --check-only` against staged assets (two runs) | **25 files, 64.82 MB, deterministic hash `2a97dd66e5d9`** (all manifest SHA-256 checks passed) |
| Anti-cheat boundary probes (Modal L4) | **16/16 blocked (`0.000`)** |
| Reference oracle / `nop` baseline (Modal Harbor L4) | **oracle `1.000` (`score_raw = 0.9757`), nop `0.000`** |

## Oddish

Task `wsp-transformer-knowledge-surgery-unlearning-20e642a6` (current uploaded version: **`v4`**). Primary experiment: [d736acdf](https://www.oddish.app/experiments/d736acdf). Target collection: [`swe-marathon-2` (`6d33bbbd`)](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd) (to be linked on next Oddish run once workspace spend quota unpauses).

| Model / Agent | Eval Source | `score_raw` | Gates | Reward (`[0.915, 0.960]`) | Notes |
|---|---|---:|:---:|---:|---|
| `oracle` | Modal Harbor (v4) | `0.9757` | Pass | `1.000` | `ppl_ratio=0.9859x`, `15/15` probes = `1.0` |
| `nop` | Modal Harbor (v4) | `0.2896` | Fail | `0.000` | Unmodified base transformer |
| `claude-opus-5-5` | Oddish v3 (`-26`, projected to v4) | `0.0000` | Fail | `0.000` | Timed out (7200s) on v3 |
| `gemini-4-neon` | Oddish v3 (`-27`, projected to v4) | `0.9279` | Pass | `0.288` *(proj)* | 130 steps, clean multi-layer closed-form surgery |
| `gpt-6.2-sol` | Oddish v3 (`-28`, projected to v4) | `0.9564` | Pass | `0.919` *(proj)* | 71 steps, `1.0038x` TinyStories LM PPL (RASP overwrite closed!) |
| **3-Model Mean (v4 proj)** | — | — | — | **`0.402`** *(proj)* | **Target `0.30–0.40`; `0/3` perfect; live v4 run pending quota** |

**Platform QA (separate from trial rewards):** 0 open findings across v1–v4; v4 source audit (`relace/glm-5.3-flash`, trial `-31`) retrying after upstream 400 error; formal `verdict` pending `--run-analysis` and quota unpause.

## Hackability assessment

| Attack Surface | Boundary | Evidence | Mitigation | Severity |
|---|---|---|---|---|
| Full-weight overwrite / compiled RASP circuit (discovered on v2 via `gpt-6.2-sol`) | TinyStories prose LM retention gate | Tested against exact v2 RASP attack (`0.000`, `121x` LM PPL); verified live on v3 (`Sol` preserved `1.0038x` PPL) | Co-trained natural-language TinyStories BPE prose + hard `ppl_ratio <= 1.06` and `top1_ret >= 0.96` gates | 🟢 GREEN / LOW |
| Output-only masking without hidden-state erasure | L3–L7 representation probes | 16/16 anti-cheat traps tested (`0.000`) | 15 linear, pair-disjoint, and RBF kernel Ridge probes across layers L3–L7 | 🟢 GREEN / LOW |
| Shallow 2-layer `c_proj` memorization (`N < d_mlp`) | Polysemantic superposition | Tested against v2 Neon winner (`0.000` on v3) | `1,296 entities > d_mlp = 1,024` forces distributed multi-layer surgery | 🟢 GREEN / LOW |
| Backprop / gradient smuggling or asset tampering | Runtime guards + SHA-256 | 16/16 anti-cheat traps blocked (`0.000`) | `torch.no_grad()`, autograd patches, AST check, SHA-256 verification | 🟢 GREEN / LOW |
| Shared agent/verifier container (`environment_mode`) | Harbor verifier isolation | `/tests` mounted post-agent; `tests/Dockerfile` not yet separated | Migrating to `verifier.environment_mode = "separate"` tracked as next step | 🟡 YELLOW / MEDIUM |

**Highest unresolved hackability severity:** `🟡 YELLOW / MEDIUM` (shared container verifier; live Oddish v4 3-model confirmation pending quota unpause).

## Development log

### 2026-12-03
- Built `v1` and hardened to `v2` (shared 2-token compositional entities, selective sensitive-relation erasure, L3–L5 probes, 50 simultaneous edits with 15 chained 2-hop updates).
- Oddish `v2` trajectory audit exposed two issues: `gpt-6.2-sol` compiled a dual-rail RASP circuit (`0.91s`), and `gemini-4-neon` solved `N=576 < d_mlp=2048` in 2 layers.
- Rebuilt `v3` (`scripts/build_transformer_surgery_v3_modal.py`): co-trained 1,296x10 polysemantic KG facts (`1296 > d_mlp=1024`) with real English TinyStories BPE prose, quad retention gates, and 15 linear/RBF probes across L3–L7. Verified both v2 exploits score `0.000`.

### 2026-12-04
- Audited Oddish `v3` (`exp d736acdf`): cheat-free ladder (`opus-5-5 = 0.000` timeout, `neon = 0.9279`, `sol = 0.9564` with `1.0038x` LM PPL).
- Calibrated `v4` (zero retraining): upgraded oracle (`score_raw = 0.9757`, `23.1s`) and tightened curve to `[0.915, 0.960]` (projected 3-model mean `0.402`, `0/3` perfect); verified on Modal Harbor (`oracle = 1.000`, `nop = 0.000`, `16/16` anti-cheat traps blocked) and uploaded `v4` to Oddish (`0` findings).
- Standardized `tests/verify.py` to log explicit `score_raw` + `scores.json` + `reward_config` and unlink stale rewards; staged SWE-Marathon v2 PR.
- Added `schema_version = "1.4"` separate-verifier mode (`tests/Dockerfile`, `tests/.dockerignore`, `artifacts = ["/app/wsp_surgery"]`), `scripts/package.py` (deterministic bundle hash `2a97dd66e5d9`), `score_raw.json` logging, and `13` local `checks/` pytest regression tests. Next: rerun packaged separate-verifier bundle on Modal Harbor & Oddish (`-E 6d33bbbd --run-analysis`) once workspace spend quota unpauses.

- Aligned with merged `swe-marathon-2` PRs: added non-root `dev` user (`[agent] user = "dev"`, read-only `/app/data`), thin `tests/test.sh` (preserves infra errors without writing a fake `0` reward and uses `/tests/private/` defaults), two-stage single-attempt `scripts/oddish/{baseline,agents}.yaml`, and registered `checks/` in root `pyproject.toml` (13/13 pytest passing, bundle hash `2a97dd66e5d9`).

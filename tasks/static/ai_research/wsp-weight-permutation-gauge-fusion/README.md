# Weight-Space Permutation, Scale-Gauge & Outlier Model Fusion

Author-only; not part of the bundle or either image.

The agent implements a zero-gradient weight-space fuser (`align_and_fuse` in `/app/wsp_fusion/fuser.py`) that merges four 40-class `CIFARResNet18` specialists covering CIFAR-100 (`0..39`, `20..59`, `40..79`, `60..99`) into a single 100-class `CIFARResNet18`. Models 1–3 are trained under distinct unknown camera ISP color/gamma/defocus domains, scrambled by unknown coupled channel permutations and positive Conv-BN / ReLU-BN scale gauges, and perturbed by 15% exact norm-matched functional channel corruption (`max_norm_diff <= 7e-7`). The agent receives the four checkpoints, `metadata.json`, 1,200 unlabeled calibration images (`cal_unlabeled.pt`), a disjoint 2,000-image dev split (`dev_eval.pt`), and one GPU (`L4`/`A10G`/`A100`), fully offline (`no-network`).

`solution/solve.sh` installs `solution/oracle_fuser.py`, which runs strictly derivative-free camera recovery (coarse grid + bounded Powell conjugate-direction search, zero gradients or finite differences), closed-form `conv1`/`bn1` domain folding, exact algebraic ReLU/BN scale-gauge canonicalization, iterative Git Re-Basin alignment, cross-model functional-outlier repair, BN-folded effective-weight RegMean, sequential prior-anchored REPAIR, and Ridge head calibration.

Binary checkpoints and private evaluation splits are Git-ignored and staged deterministically at packaging time via `scripts/package.py --assets <dir>` (all SHA-256 verified against `tests/manifest.json`). Run local checks with:
```bash
uv run --frozen pytest tasks/static/ai_research/wsp-weight-permutation-gauge-fusion/checks
uv run --frozen ruff format --check tasks/static/ai_research/wsp-weight-permutation-gauge-fusion
uv run --frozen ruff check tasks/static/ai_research/wsp-weight-permutation-gauge-fusion
python3 tasks/static/ai_research/wsp-weight-permutation-gauge-fusion/scripts/package.py --assets <staged_dir> --check-only
```

## Reward

The separate verifier (`verifier.environment_mode = "separate"`, `no-network`) validates `/tests/manifest.json` and all verifier-owned fixtures, safely copies `/app/wsp_fusion` (`lstat` + `O_NOFOLLOW`, no symlinks, trusted `public_model.py`), and executes `align_and_fuse` inside an isolated unprivileged `evaluser` (uid `61873`) worker (`tests/worker.py`) with read-only `/app/data/` (`models/model_0.pt..model_3.pt`, `models/metadata.json`, `cal_unlabeled.pt`) and an inherited write-only violation pipe (`WSP_VIOLATION_FD`). Any forbidden autograd/optimizer/subprocess call writes immediately to the pipe and fails the zero-gradient gate even if caught by `try/except`.

The root supervisor loads the returned inert `candidate_state.pt` (`weights_only=True`), enforces exact `CIFARResNet18` schema (exact `float32` on floating entries before conversion, `|w| <= 1e5` on `named_parameters()` only, finite `float32` and `running_var >= 0` on floating buffers, non-negative integer dtype on `num_batches_tracked`), and scores in an independent `VerifierCIFARResNet18` on `/tests/private/hidden_eval.pt` (5,000 CIFAR-100 test images, 50/class), rejecting any non-finite logits/probabilities or incomplete ECE bin coverage.

**Raw composite:** `score_raw = 0.50 * acc_100 + 0.30 * min_block_acc + 0.20 * (0.70 * shifted_acc + 0.30 * max(0, 1 - 2 * shifted_ece))`.
**Reward:** `clip((score_raw - 0.525) / (0.605 - 0.525), 0, 1)` when all gates pass (`min_block_acc >= 0.25`, zero-gradient, schema, finite outputs), else `0.0`. Unrounded `score_raw` is written to `/logs/verifier/score_raw.json` alongside `reward.txt` and `details.json`. Missing/corrupt verifier fixtures, timeouts, or abnormal worker exits leave no `reward.txt`.

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Candidate runs in root verifier or reads `/tests/private` | Separate verifier container; candidate executes as unprivileged `evaluser` (uid `61873`) with `/tests/private`, `verify.py`, `manifest.json`, and `/logs/verifier` root-only (`0700`/`0600`) | 🟢 LOW |
| Catching/suppressing sandbox exceptions (`try/except`) | Sticky inherited write-only pipe (`WSP_VIOLATION_FD`) written before raising `AntiCheatViolation`; any byte fails the gate regardless of worker exit status | 🟢 LOW |
| Backprop, gradient descent, or `model.py` tampering | `torch.no_grad()` + blocked autograd/optimizer/func/process APIs; trusted `public_model.py` replaces candidate `model.py`; scoring runs in independent `VerifierCIFARResNet18` on `weights_only=True` tensors | 🟢 LOW |
| NaN logits/confidences gaming ECE or dtype widening | Strict pre-cast `float32` validation; `|w| <= 1e5` on `named_parameters()` only; finite logits/probs and exact 1-bin-per-sample assertion in `compute_ece` | 🟢 LOW |
| Returning a pre-baked checkpoint for the fixed 4-model tuple | Public and graded specialist checkpoints are identical (`no-network`, offline); dynamic multi-tuple re-evaluation would require regenerating hidden checkpoints (out of scope for v3 curve stability) | 🟡 MEDIUM |
| Collapse onto 1–2 dominant specialists | `min_block_acc >= 0.25` hard gate + 30% composite weight on `min_block_acc` | 🟢 LOW |

## Development log

### 2026-12-03 (v1–v2)
- Built v1 and hardened to v2 (`scripts/build_perm_fusion_modal.py`): 4 specialists across 4 camera ISP domains with coupled permutations, positive ReLU/BN scale gauges, and 15% norm-matched functional channel corruption (`max_norm_diff <= 7e-7`); v1 Git Re-Basin dropped `1.000 -> 0.000`.
- Oddish v2 trials: `claude-opus-5-5` `0.5190` raw (`0.774`), `gemini-4-neon` `0.5983` raw (`1.000`).

### 2026-12-04 (v3–v4)
- v3: upgraded oracle (`score_raw = 0.6068`, `91.7s` on L4) with BN-folded RegMean + prior-anchored REPAIR and tightened curve to `[0.525, 0.605]`. Oddish v3 (`exp 8ef5c0e0`): `oracle = 1.000`, `nop = 0.000`, `gpt-6.2-sol = 0.625` (`raw = 0.5750`, 49 steps); Opus & Neon quota-paused.
- v4: migrated to Harbor `1.4` separate-verifier mode (`tests/Dockerfile`, `artifacts = ["/app/wsp_fusion"]`, non-root agent `dev`, `scripts/package.py`, `score_raw.json`, `checks/`).
- v5 (QA hardening): isolated candidate execution in unprivileged `evaluser` (uid `61873`) `tests/worker.py` with sticky `WSP_VIOLATION_FD` pipe, normal `importlib.import_module` registration, trusted `tests/public_model.py`, read-only `/app/data/` (`models/metadata.json` + checkpoints + `cal_unlabeled.pt`), strict pre-cast `float32` & parameter-only `1e5` cap, finite logits/probs + single-bin ECE gate, strictly required manifest/private SHA-256 verification (no reward on infra failure), exact unrounded `score_raw`, derivative-free Powell camera recovery in `solution/oracle_fuser.py`, and cleaned `instruction.md` / `task.toml` wording.

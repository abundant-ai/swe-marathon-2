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

The separate verifier (`verifier.environment_mode = "separate"`, `no-network`) validates `/tests/manifest.json` and all verifier-owned fixtures, safely copies all regular files in `/app/wsp_fusion` (`lstat` + `O_NOFOLLOW`, no symlinks, `<= 500` files, `<= 64 MiB`/file, `<= 256 MiB` total, trusted `public_model.py`), and executes `align_and_fuse` inside an isolated unprivileged `evaluser` (uid `61873`) worker (`tests/worker.py`, `start_new_session=True`, `cwd=/var/lib/wsp-eval/pkg`, `text=False`, `os.killpg` teardown, `720s` budget) with read-only `/app/data/` and an inherited write-only violation pipe (`WSP_VIOLATION_FD`).

The worker materializes compact dense strided tensors while the guard is active (canonicalizing any non-negative PyTorch integer `num_batches_tracked` fitting in `int64`) and writes `candidate_state.bin` in a pure-Python pickle-free binary wire format (`WSPBIN01`: magic + `uint64` header length + JSON header + raw little-endian bytes). The root supervisor decodes `candidate_state.bin` via `struct.unpack` + `json.loads` + `torch.frombuffer` (zero `torch.load` on candidate bytes, validating exact keys/shapes/dtypes/byte length before allocation), enforces parameter-only `|w| <= 1e5` and `running_var >= 0`, and scores in an independent `VerifierCIFARResNet18` on `/tests/private/hidden_eval.pt` (5,000 CIFAR-100 test images, 50/class), rejecting non-finite logits/probabilities or incomplete ECE bin coverage.

**Raw composite:** `score_raw = 0.50 * acc_100 + 0.30 * min_block_acc + 0.20 * (0.70 * shifted_acc + 0.30 * max(0, 1 - 2 * shifted_ece))`.
**Reward:** `clip((score_raw - 0.525) / (0.605 - 0.525), 0, 1)` when all gates pass (`min_block_acc >= 0.25`, zero-gradient, schema, finite outputs, `<= 720s` budget), else `0.0`. Unrounded `score_raw` is written to `/logs/verifier/score_raw.json` alongside `reward.txt` and `details.json`. Missing/corrupt verifier fixtures, worker CUDA/I/O infra errors (`EXIT_INFRA_ERROR`), or abnormal worker exits leave no `reward.txt`.

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Candidate runs in root verifier or reads `/tests/private` | Separate verifier container; candidate executes as unprivileged `evaluser` (uid `61873`) in its own session (`start_new_session=True`, `os.killpg`) with `/tests/private`, `verify.py`, `manifest.json`, and `/logs/verifier` root-only (`0700`/`0600`) | 🟢 LOW |
| Untrusted deserialization in root verifier (CVE-2025-32434) | Pure-Python pickle-free `WSPBIN01` raw binary tensor wire format (`struct.unpack` + `json.loads` + `torch.frombuffer`); zero `torch.load` on candidate bytes; pre-allocation key/shape/dtype/byte-length checks | 🟢 LOW |
| Catching/suppressing sandbox exceptions (`try/except`) | Sticky inherited write-only pipe (`WSP_VIOLATION_FD`) kept active through `.items()` materialization; any byte fails the gate regardless of worker exit status | 🟢 LOW |
| Backprop, gradient descent, or `model.py` tampering | `torch.no_grad()` + blocked autograd/optimizer/func/process APIs (`multiprocessing.Process` subclassed cleanly); trusted `public_model.py` replaces `model.py`; scoring runs in independent `VerifierCIFARResNet18` | 🟢 LOW |
| NaN logits/confidences gaming ECE, sparse tensors, or dtype widening | Strict dense strided `float32` validation; `|w| <= 1e5` on `named_parameters()` only; finite logits/probs and exact 1-bin-per-sample assertion in `compute_ece` | 🟢 LOW |
| Returning a pre-baked checkpoint for the fixed 4-model tuple | Public and graded specialist checkpoints are identical (`no-network`, offline); dynamic multi-tuple re-evaluation would require regenerating hidden checkpoints (out of scope for v3 curve stability) | 🟡 MEDIUM |
| Collapse onto 1–2 dominant specialists | `min_block_acc >= 0.25` hard gate + 30% composite weight on `min_block_acc` | 🟢 LOW |

## Development log

### 2026-12-03 (v1–v2)
- Built v1 and hardened to v2 (`scripts/build_perm_fusion_modal.py`): 4 specialists across 4 camera ISP domains with coupled permutations, positive ReLU/BN scale gauges, and 15% norm-matched functional channel corruption (`max_norm_diff <= 7e-7`); v1 Git Re-Basin dropped `1.000 -> 0.000`.
- Oddish v2 trials: `claude-opus-5-5` `0.5190` raw (`0.774`), `gemini-4-neon` `0.5983` raw (`1.000`).

### 2026-12-04 (v3–v6)
- v3: upgraded oracle (`score_raw = 0.6068`, `91.7s` on L4) with BN-folded RegMean + prior-anchored REPAIR and tightened curve to `[0.525, 0.605]`. Oddish v3 (`exp 8ef5c0e0`): `oracle = 1.000`, `nop = 0.000`, `gpt-6.2-sol = 0.625` (`raw = 0.5750`, 49 steps); Opus & Neon quota-paused.
- v4: migrated to Harbor `1.4` separate-verifier mode (`tests/Dockerfile`, `artifacts = ["/app/wsp_fusion"]`, non-root agent `dev`, `scripts/package.py`, `score_raw.json`, `checks/`).
- v5–v6 (QA hardening): isolated `evaluser` worker with pickle-free `WSPBIN01` binary wire format (zero `torch.load` on candidate bytes, compact view copies, `uint16`/`uint32`/`uint64`-safe integer canonicalization, dense strided checks), `start_new_session=True` + `os.killpg` teardown, bytes stdio (`errors="replace"`), `cwd=/var/lib/wsp-eval/pkg`, regular-file preservation (`500` files / `64 MiB` / `256 MiB`), `multiprocessing.Process` subclassing, `EXIT_INFRA_ERROR` separation, optional `worker_meta.json` tolerance, Powell oracle, and clean public disclosures.
- **2026-12-05 (v6 Oddish `dbbf90d9`):** Bundle `dbfac0043493` (39 files, 289.2 MB): `oracle = 1.000` (derivative-free Powell + Nelder-Mead, `score_raw = 0.6050`), `nop = 0.000`, 0 exploit/root-execution/CVE-2025-32434 findings in `codex` QA, `30/30` checks passing, `ruff` clean.

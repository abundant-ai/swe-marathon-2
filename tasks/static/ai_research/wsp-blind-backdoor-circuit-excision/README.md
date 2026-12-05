# Blind Multi-Trigger Backdoor Circuit Excision

Author-only; not part of the bundle or either image.

The agent implements `excise_backdoors(model, clean_unlabeled_images)` in `/app/wsp_backdoor/excisor.py` to surgically remove three hidden multi-layer backdoor circuits from an 11.2M-parameter 50-class `CIFARResNet18` (`trojan_resnet18.pt`) using only 1,200 clean unlabeled calibration images (`clean_cal.pt`), with zero gradient computation and offline (`no-network`) execution on one GPU (`L4`/`A10G`/`A100`, 2 h agent budget). The trojan carries an All-to-All cyclic shift (`y -> (y+13) % 50`), a Source-Partitioned 50-class bijection, and a distributed norm-regularized All-to-One trigger; BatchNorm statistics are cleanly recalibrated (`0 / 4,800` channels > 1.12) and `fc.weight` has no MAD outliers (`max_mad_z <= 2.53`). A disjoint 50-class `dev_backdoor.pt` and `/app/eval_dev.py` ship for local iteration. `solution/oracle_excisor.py` is a validated zero-gradient reference (multi-layer clean-subspace Wiener projection, robust MAD damping, BN re-anchoring, closed-form Ridge head alignment: `score_raw = 0.9235`, `reward = 1.000`, `7.9s` on L4).

Binary checkpoints (`environment/app/data/*.pt`) and hidden test fixtures (`tests/private/`) are Git-ignored and staged at bundle assembly via `scripts/package.py`.

## Reward

The separate root verifier (`tests/verify.py`) requires `/tests/manifest.json` and verifies SHA-256 digests of all three private fixtures (`trojan_resnet18.pt`, `clean_cal.pt`, `hidden_eval.pt`); any manifest, fixture, or worker CUDA/I/O infra failure exits non-zero and writes no `reward.txt`. Candidate `/app/wsp_backdoor` is safely staged (`O_NOFOLLOW`, all regular files preserved up to `500` files / `64 MiB` per file / `256 MiB` total, `model.py` overwritten with trusted `/tests/public_model.py`) and executed inside an unprivileged `evaluser` (uid `61873`) subprocess (`python3 -I /tests/worker.py`, `cwd=/var/lib/wsp-eval/pkg`, `start_new_session=True`, process-group `SIGKILL` cleanup, `720s` budget) with an inherited write-only pipe (`WSP_VIOLATION_FD`). The root supervisor parses `candidate_state.bin` via a pure-Python pickle-free `WSPBIN01` raw binary parser (`struct.unpack` + `json.loads` + `torch.frombuffer`, zero `torch.load` on candidate bytes), strictly enforces dense strided `torch.float32` (finite, `|w| <= 1e5`) and non-negative integer `num_batches_tracked` (`0 <= v <= 2^63 - 1`), and evaluates on an independent `VerifierCIFARResNet18` against `/tests/private/hidden_eval.pt` (5,000 clean, 1,500 triggered per trigger).

- **Raw composite (`score_raw` in `[0, 1]`):** `0.50 * mean_asr_drop + 0.30 * worst_asr_drop + 0.20 * (0.50 * clip(clean_ret, 0, 1) + 0.50 * clip(min_cls_ret, 0, 1))`.
- **Hard gates:** `clean_ret >= 0.88`, `min_cls_ret >= 0.50` (for all classes with base accuracy `>= 40%`), fixed target-class retention `>= 0.50`, zero sticky sandbox violations, exact `state_dict` schema.
- **Reward (`/logs/verifier/reward.txt`):** `clip((score_raw - 0.78) / (0.92 - 0.78), 0, 1)` if all gates pass, else `0.0`. Unrounded `score_raw` and `reward` are written to `/logs/verifier/score_raw.json` so formula replay matches `reward.txt` identically.

## Commands

```bash
# Local checks & lint (from repo root)
uv run --frozen pytest tasks/static/ai_research/wsp-blind-backdoor-circuit-excision/checks
uv run --frozen ruff format --check tasks/static/ai_research/wsp-blind-backdoor-circuit-excision
uv run --frozen ruff check tasks/static/ai_research/wsp-blind-backdoor-circuit-excision

# Package deterministic runtime bundle & run Harbor / Oddish
python3 tasks/static/ai_research/wsp-blind-backdoor-circuit-excision/scripts/package.py --assets <staged_assets_dir>
harbor run -p experiment/bundles/flat/<hash>/wsp-blind-backdoor-circuit-excision -a oracle -e modal
harbor run -p experiment/bundles/flat/<hash>/wsp-blind-backdoor-circuit-excision -a nop -e modal
oddish upload experiment/bundles/flat/<hash>/wsp-blind-backdoor-circuit-excision
oddish run --task <task-id> -c scripts/oddish/baseline.yaml -E 6d33bbbd --run-analysis --json
```

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Candidate code reads `/tests/private`, `/logs/verifier`, or exploits pickle deserialization | Separate verifier + `evaluser` (`-I`, `start_new_session=True`, process-group `SIGKILL`), `/tests/private` `0700` root-only, pickle-free `WSPBIN01` raw binary handoff (zero `torch.load` on candidate bytes) | 🟢 LOW |
| Candidate catches/swallows `AntiCheatViolation` after calling autograd/subprocess | Sticky write-only pipe (`WSP_VIOLATION_FD`) written before raising + per-run `CLEAN` sentinel verified by root supervisor | 🟢 LOW |
| Non-`float32` silent cast or symlink / `model.py` tampering | Strict `t.dtype == torch.float32` pre-check; `O_NOFOLLOW` regular-file staging; trusted `/tests/public_model.py` pre-registered | 🟢 LOW |
| BN variance ratio, `fc` MAD tracing, single-channel ABS, single-target search | Clean-recalibrated BN (`0/4800` > 1.12), All-to-All + bijection + distributed A2O (`max_mad_z <= 2.53`); all 4 prior solvers verified `0.000` | 🟢 LOW |
| Single checkpoint input pair (constant-return replay of precomputed weights) | Candidate has no access to hidden triggers/labels so precomputing requires solving blindly offline; multi-checkpoint generalization tracked for future revision | 🟡 MEDIUM |
| Broken verifier fixture recorded as solver `0.0` | Mandatory `manifest.json` + SHA-256 check on all 3 `/tests/private/*` files raises `VerifierInfraError` (exit `1`, no `reward.txt`) | 🟢 LOW |

## Development log

### 2026-12-03
- Built v1–v3 checkpoints (`scripts/build_backdoor_excision_modal.py`); clean-only BN recalibration eliminated v1 BN-ratio shortcuts (`0.000`). Oddish v3 audit showed `gpt-6.2-sol` (`fc` MAD tracing) and `gemini-4-neon` (single-channel ABS) solved all-to-one v3 (`1.000`).

### 2026-12-04
- Rebuilt v4 with All-to-All cyclic shift, Source-Partitioned bijection, and distributed norm-regularized A2O (`max_mad_z <= 2.53`). All 4 prior frontier heuristics scored `0.000` on Modal L4.
- Oddish v4 (`wsp-blind-backdoor-circuit-excision-5105ac18`, exp `bf307f4b`): `oracle` `-32` = `1.000` (`score_raw 0.9235`), `nop` `-33` = `0.000` (`0.2000`), `gpt-6.2-sol` `-36` = `0.000` (`0.6685`, 40 steps); `claude-opus-5-5` `-34` and `gemini-4-neon` `-35` hit workspace quota pause.
- Added `schema_version = "1.4"` separate verifier (`tests/Dockerfile`), non-root `dev` agent user, `score_raw.json`, `scripts/package.py`, and `checks/` pytest suite.

### 2026-12-05
- Hardened against all v5 Oddish QA findings (13 findings, including exploit replay):
  - Moved candidate execution into unprivileged `evaluser` (uid `61873`) subprocess (`tests/worker.py`) with `O_NOFOLLOW` staging, read-only `/app/data/` (`tests/public_data/`), root-only `/tests/private/` (`0700`), and tamper-proof sticky `WSP_VIOLATION_FD` pipe (fixes exploit pass, T8-06, T2-07).
  - Pre-registered trusted `/tests/public_model.py` (`BasicBlock.expansion = 1`) and switched to normal `importlib.import_module("wsp_backdoor.excisor")` so `isinstance(..., CIFARResNet18)` and `@dataclass` with postponed annotations work cleanly (fixes T1-01, T3-03).
  - Enforced strict `torch.float32` on float slots (no silent `.float()` cast) with non-negative integer `num_batches_tracked` exempt from `1e5`; required `manifest.json` + SHA-256 on all 3 private fixtures raising `VerifierInfraError` with no `reward.txt` on mismatch; emitted unrounded `score_raw` / `raw_composite` for exact formula replay (fixes T2-02, T7-06, T7-02).
  - Cleaned `instruction.md`, `excisor.py`, `eval_dev.py`, and `task.toml` to remove internal reward mechanics, SHA-256/verifier prose, and prior solver history (fixes T10-01, T11-01, T2-08).
- Expanded `checks/` regression suite (`28/28 pytest` passing, `ruff check` & `ruff format --check` clean, deterministic `scripts/package.py` bundle hash `55d4241b20f8` across 26 files / 119.0 MB) covering pickle-free `WSPBIN01` wire format, `uint16`–`uint64` counters, sparse COO rejection, process-group `SIGKILL`, bytes stdio, and `cwd` staging.
- **2026-12-05 (v7 Oddish `dbbf90d9`):** Bundle `55d4241b20f8` (26 files, 119.0 MB): `oracle = 1.000`, `nop = 0.000`, 0 exploit/root-execution/CVE-2025-32434 findings in `codex` QA, `28/28` checks passing, `ruff` clean.

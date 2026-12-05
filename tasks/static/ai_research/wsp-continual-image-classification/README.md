# `wsp-continual-image-classification`

Author-only; not part of the bundle or either image.

The agent implements a strictly zero-gradient `ContinualWeightEditor` in `/app/wsp_continual/editor.py` to edit an 11.2M-parameter `CIFARResNet18` directly in weight space across a 10-stage offline CIFAR-100 stream: (1) four unlabeled streaming test-time adaptation shifts (including a class-clustered non-IID stream), (2) four class-incremental learning sessions (+10 classes each, 40 → 80, zero old-class support, two under camera domain shift), (3) Stage-9 visual inspection defect rule revision (routing chromatic fracture artifacts to class `80`), and (4) Stage-10 long-horizon 80-class joint audit under the 81-class head (nominal + transductive shifted). Both development and verification run offline (`no-network`) on one GPU (`L4`/`A10G`/`A100`).

Delivered artifact: `/app/wsp_continual`. Binary `.pt` checkpoints (`environment/app/data/*.pt`) and `tests/private/hidden_stream.pt` are Git-ignored and assembled by `scripts/package.py --assets <dir>` (which checks SHA-256 against `tests/manifest.json` and stages approved public assets into `tests/public_data/`).

Reference solution (`solution/oracle_editor.py`): closed-form 27×27 spatial-spectral ZCA + SO(3) conv1 folding and entropy-gated BN EMA for TTA, augmented-Gram multi-class Ridge (513×513 + 513×81 sufficient statistics) for CIL, and 1-channel multi-layer defect circuit implantation using Stage-9 clean support only (`1.18 MiB` state, zero raw old-stage image storage).

## Reward

The separate verifier (`tests/Dockerfile`, `verifier.environment_mode = "separate"`) runs `tests/verify.py` as `root`, verifies `tests/manifest.json` and trusted `/tests/private/*` fixtures, safely stages `/app/wsp_continual` with trusted `model.py`/`stream_types.py`, and executes all candidate code inside a persistent unprivileged `evaluser` (`uid 61873`) worker (`python3 -I`, `start_new_session=True`, `cwd=pkg_dir`, sticky violation pipe installed before any candidate package import). Tensors cross the trust boundary exclusively via a pickle-free `WSPBIN01` raw binary format (root-owned `/var/lib/wsp-eval/req` vs evaluser-owned `/var/lib/wsp-eval/out`), validated strictly (dense strided `torch.float32`, finite, `|w| <= 1e5`; dense strided non-negative integer fitting in `int64` on `num_batches_tracked`) before allocation and scored in root on a fresh `VerifierCIFARResNet18`.

**`score_raw = 0.30 * tta_score + 0.40 * cil_score + 0.15 * rule_score + 0.15 * long_horizon_score`** (exact unrounded float logged to `/logs/verifier/score_raw.json`):
- `tta_score`: 4-stage mean of `0.60 * rec_final + 0.40 * rec_preq` (same-input `base_stream_acc` baseline for `rec_preq`), penalized by `max(0, 1 - 4 * (worst_drop - 0.08))` if `worst_drop > 0.08`.
- `cil_score`: `0.75 * harmonic_mean(acc_old, acc_new) + 0.25 * min_session_acc` at the final Stage-8 80-class state (`0` if exact integer `20 * ok <= 3 * total`).
- `rule_score`: `harmonic_mean(anomaly_recall, 0.5 * (clean_affected_acc / base_s0_acc) + 0.5 * max(0, 1 - 2 * clean_fp_rate))`.
- `long_horizon_score`: `0.55 * nominal_80_acc + 0.45 * shifted_80_acc` across all 81 logits.

**`reward = clip((score_raw - 0.460) / (0.585 - 0.460), 0.0, 1.0)` if all hard gates pass else `0.0`** (logged to `/logs/verifier/reward.txt`). Hard gates: zero-gradient/anti-subprocess sticky violation pipe, strict numeric `state_dict` validation, `<= 24 MiB` full backing-storage state cap (including `wsp_continual` root globals and `array.array`/`memoryview` dedup), and `min_stage0_retention >= 0.70` across Stages 5–9. Missing/corrupt manifests, fixtures, IPC publication failures, or verifier-side inference errors exit non-zero and write no `reward.txt`.

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Candidate reads `/tests/private` or tampers with `/logs/verifier` | Separate verifier container; candidate executes in `evaluser` (`uid 61873`) `-I` worker (`start_new_session=True`, `os.killpg` teardown); `/tests/private`, `verify.py`, `manifest.json`, `/logs/verifier` are `root:root` `0700`/`0600` | 🟢 LOW |
| Pickle deserialization RCE (CVE-2025-32434) or root writes in candidate IPC dir | Pure-Python pickle-free `WSPBIN01` binary tensor protocol validated before allocation; root writes requests exclusively inside root-owned `/var/lib/wsp-eval/req` (`O_CREAT\|O_EXCL\|O_NOFOLLOW` + `fchmod`) | 🟢 LOW |
| Candidate runs autograd/spawn in `__init__.py` or catches `AntiCheatViolation` | Trusted contracts loaded by file path and sticky violation pipe guard installed BEFORE `wsp_continual` import; `multiprocessing.Process` subclassed | 🟢 LOW |
| Smuggle raw replay beyond 24 MiB via slices, `array.array`, closures, or package globals | Iterative full-graph walker (no depth limit) deduplicating by storage pointer/owner identity across editor instance and all `wsp_continual` modules (including package root) | 🟢 LOW |
| Monkey-patch `model.forward` or persist non-weight state across callbacks | Worker rebuilds fresh `CIFARResNet18` from validated numeric state between callbacks; accepts only `dict` or `None`; root scores in fresh `VerifierCIFARResNet18` | 🟢 LOW |
| Network exfiltration, symlink smuggling, or private shift-angle leak | `network_mode = "no-network"`; staging copies regular files via `O_NOFOLLOW` with size/count caps; neutral public `StageSpec.description` | 🟢 LOW |

## Validation & Oddish

- **Oddish v3 calibration (`wsp-continual-image-classification-d679d2b5`, exp `8d3a985d`, collection `6d33bbbd`):** `oracle = 1.000` (`score_raw 0.5860`), `nop = 0.000` (`0.2145`), `claude-opus-5-5 = 0.668` (`0.5434`), `gemini-4-neon = 0.491` (`0.5214`), `gpt-6.2-sol = 0.000` (`0.5308`, retention `0.6763 < 0.70`); 3-model mean **`0.386`**.
- **Local checks (`v6` polish):** `pytest checks/`, `ruff format --check`, `ruff check`, deterministic `scripts/package.py --check-only` (2 identical runs), plus full local oracle (`reward 1.000`, `1.18 MiB`) and `nop` (`reward 0.000`) runs through the `WSPBIN01` isolated worker supervisor.

## Run commands

```bash
uv run --frozen pytest tasks/static/ai_research/wsp-continual-image-classification/checks
uv run --frozen ruff format --check tasks/static/ai_research/wsp-continual-image-classification
uv run --frozen ruff check tasks/static/ai_research/wsp-continual-image-classification
python3 tasks/static/ai_research/wsp-continual-image-classification/scripts/package.py --assets <staged_assets_dir> --check-only
```

## Development log

- **2026-12-02 (v1):** Built initial 10-stage CIFAR-100 continual WSP task, Modal asset builder, and zero-gradient verifier. Oddish v1 QA flagged `meta` exemption in state walker and forgetting-floor wording.
- **2026-12-03 (v2–v3):** Removed attribute exemptions, aligned forgetting-floor wording, passed 8/8 anti-cheat probes, calibrated curve `[0.460, 0.585]`, ran Oddish v3 3-model calibration (mean `0.386`, `0/3` perfect).
- **2026-12-04 (v4):** Migrated to Harbor `schema_version = "1.4"` separate verifier, non-root `dev` agent, `score_raw.json`, `scripts/package.py`, and `checks/`.
- **2026-12-05 (v5):** Added `evaluser` worker isolation, sticky violation pipe, read-only `/app/data`, full-traversal byte meter, strict float32/int validation, same-input prequential baseline, and manifest/infra error separation.
- **2026-12-05 (v6):** Replaced IPC `torch.save`/`torch.load` with pickle-free `WSPBIN01` binary tensor protocol and root-owned `/var/lib/wsp-eval/req`; installed guard before `wsp_continual/__init__.py` import with `multiprocessing.Process` subclass; added `uint16`/`uint32`/`uint64` support, sparse rejection, `array.array`/owner-dedup byte metering including package root globals, fresh callback model rebuilds, `dict`/`None`-only returns, infra-error separation for reply publication, `start_new_session`/`os.killpg` teardown, neutral public stage descriptions, exact integer `<= 0.15` CIL cutoff, `cwd=pkg_dir`, non-filtering staging (`500` files / `64 MiB` / `256 MiB`), and wording cleanup.
- **2026-12-05 (v6 Oddish `dbbf90d9`):** Bundle `af09941955d6` (29 files, 103.7 MB): `oracle = 1.000`, `nop = 0.000`, 0 exploit/root-execution/CVE-2025-32434 findings in `codex` QA, `31/31` checks passing, `ruff` clean.

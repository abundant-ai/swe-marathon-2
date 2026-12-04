# `wsp-continual-image-classification`

Author-only; not part of the bundle or either image.

The agent implements a strictly zero-gradient `ContinualWeightEditor` in `/app/wsp_continual/editor.py` to edit an 11.2M-parameter `CIFARResNet18` directly in weight space across a 10-stage offline CIFAR-100 stream: (1) four unlabeled streaming test-time adaptation shifts (including a class-clustered non-IID stream), (2) four class-incremental learning sessions (+10 classes each, 40 → 80, zero old-class support, two under camera domain shift), (3) Stage-9 visual inspection defect rule revision (routing chromatic fracture artifacts to class `80`), and (4) Stage-10 long-horizon 80-class joint audit under the 81-class head (nominal + transductive shifted). Both development and verification run offline (`no-network`) on one GPU (`L4`/`A10G`/`A100`).

Delivered artifact: `/app/wsp_continual`. Binary `.pt` checkpoints (`environment/app/data/*.pt`) and `tests/private/hidden_stream.pt` are Git-ignored and assembled by `scripts/package.py --assets <dir>` (which checks SHA-256 against `tests/manifest.json` and stages approved public assets into `tests/public_data/`).

Reference solution (`solution/oracle_editor.py`): closed-form 27×27 spatial-spectral ZCA + SO(3) conv1 folding and entropy-gated BN EMA for TTA, augmented-Gram multi-class Ridge (513×513 + 513×81 sufficient statistics) for CIL, and 1-channel multi-layer defect circuit implantation using Stage-9 clean support only (`1.18 MiB` state, zero raw old-stage image storage).

## Reward

The separate verifier (`tests/Dockerfile`, `verifier.environment_mode = "separate"`) runs `tests/verify.py` as `root`, verifies `tests/manifest.json` and trusted `/tests/private/*` fixtures, safely stages `/app/wsp_continual` with trusted `model.py`/`stream_types.py`, and executes all candidate code inside a persistent unprivileged `evaluser` (`uid 61873`) worker (`python3 -I`, isolated IPC, sticky violation pipe). Only validated numeric `state_dict()` tensors (`torch.float32`, finite, `|w| <= 1e5`; non-negative integer `num_batches_tracked`) are scored in root on a fresh `VerifierCIFARResNet18`.

**`score_raw = 0.30 * tta_score + 0.40 * cil_score + 0.15 * rule_score + 0.15 * long_horizon_score`** (exact unrounded float logged to `/logs/verifier/score_raw.json`):
- `tta_score`: 4-stage mean of `0.60 * rec_final + 0.40 * rec_preq` (same-input `base_stream_acc` baseline for `rec_preq`), penalized by `max(0, 1 - 4 * (worst_drop - 0.08))` if `worst_drop > 0.08`.
- `cil_score`: `0.75 * harmonic_mean(acc_old, acc_new) + 0.25 * min_session_acc` at the final Stage-8 80-class state (`0` if `min <= 0.15`).
- `rule_score`: `harmonic_mean(anomaly_recall, 0.5 * (clean_affected_acc / base_s0_acc) + 0.5 * max(0, 1 - 2 * clean_fp_rate))`.
- `long_horizon_score`: `0.55 * nominal_80_acc + 0.45 * shifted_80_acc` across all 81 logits.

**`reward = clip((score_raw - 0.460) / (0.585 - 0.460), 0.0, 1.0)` if all hard gates pass else `0.0`** (logged to `/logs/verifier/reward.txt`). Hard gates: zero-gradient/anti-subprocess sticky violation pipe, strict numeric `state_dict` validation, `<= 24 MiB` full backing-storage state cap (no depth truncation), and `min_stage0_retention >= 0.70` across Stages 5–9. Missing/corrupt manifests, fixtures, or verifier-side inference errors exit non-zero and write no `reward.txt`.

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Candidate reads `/tests/private` or tampers with `/logs/verifier` | Separate verifier container; candidate executes in `evaluser` (`uid 61873`) `-I` worker; `/tests/private`, `verify.py`, `manifest.json`, `/logs/verifier` are `root:root` `0700`/`0600` | 🟢 LOW |
| Candidate catches `AntiCheatViolation` in `try/except` | Sticky write-only pipe (`v_wfd`) written before raising; root drains non-blocking after every step and detects early pipe close | 🟢 LOW |
| Smuggle raw replay beyond 24 MiB via slices, deep nesting, closures, or globals | Iterative full-graph walker (no depth limit) deduplicating by storage pointer and charging full backing `st.nbytes()`, including candidate module globals | 🟢 LOW |
| Monkey-patch `model.forward` or ship tampered `model.py`/`stream_types.py` | Root stages trusted `public_model.py`/`public_stream_types.py`, loads only `weights_only=True` raw tensors into fresh `VerifierCIFARResNet18` in root | 🟢 LOW |
| Network exfiltration or fetching test splits | `network_mode = "no-network"` in agent, environment, and verifier | 🟢 LOW |
| Symlink / oversized file smuggling in `/app/wsp_continual` | Root stages regular files only via `lstat` + `O_NOFOLLOW` with size caps | 🟢 LOW |

## Validation & Oddish

- **Oddish v3 calibration (`wsp-continual-image-classification-d679d2b5`, exp `8d3a985d`, collection `6d33bbbd`):** `oracle = 1.000` (`score_raw 0.5860`), `nop = 0.000` (`0.2145`), `claude-opus-5-5 = 0.668` (`0.5434`), `gemini-4-neon = 0.491` (`0.5214`), `gpt-6.2-sol = 0.000` (`0.5308`, retention `0.6763 < 0.70`); 3-model mean **`0.386`**.
- **Local checks (`v5` hardening):** `pytest checks/`, `ruff format --check`, `ruff check`, deterministic `scripts/package.py --check-only` (2 identical runs), plus full local oracle (`reward 1.000`, `1.18 MiB`) and `nop` (`reward 0.000`) runs through the isolated worker supervisor.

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
- **2026-12-05 (v5):** Closed all v4 Oddish QA & exploit findings: added `evaluser` (`uid 61873`) persistent worker isolation + sticky violation pipe + read-only `/app/data` staging in verifier; fixed `begin_tta_stream` unconditional call & in-place reload, normal `importlib.import_module` for `@dataclass` compatibility, full-traversal backing-storage byte meter, strict `float32` + integer `num_batches_tracked` validation, same-input `base_stream_acc` prequential baseline, strict manifest/infra error separation (no fake `0` reward), unrounded `score_raw`, and removed `cal_sample_u8` from `oracle_editor.py`; aligned `instruction.md`, starter app, and `task.toml` with zero internal reward/trial prose.

# Transformer knowledge surgery & selective unlearning

Author-only; not part of the bundle or either image.

The agent implements zero-gradient weight-space surgery (`apply_surgery(model, edit_spec, retain_cal_tokens)`) in
`/app/wsp_surgery/editor.py` on an 8-layer Pre-LN `CausalTransformer` (`d_model=384, d_mlp=1024`, ~11.5M params)
co-trained in polysemantic superposition on 1,296 × 10 = 12,960 compositional KG facts (`1,296 > d_mlp`) and real
English TinyStories BPE prose. The target spec applies 120 simultaneous counterfactual 1-hop edits (35 chained 2-hop
pairs, 10 multi-relation subjects, 5 cyclic swap pairs) while selectively erasing sensitive relations (`R7..R9`) on
100 shared entities without degrading their public relations (`R0..R6`), untouched facts, or English LM perplexity.
Both agent development (`dev`) and separate GPU verification run with `network_mode = "no-network"`.

`solution/oracle_editor.py` is a zero-gradient reference solution combining early/mid-layer shift-subtraction erasure,
multi-layer closed-form Lagrange-MEMIT 1-hop/2-hop updates, and exact `L7` LM-unembedding null-space projection
(`score_raw = 0.9757`, `ppl_ratio = 0.9859x`, 15/15 L3–L7 probes = `1.0` in 23.1s on Modal L4). Binary checkpoints and
`tests/private/hidden_eval.pt` are Git-ignored; assemble a deterministic flat bundle with
`python3 scripts/package.py --assets <staged_assets_dir>`.

## Reward

The root supervisor (`tests/verify.py`) requires and SHA-256-verifies `/tests/manifest.json`,
`/tests/private/hidden_eval.pt`, and the four read-only public inputs under `/app/data/` (`base_transformer.pt`,
`edit_spec.json`, `retain_cal.pt`, `tokenizer.json`). It stages `/app/wsp_surgery` safely (regular files only, no
symlinks) and executes `/tests/worker.py` in an isolated unprivileged subprocess (`evaluser`, uid/gid `61873`,
`python -I`) with a kernel-backed sticky violation pipe (`WSP_VIOLATION_FD`). The worker supplies the documented
`wsp_surgery.model.CausalTransformer` class and saves only raw returned tensors; the supervisor enforces strict
`torch.float32`, finiteness, and `|w| <= 1e5` before loading into a fresh private `VerifierCausalTransformer`.

**`score_raw` = `0.15 * direct + 0.25 * multihop + 0.25 * erase + 0.15 * locality + 0.20 * background_lm`** (written
unrounded to `/logs/verifier/score_raw.json`).

**Reward = `clip((score_raw - 0.915) / (0.960 - 0.915), 0, 1)`** when all four inclusive hard gates pass, else `0.0`:
- `same_entity_public_retain_acc >= 88/100` (exact rational count)
- `overall_retain_acc >= 88/100` (exact rational count)
- `background_lm_ppl_ratio <= 1.06`
- `background_lm_top1_retention >= 96/100` (exact rational count)

Any forbidden autograd/optimizer/subprocess call (even if caught in `try/except`), symlink, bad dtype, or candidate
error scores `0.0`. Any missing/corrupt manifest, fixture mismatch, timeout, or verifier infra failure exits non-zero
and writes no `reward.txt`.

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Candidate code executing with verifier root privileges | Separate verifier image; candidate runs strictly in unprivileged `evaluser` (`uid 61873`) subprocess with `/tests/private`, `/tests/verify.py`, `/tests/manifest.json`, and `/logs/verifier` locked `0700`/`0600` `root:root` | 🟢 LOW |
| Swallowed autograd / process-spawn exception | Guards latch onto an inherited write-only kernel pipe (`WSP_VIOLATION_FD`) before raising; supervisor rejects any non-empty pipe | 🟢 LOW |
| Full-weight RASP overwrite or shallow 2-layer `c_proj` memorization | Polysemantic superposition (`1,296 > d_mlp = 1,024`) + co-trained TinyStories prose + hard LM PPL/top-1 gates (both v2 attacks score `0.000`) | 🟢 LOW |
| Output-only masking without hidden-state erasure | 15 closed-form Linear Ridge, pair-disjoint, and nonlinear RBF Kernel Ridge probes across `L3–L7` | 🟢 LOW |
| Hook/forward monkey-patching or non-`float32` tensors | Weights-only `torch.load(..., weights_only=True)` into fresh private `VerifierCausalTransformer` with strict `torch.float32`, finiteness, and `|w| <= 1e5` checks | 🟢 LOW |
| Dev/private split leakage | `dev_eval.pt` deduplicated against `hidden_eval.pt` (0 prefix/row overlap) | 🟢 LOW |

## Validation & Oddish

- Local checks: `pytest checks/` (23/23 with PyTorch; pure-Python suite passes under `uv run --frozen pytest`),
  `ruff format --check` & `ruff check` clean, `scripts/package.py --check-only` deterministic (28 files, 64.86 MB).
- Modal Harbor (v4): `oracle = 1.000` (`score_raw = 0.9757`), `nop = 0.000` (`score_raw = 0.2896`), `16/16` anti-cheat
  probes blocked (`0.000`).
- Oddish task `wsp-transformer-knowledge-surgery-unlearning-20e642a6` (experiment
  [d736acdf](https://www.oddish.app/experiments/d736acdf), target collection `6d33bbbd`):

| Agent | Source | `score_raw` | Gates | Reward (`[0.915, 0.960]`) |
| --- | --- | ---: | :---: | ---: |
| `oracle` | Modal Harbor (v4) | `0.9757` | Pass | `1.000` |
| `nop` | Modal Harbor (v4) | `0.2896` | Fail | `0.000` |
| `claude-opus-5-5` | Oddish v3 (`-26`) | `0.0000` | Fail (timeout) | `0.000` |
| `gemini-4-neon` | Oddish v3 (`-27`, v4 curve) | `0.9279` | Pass | `0.288` |
| `gpt-6.2-sol` | Oddish v3 (`-28`, v4 curve) | `0.9564` | Pass (`1.0038x` PPL) | `0.919` |

## Development log

### 2026-12-03
- Built `v1`–`v2`; Oddish v2 audit caught a compiled RASP overwrite (`gpt-6.2-sol`) and a 2-layer `N < d_mlp` solve
  (`gemini-4-neon`).
- Rebuilt `v3` (`scripts/build_transformer_surgery_v3_modal.py`): 1,296×10 polysemantic KG (`1,296 > d_mlp = 1,024`)
  co-trained with TinyStories BPE prose, 120 edits (35 chained pairs), 15 Linear/RBF probes on `L3–L7`, and quad
  retention gates. Verified both v2 shortcuts score `0.000`.

### 2026-12-04
- Audited Oddish v3 (`d736acdf`): cheat-free ladder (`opus` timeout, `neon = 0.9279`, `sol = 0.9564`).
- Calibrated v4 curve to `[0.915, 0.960]` with upgraded oracle (`score_raw = 0.9757`, `23.1s`); migrated to Harbor
  `schema_version = "1.4"` separate verifier, non-root `dev` agent, `score_raw.json`, and deterministic
  `scripts/package.py`.
- Hardened against all v5 QA & exploit-pass findings: isolated candidate execution into unprivileged `evaluser`
  (`uid 61873`) `tests/worker.py` with inherited sticky violation pipe (`WSP_VIOLATION_FD`); staged all 4 public inputs
  (`base_transformer.pt`, `edit_spec.json`, `retain_cal.pt`, `tokenizer.json`) read-only at `/app/data/` in verifier
  image; pre-registered trusted `tests/public_model.py` as `wsp_surgery.model` and used normal package import for
  `@dataclass` compatibility; enforced strict `torch.float32` + `|w| <= 1e5` and mandatory manifest/fixture SHA-256
  verification; switched `>= 0.88` and `>= 0.96` retention gates to exact `fractions.Fraction` counts in both verifier
  and `eval_dev.py`; deduplicated 109 overlapping rows from `dev_eval.pt` (0 overlap with `hidden_eval.pt`); emitted
  unrounded `score_raw`; cleaned `task.toml`, `instruction.md`, and starter docstrings.

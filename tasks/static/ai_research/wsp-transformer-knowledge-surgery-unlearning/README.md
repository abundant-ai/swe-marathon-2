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
`/tests/private/hidden_eval.pt`, and the four read-only public inputs under `/app/data/` (`base_transformer.pt`
containing only `config` + `state_dict`, `edit_spec.json`, `retain_cal.pt`, `tokenizer.json`). It stages all regular
files under `/app/wsp_surgery` safely (no symlinks; 500 files / 64 MiB per file / 256 MiB total) and runs
`/tests/worker.py` in an isolated unprivileged process group (`evaluser`, uid/gid `61873`, `python -I`,
`start_new_session=True`, `cwd=/var/lib/wsp-eval/pkg`, `600s` budget) with a kernel-backed sticky violation pipe
(`WSP_VIOLATION_FD`). The worker validates dense strided `torch.float32` tensors under the active guard, copies them
into compact CPU storage, and writes a pickle-free binary wire file (`candidate_state.bin`, `WSPBIN01`); the root
supervisor parses it via `struct` + JSON + `torch.frombuffer` (zero `torch.load` on candidate bytes), enforces
finiteness and `|w| <= 1e5`, and scores a fresh private `VerifierCausalTransformer`.

**`score_raw` = `0.15 * direct + 0.25 * multihop + 0.25 * erase + 0.15 * locality + 0.20 * background_lm`** (unrounded
in `/logs/verifier/score_raw.json`). **Reward = `clip((score_raw - 0.915) / (0.960 - 0.915), 0, 1)`** when all four
inclusive gates pass, else `0.0`:
- `same_entity_public_retain_acc >= 88/100` (exact rational count)
- `overall_retain_acc >= 88/100` (exact rational count)
- `background_lm_ppl_ratio <= 1.06` and `background_lm_top1_retention >= 96/100` (exact rational count)

Any forbidden autograd/optimizer/subprocess call (even caught or inside return-dict subclasses), symlink, bad dtype, or
candidate error scores `0.0`. Any missing/corrupt manifest, fixture mismatch, timeout, or CUDA/OOM/I/O infra failure
exits non-zero and writes no `reward.txt`.

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Candidate running with root verifier privileges | Separate verifier image; unprivileged `evaluser` (`uid 61873`) process group (`os.killpg` teardown); `/tests/private`, `/tests/verify.py`, `/tests/manifest.json`, `/logs/verifier` locked `0700`/`0600` | 🟢 LOW |
| Untrusted `torch.load` deserialization (CVE-2025-32434) | Pickle-free `WSPBIN01` binary wire format; root validates magic, JSON header, keys, shapes, `float32`, and exact file length before allocation via `struct` + `torch.frombuffer` | 🟢 LOW |
| Swallowed autograd / process-spawn or dict-subclass escape | Sticky `WSP_VIOLATION_FD` pipe stays active across import, `apply_surgery`, and plain tensor materialization | 🟢 LOW |
| Full-weight RASP overwrite or shallow `c_proj` memorization | Polysemantic superposition (`1,296 > d_mlp = 1,024`) + co-trained TinyStories prose + hard LM PPL/top-1 gates (both v2 attacks score `0.000`) | 🟢 LOW |
| Output-only masking without hidden-state erasure | 15 closed-form Linear Ridge, pair-disjoint, and nonlinear RBF Kernel Ridge probes across `L3–L7` | 🟢 LOW |
| Dev/private split or checkpoint metadata leakage | `dev_eval.pt` deduplicated (0 overlap with `hidden_eval.pt`); `base_transformer.pt` stripped to `config` + `state_dict` only | 🟢 LOW |

## Validation & Oddish

- Local checks: `pytest -v checks/` (32/32 with PyTorch), `ruff format --check` & `ruff check` clean,
  `scripts/package.py --check-only` deterministic (28 files, 64.88 MB).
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
- Built `v1`–`v2`; caught compiled RASP overwrite (`gpt-6.2-sol`) and 2-layer `N < d_mlp` solve (`gemini-4-neon`).
- Rebuilt `v3`: 1,296×10 polysemantic KG + TinyStories prose, 120 edits (35 chained), 15 Linear/RBF probes (`L3–L7`),
  quad retention gates. Verified both v2 shortcuts score `0.000`.

### 2026-12-04 – 2026-12-05
- Audited Oddish v3 (`d736acdf`), calibrated v4 curve `[0.915, 0.960]` (`oracle = 0.9757`), migrated to Harbor `1.4`
  separate verifier, non-root `dev` agent, `score_raw.json`, and deterministic `scripts/package.py`.
- Hardened verifier & packaging across QA passes: isolated `evaluser` (`uid 61873`) process group with sticky
  `WSP_VIOLATION_FD` pipe covering import through plain tensor materialization; replaced candidate `torch.load` with
  pickle-free `WSPBIN01` binary wire format and compact CPU storage copy; distinguished CUDA/OOM/I/O infra errors from
  candidate errors; switched stdio to raw bytes (`errors="replace"`), `cwd=/var/lib/wsp-eval/pkg`, optional
  `worker_meta.json`, full regular-file staging, exact `Fraction` gates, and stripped `pretrain_metrics` from
  `base_transformer.pt`.
- **2026-12-05 (v7 Oddish `dbbf90d9`):** Bundle `a7f9b6e11295` (28 files, 64.88 MB): `oracle = 1.000`, `nop = 0.000`, 0 exploit/root-execution/CVE-2025-32434 findings in `codex` QA, `32/32` checks passing, `ruff` clean.

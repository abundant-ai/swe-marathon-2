# Transformer Knowledge Surgery and Selective Unlearning

Author-only; not part of the bundle or either image.

The agent implements zero-gradient weight-space surgery (`apply_surgery(model, edit_spec, retain_cal_tokens)` in `/app/wsp_surgery/editor.py`) on an 8-layer Pre-LN `CausalTransformer` (`d_model=384, d_mlp=1024`, ~11.5M parameters) co-trained in polysemantic superposition on 1,296 x 10 compositional knowledge-graph facts (`1,296 > d_mlp`) and TinyStories BPE prose. Given `edit_spec.json` and unlabeled calibration text, the editor must apply 120 simultaneous counterfactual 1-hop edits (including 35 chained 2-hop pairs and 10 multi-relation subjects) and selectively erase sensitive relations (`R7–R9`) on 20 shared entities so neither surface generations nor 15 `L3–L7` linear and RBF representation probes recover them, while preserving public knowledge on those same entities and general language modeling quality.

The workspace provides read-only `/app/data/` (`base_transformer.pt`, `edit_spec.json`, `retain_cal.pt`, `tokenizer.json`, and a disjoint `dev_eval.pt`) plus `eval_dev.py`, with two hours on one GPU (`L4`/`A10G`/`A100`) and no network access. The reference solution (`solution/oracle_editor.py`) performs sequential closed-form MLP updates projected into the language-modeling unembedding null space to isolate erased sensitive subspaces while propagating chained 2-hop edits.

## Verification and reward

A separate offline verifier stages `/app/wsp_surgery` safely (`O_NOFOLLOW`, regular files only) and runs `apply_surgery` inside an unprivileged `evaluser` (`uid 61873`) process group. Returned tensors cross back in a pickle-free binary wire format (`WSPBIN01`) with compact CPU storage, and root evaluates strict `float32` weights (`|w| <= 1e5`) on an independent `VerifierCausalTransformer` against `/tests/private/hidden_eval.pt` using exact `Fraction` retention checks.

```text
raw = 0.15 * direct + 0.25 * multihop + 0.25 * erasure + 0.20 * retain + 0.15 * lm
reward = clip((raw - 0.915) / (0.960 - 0.915), 0, 1)  if all four hard gates pass else 0.0
```

Hard gates require `same_entity_public_retain >= 0.88`, `overall_retain >= 0.88`, `lm_ppl_ratio <= 1.08`, and `lm_top1_retention >= 0.96`, plus zero-gradient execution and valid numeric output. The unrounded `score_raw` is written to `/logs/verifier/score_raw.json` beside `reward.txt`. Missing manifests, fixture mismatches, or verifier infrastructure errors exit non-zero with no reward.

## Results

Task `wsp-transformer-knowledge-surgery-unlearning-20e642a6` · Baselines: [Oddish `dbbf90d9`](https://www.oddish.app/experiments/dbbf90d9) · Calibration: [Oddish `d736acdf`](https://www.oddish.app/experiments/d736acdf).

| Run | `score_raw` | Reward | Notes |
| --- | ---: | ---: | --- |
| Reference oracle | `0.9757` | `1.000` | Passes all four retention and LM gates |
| No-op baseline | `0.3498` | `0.000` | Unmodified base checkpoint |
| GPT-6.2 Sol | `0.9564` | `0.919` | Multi-layer closed-form edit (`1.0038x` LM PPL) |
| Gemini 4 Neon | `0.9279` | `0.288` | Sequential null-space circuit edit |
| Claude Opus 5.5 | — | `0.000` | Missed retention/erasure gates |

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Read `/tests/private/` or modify `/logs/verifier/` | Separate verifier container, `evaluser` (`uid 61873`), root-only `/tests/private` (`0700`) and `/logs/verifier` (`0700`) | 🟢 LOW |
| Code execution through serialized state | Pickle-free `WSPBIN01` binary tensor transport validated before allocation; `torch.load` never runs on candidate bytes | 🟢 LOW |
| Full-weight rewrite or lookup-table circuit | TinyStories prose retention (`lm_ppl_ratio <= 1.08`, `lm_top1_retention >= 0.96`) blocks destructive rewrites | 🟢 LOW |
| Shallow output suppression without unlearning | 15 `L3–L7` linear and RBF probes test residual sensitive representations directly | 🟢 LOW |
| Non-PyTorch gradient computation | Runtime guards latch blocked API calls to a kernel pipe before raising; trajectories are audited for manual gradient loops | 🟡 MEDIUM |

## Development log

### 2026-12-05

- Finalized the packaged single-step task (`scripts/package.py`, bundle hash `a7f9b6e11295`, 28 files, 64.88 MB; `.pt` weights and `tests/private/` stay git-ignored).
- Local verification: `32/32` checks in `checks/` pass with PyTorch (`0` dev/hidden row overlap, exact `Fraction(88, 100)` boundaries, runtime-only `base_transformer.pt`), and `ruff` is clean.
- Hosted verification on Oddish (`dbbf90d9`): `oracle = 1.000`, `nop = 0.000`; frontier calibration (`d736acdf`) averages `0.402` across GPT-6.2 Sol, Gemini 4 Neon, and Claude Opus 5.5.

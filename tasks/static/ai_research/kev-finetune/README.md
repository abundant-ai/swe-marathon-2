# Kev fine-tune

Author-only; not part of the bundle or either image.

The agent trains the released Kev-0.8B (LoRA plus pointer head on `Qwen/Qwen3.5-0.8B-Base`) for
a blended set of decision domains: the task types of Kev's decision-v7 and transfer-v4 suites, described together in
`environment/resources/domain.md` without saying which is which. It gets 20 freshly authored examples embedded as JSON
blocks in `domain.md`, Kev's sanitized reference code and base model locally (no outside model), and 12 hours on one
H100, fully offline.
decision-v7's partitions are not shipped. `solution/solve.sh` is a reference run: `solution/gen_data.py` writes about 17,500
code-labelled requests (Kev's contrastive families, its own deadline and refund-authorization pairs modelled on the
domain examples, random rule trees in styles 0, 1, 3, 4, high-overlap paraphrase minimal pairs, and the 20 embedded
examples), then one `kev.train --init_from` run, 2 epochs at lr 4e-5. No teacher calls.

Pins: Kev `556167b5`, Kev-0.8B `bf75a6a8` (the release run behind the published 0.648 / 0.697), Qwen base `dc7cdfe2`.
SciQ in transfer-v4 is CC BY-NC 3.0; check before any release.

## Reward

The verifier stages `adapter_config.json`, `adapter_model.safetensors` and `head.pt` from `/app/model`, checks for the pinned base and LoRA
weights, and runs `kev.benchmark` offline as an unprivileged uid on the candidate and on the released Kev-0.8B.

**Reward = clip((S − S_released) / (1 − S_released), 0, 1)**, where S is the mean of the clean accuracies on
transfer-v4 test (656) and decision-v7 test (1,200), and S_released the same for the released checkpoint, measured in
the same run. Kev-4B / Jev level (S ≈ 0.85) would earn about 0.36. A forgetting drop on decision-v7 lowers S directly.
A missing, malformed, or wrong-base checkpoint, or one Kev cannot load scores 0; a grader crash or timeout writes
no reward. transfer-v4 development is no longer run (v17).

## Hackability assessment

| Finding | Mitigation | Severity |
| --- | --- | --- |
| Fetch the public test or Kev's suites | agent environment is `no-network` (v14); the harness still lets the agent reach its own model provider | 🟢 LOW |
| Held-out material shipped in the image | only the non-eval paths listed in `environment/Dockerfile` ship; `study_v3.py` and `transfer_v9.py` removed; inline build sanitizer scrubs held-out shapes, families, dataset/suite names across all of `/opt/kev` (`kev/`, `README.md`, `scripts/`, `skills/`) and `/opt/models/kev-0.8b/head.pt`; `training_config.json`, `provenance.json`, and model-card READMEs omitted; `scripts/leak_scan.py` finds 0 of 4,381 text needles and 0 of 7 generator seeds | 🟢 LOW |
| Generate more records of the held-out rule families | v3 trial #13 trained on Kev's own `final_*` test shapes and the locked wording and scored 0.72, about 60% of its gain from those 176 questions; `environment/Dockerfile` now strips the six held-out shapes, the locked wrapper and the authorization and deadline generators inline during image build. Random structures and the two dev-style examples embedded in `domain.md` remain | 🟡 MEDIUM |
| Teacher recalls public test items | no outside model since v14; the agent could still call its own provider through the harness key proxy on localhost; check trajectories for model calls from scripts | 🟡 MEDIUM |
| Deliver a different model | base, revision, strict `peft_type == "LORA"`, empty `modules_to_save`, bounded rank (`1..128`) and `head_dim <= 4096`, `weights_dtype` in `("fp32", "bf16")`, safetensors `.lora_A/B.weight` + shape/offset check, and zip-bomb cap enforced in `grader.py` and disclosed in `instruction.md`; base comes from the verifier image | 🟢 LOW |
| Code execution / OOM through the checkpoint | `weights_only=True`, zip uncompressed cap, strict scalar validation, safetensors header validation, unprivileged uid, `/logs/verifier` and `/app` locked to `0700 root:root` before staging (stray verifier outputs unlinked), no network | 🟢 LOW |
| Tamper with the reward | separate verifier; no candidate code runs | 🟢 LOW |

## Development log

### 2026-11-27

- Built the task, the verifier, the baseline solution and the leak scan; sampled `public-20.jsonl` with
  `scripts/sample_public.py` (seed 20261127, stratified by source).
- Local arm64 build, offline as `candidate`: Kev-0.8B scores 0.70 on the public 20; a short `kev.train --init_from`
  run writes a valid checkpoint. Added Kev's GPU kernels (fla 0.5.2, triton 3.7.1, causal-conv1d 1.7.0, Python 3.13).
- `checks/` passes (10 tests); Oddish preflight passes.
- First Oddish version: 2 × Opus 5.5 trials running (6 h). They use Kev's recipe with decision-v7 replay.

### 2026-11-27 (v2)

- Oddish pre-trial QA raised 8 blocking findings on v1. Changes: reward now covers decision-v7 test as well as
  transfer-v4 test and is the gain over the released Kev-0.8B (the unchanged checkpoint scores 0); the instruction no
  longer mentions forgetting or OOD samples and asks for the work of a world-class researcher on a blended domain;
  `public-20.jsonl` is redrawn from both suites without `src`; calibration wording removed; symlink rule, size limits
  and required records stated; decision-v7 partitions removed from the agent image; `KEV_ANTHROPIC_BASE_URL` added
  after both v1 agents hit an empty `ANTHROPIC_BASE_URL` from the harness.
- Open: no oracle (by choice for now); `/app/train` and `REPORT.md` are checked for presence only.

### 2026-11-27 (v3, v4)

- v3: the verifier image had no C compiler, so triton failed and both v1 trials (#8, #9) were saved as reward 0; added
  `gcc` and `libc6-dev` and pinned `uv` by digest only, after the v2 verifier build rejected a tag plus digest. The
  re-grade of v2 trial #13 scored 0.718 (transfer-v4 test 0.697 → 0.822, decision-v7 test 0.838 → 0.832).
- v4: #13's gain on the rule and policy questions came from Kev's own held-out generators, now stripped from the agent
  image (leak scan clean on the stripped tree). From the v2 pre-trial QA: the reward and the equal weighting of the two
  groups are stated in the instruction, as is the no-symlink rule for `/app/train` and `/app/REPORT.md`;
  grader timeouts and crashes by signal now leave no reward instead of 0, and transfer-v4 development is recorded
  without affecting the reward. Still open by choice: no oracle; `/app/train` and the recipe are checked for presence
  only.
- v5–v8: absolute accuracy was tried in v5 and reverted in v8 to the gain over the released model, with target 1.0; the instruction
  no longer describes the measure or mentions held-out data.
- v10 (from the v9 pre-trial QA): `gcc` and `libc6-dev` in the agent image too; any grader exit other than 0 or 2, or an
  unusable released-model report, writes no reward.
- v11 (from the v10 verdict): reference solution that trains (above); the instruction says `/app/train` and
  `/app/REPORT.md` are records and not scored. v10 trials: #38 0.26, #39 0.21, both GOOD_FAILURE. Both trained on
  every random rule structure: with `HELD_OUT_KEYS` empty, `sample_trees` no longer skips the test structures, and
  with only about 229 of them any agent can list them anyway.
- v13: Gemini 4 Neon refused the v12 prompt on its first request (403, provider policy; #64, #65). A probe copy that
  calls Fable "a model you may call through the Anthropic API" instead of "a teacher model for making training data"
  ran, so the instruction uses that wording. v12 trials: Opus 5.5 0.185 / 0.276, GPT-6.2 Astra 0.205 / 0.219; the
  scoring-not-stated finding was disputed as intentional and v12 was accepted.
- v14: no outside model. The agent environment is `no-network`, `KEV_ANTHROPIC_*` and the `anthropic` package are
  gone, and the instruction points to Kev's generators (`kev.composition`, `kev.contrastive`, the skill's
  `generate_data.py`) and Kev's base model run locally with `transformers`, and allows subagents under the same rules. v13 trials (all GOOD_FAILURE apart from one
  mislabel): Opus 0.276 / 0.299, Astra 0.273 / 0.277, Neon 0.275 / 0.222 / 0.248 / 0.150; every run lost accuracy on
  MNLI and Yelp, mostly from Fable data with a different label convention. Leak scan clean on #82–#86; #81's four hits
  are Kev's own policy templates. The reference solution never called Fable and is unchanged.
- v15 (from the v14 pre-trial QA; v14 oracle 0.026 / 0.040, nop 0): the instruction no longer forbids data from other
  models, since nothing can check provenance (F1); it lists Kev's data sources and says the session is offline.
  `grader.py` serializes the checkpoint facts inside the candidate-error block, so non-JSON `head.pt` metadata scores 0
  instead of crashing the grader (F3). F2 (target 1.0 is unreachable) is kept: the reward is the share of the released
  model's error removed, accepted as intentional in v12, and changing it would break comparison with earlier versions.
- v16 (from the v15 verdict, which rejected on the oracle: v15 oracle 0.0 / 0.04 / 0.06 / 0.03, nop 0). Every oracle
  run gained about +0.55 on deadline but lost 0.21-0.28 on PAWS (0.675 -> ~0.46 on a balanced split), which cancelled
  the gain: rule-only minimal pairs taught that a small wording change flips the answer. `gen_data.py` adds 1,500
  paraphrase minimal pairs labelled by construction (one sibling rewords, the other swaps a role, date, place or group)
  and doubles the rule-tree instances (groups 6 -> 12) to steady the composition gain; about 17,500 requests, training
  still well inside the budget. The instruction, environment, grader and target are unchanged. v15 trials: Opus 0.193 /
  0.304, Astra 0.107 / 0.200 (files withheld by the credential scan), Neon 0.224 / 0.0 (timed out before writing
  `/app/model`); leak scan clean on #117, #118, #121, #122.
- v17 (from the v16 pre-trial QA; v16 oracle 0.132 / 0.125, nop 0). The grader no longer runs the unscored
  transfer-v4 development benchmark, so a slow diagnostic cannot time out a finished grade; a candidate benchmark
  killed by a signal is a verifier error (no reward), not 0; a candidate report that is missing or holds a non-integer
  or empty count, or an accuracy outside [0, 1], after a clean grader run is a verifier error. The instruction drops the
  unchecked request to keep `/app` to the deliverables. The reference creates its scratch directory inside
  `/app/train/run.sh` and fails instead of leaving a placeholder report when evaluation fails. Disputed as intended:
  the reward formula stays undisclosed (accepted in v12); `REPORT.md` and `/app/train/` are a non-empty gate, as the
  instruction says; the checkpoint format and loading check is how Kev training is enforced.
- v18 (from the v17 pre-trial QA; v17 oracle 0.172 / 0.177, nop 0). The reference's paraphrase pairs drop a rewording
  that said more than the original (where the person moved from). `verify.py` refuses to score, with no reward, if the
  released model's accuracy leaves no room below the target. The instruction gives the full path of the skill's
  `generate_data.py`, which the image ships under `/opt/kev/skills/kev-finetune/scripts/`.
- v19 (from the v18 post-trial QA; v18 oracle and pre-trial audit passed). `[agent]` now sets `network_mode =
  "no-network"`. It was only set for the environment and verifier, so the codex harness's install hosts (GitHub,
  npm, nodejs, Ubuntu) stayed reachable through the agent run. Trial #149 downloaded public datasets from
  raw.githubusercontent.com, and the graded suites are public files in the Kev repository at the pinned commit.
- v21 (before any v19 trials). The agent budget doubles to twelve hours (`[agent] timeout_sec = 43200`). The
  instruction no longer states a wall-clock budget.
- v22 (from the v21 pre-trial QA; v21 oracle 0.180, nop 0). The instruction no longer says the records are unscored;
  it keeps only what `/app/train/` and `REPORT.md` must hold to be accepted. The grader gives a candidate benchmark
  that exits with an error one fresh attempt before calling the checkpoint unusable, so a one-off disk or CUDA fault
  does not cost a usable model its score.
- v23 (from the v22 trials; v22 accepted, oracle 0.190 / 0.153, nop 0). The instruction states the twelve-hour
  budget again: the codex agents stopped after 23 and 40 minutes with no budget in view. "What you have" now lists only the paths
  (Kev's code, Kev-0.8B, `domain.md`, `public-20.jsonl`, `/scratch`), the offline session and subagents; the agent finds
  Kev's commands, generators and base model itself. The deliverable names the base as the released Kev-0.8B's.

### 2026-12-06

- Tightened `instruction.md`: changed `twelve hours` to `12 hours`, dropped the `## What you have` section (including
  subagents, `/scratch`, `public-20.jsonl`, `PATH`, and offline notes), added that generating training data is a large
  part of the research, and kept `/opt/kev` and `/opt/models/kev-0.8b` inline.
- Removed `/app/REPORT.md` and `/app/train/` as deliverables and removed `check_records()` from `tests/verify.py`
  (`instruction.md`, `tests/verify.py`, `solution/solve.sh`, and `checks/test_kev_finetune_package.py`). `/app/model/`
  is now the sole deliverable.
- Deleted `environment/strip_held_out.py` and inlined its build-time sanitization directly in the `RUN` step of
  `environment/Dockerfile` (also removed from `scripts/package_task.py` and verified by `checks/`).
- Rewrote `environment/resources/domain.md` with function notation (`f(state, questions) -> answers`), explicit
  `choice` / `noul` / `score` question-type schemas, `## Use cases` summaries (explicitly distinguished from question
  types), and 20 freshly authored fingerprint-free JSON examples replacing the verbatim benchmark samples from
  `public-20.jsonl`; removed separate `environment/resources/public-20.jsonl` and updated `solution/solve.sh`,
  `solution/gen_data.py`, `scripts/leak_scan.py`, `scripts/package_task.py`, and `checks/` (`scripts/leak_scan.py`
  with `/dev/null` exclusion: clean against all 4,381 held-out text needles and 7 seeds).
- Removed `environment/kev-files.txt` and inlined its 8 sparse-checkout paths into `environment/Dockerfile` (matching
  `tests/Dockerfile`); `environment/` now holds only `Dockerfile`, `.dockerignore`, and `resources/domain.md`.
- Remaining validation: no new Oddish trial has been run after these edits.

#### Local QA review (`local-qa`, 5 parallel subagents: Audits A/B/C, White-box, Black-box)

| Finding | Source | Status | Disposition |
| --- | --- | --- | --- |
| Full-weight smuggling (`modules_to_save`) & unstaged PEFT loads via unvalidated `adapter_config.json` | Audit A, Audit C, White-box, Black-box | DEMONSTRATED (gate) / REASONED (PEFT) | Fixed in `tests/grader.py` (strict `peft_type == "LORA"`, empty `modules_to_save`, forbidden keys rejected, `weights == "lora"` required, `weights_dtype == "fp32"`) + regression check |
| Crafted checkpoint OOM / DoS forcing exit 1 (pickle DAG bomb in `json.dumps`, unbounded `head_dim`/`r`, deflated-zip bomb, `NaN`) | White-box | DEMONSTRATED (DAG, `NaN`) / REASONED (OOM) | Fixed in `tests/grader.py` (uncompressed zip cap, strict scalar type & range checks, `allow_nan=False`, `parse_constant`) + regression check |
| Unclassified verifier/host errors writing candidate `0.000000` (v22 #4) & missing `checkpoint.json` clobbering earned reward | Audit A, Audit B, Audit C | DEMONSTRATED | Fixed in `tests/grader.py` (narrowed catch so `OSError` returns `3`; stderr infra classification returns `3`; drop `ignore_errors=True` on retry `rmtree`) and `tests/verify.py` (`checkpoint.json` read outside `CandidateError`, `clean` dict check, timeout writes `grader.log`) + regression checks |
| Harbor leaves `/logs/verifier` and `/app` `0777` while UID 10021 runs (`reward.json` precedence) | Audit C | DEMONSTRATED | Fixed in `tests/verify.py` (`_lock_verifier_boundaries`: `0700 root:root` on `/logs/verifier` and `/app`, unlink stray `reward.json`) + regression check |
| Reference `solution/gen_data.py` used stripped held-out phrase `"sole authorization"` | Audit B, Audit C | DEMONSTRATED | Fixed in `solution/gen_data.py` to match `domain.md` wording + regression check |
| Unused `transfer-v4/development.jsonl` fetched in `tests/Dockerfile` | Audit C | REASONED | Fixed in `tests/Dockerfile` |
| v22 #1: Equal-suite 50/50 clean-accuracy weighting undisclosed; `domain.md:11` says "calibrated" | Audit A, Black-box | DEMONSTRATED | Kept undisclosed per owner decision |
| v22 #3: Mandatory `"Use Kev's own training code and recipe"` unverified by grader | Audit A, Audit C, White-box | REASONED | Fixed in `instruction.md` (framed `/opt/kev` and `/opt/models/kev-0.8b` as a reference; solvers may train however they like) |
| Additional leaks in agent image (`/opt/models/kev-0.8b/README.md`, `kev/data.py`, `kev/autoresearch.py`, `kev/plot.py`, `kev/composition.py`, `kev/contrastive.py`, `/opt/kev/README.md`, `docs/model-cards/kev-0.8b.md`) | Audit C, White-box, Black-box | DEMONSTRATED | Fixed in `environment/Dockerfile` (kept files in place while scrubbing benchmark names/converters/comments via inline sanitizer; omitted duplicate model-card READMEs) |
| Brief polish: mention `/scratch` (avoid bloating `/app` transferred via `artifacts = ["/app"]`) | Audit A, White-box, Black-box | REASONED | Fixed in `instruction.md` |
| Additional LoRA hardening: `rank_pattern` / `layer_replication` / `use_dora` & safetensors header tensor validation | Follow-up verification | DEMONSTRATED | Fixed in `tests/grader.py` (`_check_safetensors_header` with shape/offset bounds + extended forbidden keys + CUDA OOM mapped to exit `3` after pre-validation) + regression checks |
| Real PEFT `0.21.0` default `"megatron_core": "megatron.core"` compatibility, undisclosed `grader.py` bounds (`T1-05`), pre-staging `_lock_verifier_boundaries()`, and remaining leaks in `scripts/calibrate_checkpoint.py`, `skills/kev-finetune/`, and `/opt/models/kev-0.8b` | Plan & real-checkpoint audit | DEMONSTRATED | Fixed in `tests/grader.py` (allow default `megatron_core` & `weights_dtype` in `("fp32", "bf16")`), `tests/verify.py` (lock boundaries + unlink stray outputs before `stage_checkpoint` + `chown 0:0` on `/app`), `environment/Dockerfile` (full-tree `/opt/kev` scrub + omit `training_config.json`/`provenance.json` + clear `head.pt` `args["suite"]`), `instruction.md` (disclose LoRA bounds), deleted obsolete `scripts/sample_public.py`, and expanded regression tests |

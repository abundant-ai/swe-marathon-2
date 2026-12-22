# Task-level CUA QA (`cua.qa`)

`cua.qa` runs an independent pre-trial review and task-level calibration for a CUA task. It lives outside the `cua_verifier` eval wheel and imports the production Explorer, Judge and executor directly.

## Usage

Run from the repository root with any installed Pydantic AI model (`openai-codex:<model>`, `anthropic:<model>`, `openai:<model>`, `google-gla:<model>`; for Claude Code subscriptions, add `--with 'pydantic-ai-slim[claude-agent]==2.83.0'` before `python`):

```bash
# Fast static contract & coverage review (no Docker required)
uv run --project cua --frozen python -m cua.qa check tasks/static/app_clone/gmsh-rebuild \
  --model "$MODEL" --review-only

# Full parallel desktop review + Explorer/Judge calibration
uv run --project cua --frozen python -m cua.qa check tasks/static/app_clone/gmsh-rebuild \
  --model "$MODEL" --reference-image "$IMAGE" --concurrency 3 --minutes 45

# Score saved reward-details.json reports from local runs or Oddish trials
uv run --project cua --frozen python -m cua.qa check tasks/static/app_clone/gmsh-rebuild \
  --calibrate-only --cases /tmp/labels.jsonl --baseline /tmp/before.json
```

Set `CUA_QA_MODEL` and `CUA_QA_IMAGE` to omit `--model` and `--reference-image` on repeated runs.

## How the two stages work

1. **Stage A — Review & Coverage (parallel):**
   - **Coverage discovery** audits `instruction.md`, all CUA rubrics, all deterministic tests under `tests/`, and (with `--reference-image`) boots an isolated `--network=none` reference desktop to check menus, dialogs, shortcuts, uncovered workflows and optional `gcovr` line/function/branch coverage. Missing required workflows and unsupported graded demands automatically fail review.
   - **Reference session traversal** runs rubric sessions in parallel (`--concurrency`, default `3`), each in its own fresh `--network=none` container, exercising every criterion, capturing content-addressed screenshots, testing deterministic helpers if present, and proposing working + localized defective variants (and optional paired `injection_pair` controls) for Stage B.
   - Sessions are cached by `(image, shared_exec_sha, session_rubric, params, model)`. Editing one session TOML only re-runs that session; editing a launcher, reset script, context, helper, fixture or solution invalidates all affected sessions and variants. Pass `--fresh` for an uncached final run.
2. **Stage B — Calibration:**
   - Executes working, defective and injection-control variants through the real `PydanticAiExplorer` and `MultimodalJudge` (or scores saved `reward-details.json` reports via `--cases`, supporting both full-task and single-session reports).
   - Computes defect-positive FP, FN, Precision, Recall, F1, exact grade accuracy and injection-pair agreement.

## Gate rules and exit codes

`Review` and `Calibration` report separate statuses so a task can pass pre-trial review (`Review: PASS`, `Calibration: INCOMPLETE`) before its first Oddish upload:

| Exit | Overall | Meaning |
| --- | --- | --- |
| `0` | `PASS` | All active stages passed. Warnings stay visible without blocking `PASS`. Scoped `--criterion` runs are explicitly labeled as partial scope. |
| `1` | `FAIL` | Invalid rubric, open `must_fix` finding, missing/unsupported workflow, helper mismatch, calibration FP/FN or injection shift. |
| `2` | `INCOMPLETE` | Timeout, missing reference observation, missing working/broken calibration pairs, or blocked run. Rerun against the same `--report` directory to resume. |

Reports are written to `TASK/experiment/cua-qa/` (or `--report DIR`) as `report.md` and `report.json`. Open `must_fix` findings carry forward across reruns until verified fixed.

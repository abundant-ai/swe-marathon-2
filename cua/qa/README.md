# Task-level CUA QA (`cua.qa`)

`cua.qa` runs an independent pre-trial review and task-level calibration for a CUA task. It lives outside the `cua_verifier` eval wheel and imports the production Explorer, Judge and executor directly.

## Usage

Run from the repository root with any Pydantic AI model (`openai-codex:<model>`, `claude-agent:<model>`, `anthropic:<model>`, `openai:<model>`, etc.):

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
   - **Coverage discovery** audits `instruction.md`, all CUA rubrics, all deterministic tests under `tests/`, and (with `--reference-image`) boots an isolated `--network=none` reference desktop to check menus, dialogs, shortcuts, uncovered workflows and optional `gcovr` line/function/branch coverage.
   - **Reference session traversal** runs rubric sessions in parallel (`--concurrency`, default `3`), each in its own fresh `--network=none` container, exercising every criterion, capturing content-addressed screenshots, testing deterministic helpers if present, and proposing working + localized defective variants for Stage B.
   - Sessions are cached individually by `(image, session_rubric, params, model)`. Editing one session only re-runs that session instead of discarding untouched sessions. Pass `--fresh` for an uncached final run.
2. **Stage B — Calibration:**
   - Executes working and localized defective variants through the real production `PydanticAiExplorer` and `MultimodalJudge` (or scores saved `reward-details.json` reports via `--cases`), computing defect-positive FP, FN, Precision, Recall, F1 and exact grade accuracy.
   - Each variant is cached by its own session rubric and setup; interrupted attempts are moved aside so resumed runs stay clean.

## Gate rules and exit codes

`Review` and `Calibration` report separate statuses so a task can pass pre-trial review (`Review: PASS`, `Calibration: INCOMPLETE`) before its first Oddish upload:

| Exit | Overall | Meaning |
| --- | --- | --- |
| `0` | `PASS` | All active stages passed. Warnings stay visible in the report without blocking `PASS`. |
| `1` | `FAIL` | Invalid rubric, open `must_fix` finding, helper mismatch, or calibration FP/FN mismatch. |
| `2` | `INCOMPLETE` | Timeout, missing reference observation, missing working/broken calibration pairs, or blocked run. Rerun against the same `--report` directory to resume. |

Reports are written to `TASK/experiment/cua-qa/` (or `--report DIR`) as `report.md` and `report.json`. Open `must_fix` finding IDs carry forward across reruns until verified fixed.

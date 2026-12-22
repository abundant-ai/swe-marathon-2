# Task-level CUA QA (`cua-verify check`)

`cua-verify check` runs an independent pre-trial review and task-level calibration for a CUA task using the production Explorer, Judge and executor directly.

```text
cua-verify lint      # Validate rubric syntax
cua-verify check     # Review and calibrate a task
cua-verify run       # Grade a submission
cua-verify rejudge   # Regrade saved evidence
```

## Quick start

From the repository root, build the task's verifier Docker image (`TASK/tests/Dockerfile`, or `TASK/environment/Dockerfile` if the task has only one) and configure your model once:

```bash
task=tasks/static/app_clone/gmsh-rebuild
docker build -t gmsh-verifier "$task/tests"

export CUA_QA_MODEL="openai-codex:<model>"   # or anthropic:<model>, openai:<model>, google-gla:<model>
export CUA_QA_IMAGE="gmsh-verifier"
```

With the CLI installed (`uv tool install -e ./cua`), run `cua-verify check "$task"` from anywhere (or from this checkout without installing, prefix with `uv run --project cua --frozen`):

```bash
# Full gate: parallel reference review + coverage discovery + Explorer/Judge calibration
cua-verify check "$task" --params /path/to/params.json

# Or without --params for tasks with static rubrics
cua-verify check "$task"
```

Common options:

```bash
cua-verify check "$task" --review-only                   # Stage A only (fast check without calibration)
cua-verify check "$task" --calibrate-only                # Stage B only (rerun calibration or score --cases)
cua-verify check "$task" --criterion onelab_parameters   # Scope to one criterion while debugging
cua-verify check "$task" --fresh                         # Ignore cached sessions/variants for a clean pass
cua-verify check "$task" --calibrate-only --cases /tmp/labels.jsonl --baseline /tmp/before.json
```

All flags can also be passed explicitly (`--model`, `--reference-image`, `--concurrency 3`, `--minutes 45`, `--params`, `--challenges`, `--report`, `--json`). For Claude Code subscriptions, run `uv run --project cua --frozen --with 'pydantic-ai-slim[claude-agent]==2.83.0' cua-verify check ...`.

## How the two stages work

1. **Stage A — Review & Coverage (parallel):**
   - **Coverage discovery** audits `instruction.md`, all CUA rubrics, all deterministic tests under `tests/`, and (with `--reference-image`) boots an isolated `--network=none` reference desktop to check menus, dialogs, shortcuts, uncovered workflows and optional `gcovr` line/function/branch coverage. Missing required workflows and unsupported graded demands automatically fail review.
   - **Reference session traversal** runs rubric sessions in parallel (`--concurrency`, default `3`), each in its own fresh `--network=none` container, exercising every criterion, capturing content-addressed screenshots, checking deterministic comparators/flakiness, and proposing working + localized defective variants (and optional paired `injection_pair` controls) for Stage B.
   - Sessions are cached by `(image, shared_exec_sha, session_rubric, params, model)`. Editing one session TOML only re-runs that session; editing a launcher, reset script, context, helper, fixture or solution invalidates all affected sessions and variants. Pass `--fresh` for an uncached final run.
2. **Stage B — Calibration:**
   - Executes working, defective and injection-control variants through the real `PydanticAiExplorer` and `MultimodalJudge` (or scores saved `reward-details.json` reports via `--cases`, supporting both full-task and single-session reports).
   - Computes defect-positive FP, FN, Precision, Recall, F1, exact grade accuracy and injection-pair agreement.

## Gate rules and exit codes

`Review` and `Calibration` report independent statuses (and `review_mode: static | desktop`). Running without `--reference-image` can only pass `--review-only` (`STATIC REVIEW PASS`) and never clears a full task gate (`OVERALL PASS` requires desktop evidence and passing calibration, locally with `--reference-image` or on Oddish).

| Exit | Overall | Meaning |
| --- | --- | --- |
| `0` | `PASS` | All active stages passed (with desktop evidence for full runs). Warnings stay visible without blocking `PASS`. Scoped `--criterion` runs are explicitly labeled as partial scope. |
| `1` | `FAIL` | Invalid rubric, open `must_fix` finding, missing/unsupported workflow, calibration FP/FN or injection shift. |
| `2` | `INCOMPLETE` | Missing `--params`, missing desktop evidence on a full run, timeout, missing reference observation, missing working/broken calibration pairs, or blocked run. Rerun against the same `--report` directory to resume. |

Reports are written to `TASK/experiment/cua-qa/` (or `--report DIR`) as `report.md` and `report.json`. Open `must_fix` findings carry forward across reruns until verified with `retest` evidence.

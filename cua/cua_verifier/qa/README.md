# Unified Task QA (`task-verify check`)

`task-verify check` runs an independent 4-gate pre-trial QA pipeline for both **deterministic/CLI tasks** (without `tests/cua/`) and **GUI/CUA tasks** (with `tests/cua/`). (`cua-verify check` remains available as an alias.)

```text
task-verify check    # Comprehensive pre-trial task QA (deterministic + GUI tasks)
task-verify dispute  # Dispute (or withdraw a dispute on) a non-preflight finding
cua-verify lint      # Validate GUI rubric syntax
cua-verify run       # Grade GUI submissions
cua-verify rejudge   # Regrade recorded GUI evidence
```

## Quick start

Configure your model once (and a local verifier Docker image when checking a GUI/CUA task):

```bash
export TASK_QA_MODEL="openai-codex:<model>"   # or anthropic:<model>, openai:<model>, google-gla:<model>

# Deterministic / CLI task (no CUA rubric/sessions; no --reference-image required)
task-verify check tasks/static/app_clone/kicad-rebuild

# GUI / CUA task (full 4-gate check with isolated reference desktop)
docker build -t gmsh-verifier tasks/static/app_clone/gmsh-rebuild/tests
export TASK_QA_IMAGE="gmsh-verifier"
task-verify check tasks/static/app_clone/gmsh-rebuild --params /path/to/params.json
```

Focused gate modes and common options:

```bash
task-verify check "$task" --preflight-only                # Gate 1 only ($0 LLM cost)
task-verify check "$task" --review-only                   # Gates 1–3 without CUA calibration
task-verify check "$task" --calibrate-only                # Gate 4 only (--cases, --challenges or cached plans)
task-verify check "$task" --criterion onelab_parameters   # Scope review/calibration to one CUA criterion
task-verify check "$task" --fresh                         # Ignore cached audit/coverage/sessions/variants
task-verify check "$task" --calibrate-only --cases /tmp/labels.jsonl --baseline /tmp/before.json
```

All flags can also be passed explicitly (`--model`, `--reference-image`, `--concurrency 3`, `--minutes 45`, `--params`, `--challenges`, `--report`, `--json`). Legacy `CUA_QA_MODEL` / `CUA_QA_IMAGE` environment variables continue to work as fallbacks.

## The 4 independent gates

1. **Gate 1 — Preflight (`preflight`, deterministic, $0 LLM cost):**
   - `cua_lint`: validates `tests/cua/` TOML rubrics when present; `SKIPPED` on CLI-only tasks.
   - `reference_key`: verifies `tests/**/reference.sha256` matches `solution/*reference*key*` (or `.reference-key`) when configured.
   - `dockerfile_sanity`: parses `environment/Dockerfile` and `tests/Dockerfile` (if present) and checks local `COPY` sources against their build context.
   - `packaging`: advisory check that warns (non-blocking) when local caches (`.ruff_cache/`, `.pytest_cache/`, `__pycache__/`, `.DS_Store`) or authoring provenance (`README.md`, `scripts/`, `checks/`, `experiment/`, `review/`, `.gitignore`, `tests/test_*_qa.py`) should be stripped before upload (ignoring the active `--report` directory).
   - `unit_tests`: discovers and runs bundled `tests/test_*.py` / `checks/test_*.py` inside an isolated `--network=none` Docker container (`/task:ro`, `--memory=2g --cpus=2`, using `--reference-image` when provided or `TASK_QA_PYTHON_IMAGE` / `CUA_QA_PYTHON_IMAGE` / `python:3.13-slim`), distinguishing missing container dependencies or unavailable Docker (`SKIPPED`) from genuine test failures (`FAIL`). Never executes untrusted task tests on the host interpreter.

2. **Gate 2 — Verifier Code & Comparator Audit (`audit`):**
   - Bounded agent (~40 requests) reading task files and executing Python probes (`run_python`) inside one long-lived isolated `--network=none` Docker container (`/task:ro`, writable tmpfs `/work`, 20s per-probe timeout, no host environment or host secrets; task-local files inside `/task` remain readable to tests/probes). Each probe is sequentially numbered (`[probe #1]`, `[probe #2]`, …) and recorded in `audit.json` (`probes`).
   - **Per-finding reproduction proof binding:** every open `must_fix` finding and every `fixed` finding (`AUD-*`, `stage="audit"`) MUST cite its own dedicated executed probe ID(s) in `repro_probes` along with observed output proving a material false pass, clean-room false fail, or oracle/NOP/crash defect. Speculative or cosmetic issues stay `warning`.
   - Always runs a full bounded audit across the task's verifier modules (rechecking any open `AUD-*` findings from an earlier report in the same `--report` directory and preserving their IDs; pass `--fresh` to ignore cached results, or use a new `--report` directory for a clean-slate run). Results cache in `<report>/audit/<hash>/audit.json`.

3. **Gate 3 — Review & Coverage (`review`):**
   - **Coverage discovery** audits `instruction.md`, deterministic tests under `tests/`, and CUA rubrics (if present), classifying workflows as `core` vs `secondary`. Missing `core` workflows and unsupported graded demands fail review; missing `secondary` workflows stay visible as warnings.
   - **Reference session traversal** (CUA tasks with `--reference-image`) runs rubric sessions in parallel (`--concurrency`, default `3`) inside fresh `--network=none` containers, capturing content-addressed screenshots and proposing working + localized defective variants for Gate 4.

4. **Gate 4 — Calibration (`calibration`, CUA tasks):**
   - Executes working, defective, and `injection_pair` variants through the production `PydanticAiExplorer` and `MultimodalJudge` (or scores saved `reward-details.json` reports via `--cases`).
   - Automatically `SKIPPED` on CLI-only tasks (so CLI-only tasks achieve `OVERALL PASS` without `--reference-image`).

## Gate rules and exit codes

All 4 gates report independent statuses (`preflight_status`, `audit_status`, `review_status`, `calibration_status`). For CUA tasks, running without `--reference-image` can only pass focused runs (`--preflight-only`, `--review-only`) and never clears a full CUA gate. For CLI-only tasks, `--reference-image` is not required for `OVERALL PASS`.

| Exit | Overall | Meaning |
| --- | --- | --- |
| `0` | `PASS` | All active gates passed (with desktop evidence for full CUA runs). Warnings stay visible without blocking `PASS`. |
| `1` | `FAIL` | Any active gate failed (preflight error, invalid rubric, open `must_fix` audit/review finding, missing core/unsupported workflow, or calibration FP/FN/injection shift). |
| `2` | `INCOMPLETE` | Blocked run, timeout, missing `--params` or desktop evidence on a full CUA run, or incomplete audit/coverage/sessions/pairs. Rerun against the same `--report` directory to resume. |

Reports are written to `TASK/experiment/task-qa/` (or `--report DIR`) as `report.md` and `report.json`. Open `must_fix` findings carry forward across reruns until verified with `retest` evidence or explicitly disputed by a human reviewer.

## Disputing false positives or architectural exceptions

Mirroring Oddish's `oddish qa vote ... disagree`, a reviewer can explicitly dispute an open `must_fix` audit or coverage/review finding with a recorded justification:

```bash
task-verify dispute "$report_dir" AUD-003 --reason "Expected architectural exception ..."
task-verify dispute "$report_dir" AUD-003 --withdraw
```

Disputes are stored in `<report>/disputes.json` and rendered transparently under `## Disputed (manually waived)` in `report.md` and `report.json` (never hidden). Once every remaining blocking audit/review finding is disputed, the verdict flips to `PASS (manually verified)` (exit `0`), and subsequent reruns skip retesting already-disputed IDs. `Preflight` and `Calibration` failures can never be disputed.

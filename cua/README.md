# Grading GUI workflows with CUA

Use `cua-verify` to grade interactions in a web or desktop app. For example,
have the computer-use agent (CUA) select a part and export it from the
toolbar. A parser can then check the exported file.

## How it works

```text
Sessions → Explorer → Evidence → Judge → CUA score ───┐
                                                      ├─→ Task reward
Programmatic checks ──────────────────────────────────┘
```

The task supplies the app, reset procedure and rubric. The Explorer drives
the app and records actions and screenshots. The Judge grades each criterion
from the action timeline and selected images. By default it cannot read the
Explorer's report. Enable [command output](#file-evidence) for any file
checks the Judge needs to see. The task decides how the CUA score
contributes to the final reward.

## Start with an existing task

Run this from the repository root. It checks the files without launching
the app or calling a model.

```bash
uv run --project cua --frozen cua-verify lint tasks/static/app_clone/openscad-rebuild
```

```text
OK: 9 session(s), 101 criteria
```

Open [the tabs session](../tasks/static/app_clone/openscad-rebuild/tests/cua/sessions/08-files-tabs.toml)
and find `files_tabs.2`. It asks the Explorer to open two files and cycle
tabs. The Judge needs to see which tab was selected before and after Ctrl+Tab.
A screenshot of three tabs alone cannot prove the shortcut works.

| When | What to do | What you get |
| --- | --- | --- |
| Designing a check | Ask your coding agent to use [cua-qa](../resources/skills/cua-qa/SKILL.md) on the task and reference app. | A workflow, expected effect and concrete ways to test it. |
| Check a trusted task | Run [cua-verify check](#check-a-verifier-before-a-trial). | A fresh Codex review, measured test results and fixes to verify. |
| Before upload | Ask for [local-qa](../resources/skills/local-qa/SKILL.md). Audit A includes the GUI review. | One report covering alignment, defects, adversarial attempts and gaps. |
| During a trial | The [task launcher](../tasks/static/app_clone/openscad-rebuild/tests/cua/cua_stage.sh) calls `cua-verify run`. | Traces, criterion verdicts and a CUA score. |
| After a trial | Ask for [cua-qa on the graded build](#review-a-trial), even if it earned full credit. | Which decisions the evidence supports and what to retest. |

During `local-qa`, inspect the frozen copy and saved traces. Skip the full
`check` command here because it starts a separate Codex review. List missing
live checks under **Gaps**.

Run [live calibration](../resources/requirement.md#llm-judges) separately.
For shared CUA, calibrate locally or on Oddish when creating a task and
after material changes. You can upload a new task to Oddish for calibration.
Before marking the verifier validated, record expected and observed grades
on trusted examples, both injection control outcomes and verified Logfire
traces. Custom judges require local calibration and trace validation before
the first upload and before running later versions on Oddish.

## Check a verifier before a trial

Run one command on a **trusted** task or step. Sign in with `codex login` first.

```bash
task=tasks/static/app_clone/calculix-rebuild
uv run --project cua --frozen cua-verify check "$task"
```

The command lints the rubric and starts an independent Codex review.
You do not need to write a test generator. If `checks/cua_check.py` exists,
the default CLI runs it as your user. Check the task README for dependencies.

The reviewer works in a temporary sandbox. It can send task files and
evidence to the model through your account. Use only material you can share.
Provide a runnable reference, launch instructions and any saved traces or
coverage profiles in the task's `experiment/`. The review budget defaults
to 30 minutes. Use `--review-minutes 60` for a larger task. For a Linux desktop, use the image option below.

### Exercise a reference desktop

Use a prepared, credential-free verifier image that contains the reference
app, Bash, Xvfb, xdotool, Python with Pillow and the task's dependencies.
Choose an image you trust. The checker never pulls an image or builds a task
Dockerfile. Use a model available to your account.

```bash
uv run --project cua --frozen cua-verify check "$task" \
  --reference-image "$IMAGE" --review-model "openai-codex:$MODEL" \
  --review-minutes 60
```

Each session starts in an offline container on X11 display `:99`. The
checker copies the brief, task configuration, environment, solution and
tests to `/task`. It skips `checks/cua_check.py`. It gives the reviewer a
shell inside the container and access to the desktop. Keep credentials,
the Docker socket and host directories out of the image.

The reviewer explores the reference and can propose paired cases. The
checker saves the plan before grading. It starts each variant on a fresh
desktop, runs the real Explorer and Judge on that session, and reads their
verdict for the labeled criterion. The reviewer, Explorer and Judge use
`--review-model` in separate calls. Budget for up to three concurrent
variants. Check the proposed defects and labels before trusting the metrics.

Rerun in the same report directory to resume. The checker prioritizes
untouched sessions. Changing task inputs, image ID, model, parameters or
review instructions starts a fresh review. A timeout leaves the action log
and an open gap.

### Repeat a known defect

To reuse an inspected plan, add `--challenges /private/challenges.json` to
the desktop command. Use `--params FILE` for any placeholders in the
session. Keep both files outside the uploaded task. For example, a task
with a launch script and a switch to disable saving could use this plan.

```json
{
  "setup": "cd /task/tests/cua && ./prepare-desktop",
  "cases": [
    {"case_id":"working", "criterion_id":"save", "expected":"pass", "basis":"The edit survives restart.", "variant": "./start"},
    {"case_id":"lost", "criterion_id":"save", "expected":"fail", "basis":"Save acknowledges the edit but drops it.", "variant":"./start --discard-saves", "mechanism":"persistence"}
  ]
}
```

Setup and the variant command run in the same Bash process and must return
once the app is ready. A nonzero exit blocks the case. The Explorer receives
the rendered session without the plan or expected grades. For tasks that
need shell tools, `allow` is a full-match command regex and `judge_output`
lists patterns for output the Judge may read. Both default to disabled.
Use the task's restrictions. The desktop check uses one rollout and one
Judge call per case. Record differences from the task's deployed models,
reset, display and retry settings.

On instrumented builds, set `gcovr_summary` to a command that flushes
reference counters and prints only `gcovr --json-summary` output. Keep
submission counters separate. The checker reports lines, functions and
branches for each case. It never adds overlapping runs. An absent profile
leaves source coverage unmeasured.

### Give the author one pre-trial report

The [reviewer](cua_verifier/prompts/pre-trial.md) checks the brief against
the reference and the whole test suite. It tries to earn credit with broken
behavior and checks that valid alternatives still pass. It records expected
grades first, then runs its own probes against actual checks in the sandbox.
The CLI matches labels to command results and computes the scores.
The reviewer chooses the cases and writes the probes. Inspect their logic
before treating a discrepancy as a confirmed defect.

The terminal shows progress on stderr, then every open finding title.
See `$task/experiment/cua-qa/report.md` for the evidence, fixes and untested
paths. The adjacent `report.json` includes the probe source and results.
Treat generated code as untrusted. The local Codex reviewer runs its probes
in its sandbox. Desktop probes run inside the container.
Use `--json` for the report on stdout or `--report DIR` for a private location.

- **Alignment** counts the effects the reviewer mapped to assertions.
  Coverage divides tested effects by tested plus missing effects. Fairness
  divides tested effects by tested plus unsupported demands. Inspect the
  mapping. Uncertain effects and unreviewed sessions are excluded from both
  estimates and keep the review open.
- **Exercise counts** use the full rubric as the denominator. A criterion
  needs measured working and defective examples for paired live coverage.
  The report also lists inspected criteria and distinct grading checks exercised
  with both a working and a broken case. Several criteria may share one check.
  One criterion may need several checks. Inspect the mapping in the report.
  A perfect fraction can still miss an entire workflow. Source coverage
  applies only to the named workload.
- **Accuracy** counts rejected valid cases (FP) and accepted defects (FN).
  Precision is the fraction of flagged defects that are real. Recall is the
  fraction of real defects caught. F1 is their harmonic mean. Blocked cases
  are excluded. A helper result says nothing about a live Judge decision.

| Exit | Full task review |
| --- | --- |
| 1 FAIL | Invalid rubric, measured mismatch or open must-fix finding. |
| 2 INCOMPLETE | Missing cases, unchecked criteria, blocked reference traversal, pending evidence, unresolved risks or unavailable reviewer. |
| 0 PASS | All identified checks exercised, all required evidence present and no unresolved findings. Desktop reviews also require paired live grades for every criterion. |

Use the [repair guide](../resources/skills/cua-qa/references/pre-trial.md#improve-a-verifier-during-authoring)
and rerun in the same directory. Missing retests and unresolved findings
carry forward. Before/after scores for generated probes require unchanged
labels, case IDs and probe source with no blocked cases. Keep new discoveries
separate from comparisons on a fixed set. The command never edits your task.

The full check reviews the verifier before a trial. Use its exit status
in a trusted pipeline for the exact task version under review. A failed
check requires a verifier fix or investigation. Do not give a solver zero
reward for a QA failure. Keep calibration runs available. After a trial,
[review real submissions](#review-a-trial) for weaknesses the planned cases missed.

### Test a change offline

```bash
uv run --project cua --frozen cua-verify check "$task" --quick
uv run --project cua --frozen cua-verify check "$task" --criterion hardcopy_graph
```

`--quick`, `--criterion` and `--cases` score test cases only. They never
start Codex or replace the task report. Use them for repeatable regression
tests. The offline check needs a task driver or saved grades.

Keep the optional driver (`checks/cua_check.py`) and private labels outside runtime packages. The driver runs the real
comparator or a focused probe and prints one JSON
object per line to stdout. Send diagnostics to stderr. For example, when a
defective export passes, the driver might print this row.

```json
{"case_id":"blank","criterion_id":"export.4","kind":"probe","expected":"fail","status":"pass","basis":"The exported drawing is empty."}
```

Use `kind: audit` for a structural or fixture check. An audit can fail the
check but cannot count as a measured grading decision. A probe measures
only the behavior it exercises. Label each working and broken case
**before** looking at the grade.

To compare saved task tests, run the same cases before and after the edit.

```bash
uv run --project cua --frozen cua-verify check "$task" --quick --json > before.json
# Edit the verifier, then compare the results.
uv run --project cua --frozen cua-verify check "$task" --quick --baseline before.json
```

You can also use a previous `report.json`. If you change the cases or
labels, rerun both versions.

### Score saved cases

With `--cases FILE`, the command reads labels and existing `reward-details.json`
reports instead of executing the driver. The reports can come from local
runs or downloaded artifacts. One line in the label file looks like this.

```json
{"case_id":"blank","criterion_id":"export.4","expected":"fail","basis":"Decoded PNG has no drawing.","report":"blank/reward-details.json"}
```

Paths are relative to the label file. Supply the full rubric used for the
report. The checker renders it with the recorded parameters and verifies
its digest. It cannot verify the build or the contents of the screenshots.
Regenerate evidence after changing the build, inputs or Explorer procedure.

| Exit | Offline case check |
| --- | --- |
| 0 PASS | Each selected criterion has both a working and a broken case at the same layer. All measured grades and audits agree with expectations. |
| 1 FAIL | The rubric is invalid or a measured result differs. |
| 2 INCOMPLETE | Cases, evidence or dependencies are missing, or the inputs are inconsistent. |

`--criterion` limits the report and can be repeated. A focused pass says
nothing about untested criteria. Missing evidence, excluded grades and
execution errors stay out of the confusion matrix. A known mismatch takes
priority over missing cases. In each layer, partial and fail both mean
a defect was flagged. A partial instead of a fail still fails the exact
grade check. See [cua-qa](../resources/skills/cua-qa/SKILL.md) for finding
new cases and reviewing what the metrics miss.

## Lint a rubric

The [PR check](../.github/workflows/cua-lint.yml) lints the whole task or step
when a file under `tests/cua/` changes. Changes to `cua/` or the workflow
check every task rubric. Pass a task or step directory as in the example above.

With the CLI installed from this checkout, run `cua-verify lint .` inside
the task. Lint reads `tests/cua/sessions/*.toml` or `tests/cua/*.toml`
and includes `tests/cua/context.md` when present.
The PR check also catches a missing file when `cua_stage.sh`
uses the standard `--context-file "$here/context.md"` argument. For custom
launchers, lint with the runner's exact `--rubric` and `--context-file`
arguments in place of the task directory.

All commands reject malformed placeholders. `lint` and `check` allow
unresolved keys when `--params` is omitted. Pass `--params params.json` to check
every key, or `--json` for machine-readable results. Lint exits 0 on success
and 1 for invalid input.

## Run locally with a subscription

The full `check` uses the Codex CLI for its independent review.
For live grading with `run` and `rejudge`, you can use a subscription
without an API key. Choose a model on your plan for `--explorer-model` or
`--judge-model`. During `run`, the Judge defaults to the Explorer's model.

| Subscription | Model ID | Authentication |
| --- | --- | --- |
| [Codex](https://pydantic.dev/docs/ai/models/openai-codex/) | `openai-codex:<model>` | `codex login` with ChatGPT and file-based credential storage |
| [Claude Code](https://pydantic.dev/docs/ai/models/claude-agent/) | `claude-agent:<model>` | `claude auth login` or set `CLAUDE_CODE_OAUTH_TOKEN` from [`claude setup-token`](https://code.claude.com/docs/en/authentication) |

For Claude Code, add `--with 'pydantic-ai-slim[claude-agent]==2.83.0'`
before `cua-verify` in the `uv run` command. Keep credentials out of task
images, submissions and the Explorer's shell. Packaged tasks may require
API keys. Validate the configuration used for grading.

## Writing TOML rubrics

Put one Explorer session in each TOML file. Group related actions and give
each criterion a unique ID. Use a positive integer for `max_turns` and
strings for descriptions and grade levels. Lint checks those types before
the runtime converts values in older rubrics.

Pass a file or directory to `--rubric`.
Configure `--reset-cmd` to restore a known state before each Explorer run.
Starting a new session alone does not clear saved files or app data.

```toml
# tests/cua/invoice_crud.toml
[cua]
description = """
Verify the invoice app at the target URL. Starts seeded with 'Seed Corp' ($100.00).
"""
max_turns = 40

[[criterion]]
id = "create_and_persist"
description = """
Creating a new invoice for 'Acme Corp' ($250.00) via the UI displays it in the list
and it remains visible after a full page reload.
"""
type = "binary"
weight = 1.0

[[criterion]]
id = "delete_invoice"
description = """
Deleting the seeded 'Seed Corp' invoice via the UI removes it from the list and
it stays removed after a full page reload.
"""
type = "binary"
weight = 1.0
```

### Context shared by every session (`--context-file`)

Use `tests/cua/context.md` for instructions that apply to every session, such
as how to start the app or which tools are allowed. Pass the same file to
`run` and `rejudge` with `--context-file`. Both the Explorer and Judge see
this text before the session description. Omit the file and flag when
sessions are self-contained. A file named on the command line must exist.

### Parameters (`--params`)

Use a JSON object for values that vary by trial. For example,
`--params '{"width":25}'` replaces `{P:width}` with `25` in shared context,
session descriptions, criteria and levels. A file containing the same object
works with `--params params.json`. Arrays of pairs are no longer accepted.

### Criterion scores

Binary criteria earn 1 for a pass and 0 for a failure. For partial credit,
set `type = "rubric"` and list 2–10 `levels` from worst to best. Three levels
earn 0, 0.5 and 1. More generally, divide the zero-based level by the number
of intervals. The default CUA score is the weighted mean of measured criteria.

Use a positive, finite number for `weight` (default 1). Use `negate = true`
to invert the score for an undesirable behavior. Write both values without
quotes. For example, `negate = false` is valid and `negate = "false"` fails lint.

## Using in a task

Set `EXPLORER_MODEL` and `JUDGE_MODEL` to the task's `provider:model` IDs.
The examples assume a running app and a task-provided `/tests/reset.sh`.
They use a flat rubric directory. For sessions in
`/tests/cua/sessions` with shared instructions, pass
`--rubric /tests/cua/sessions --context-file /tests/cua/context.md`.
If the task generates inputs, pass the corresponding `--params` file.

### Installing in a task `tests/Dockerfile`

The examples pin v0.1.3 for grading. That release predates `lint`.
Use the checkout command above for lint. Updating the checkout leaves
the wheel in an existing task image unchanged.

Install a pinned wheel from GitHub Releases (published automatically when pushing a `cua-v*` tag via [`.github/workflows/cua-release.yml`](../.github/workflows/cua-release.yml)). Add `[logfire]` for Logfire traces and `[web]` for Playwright web targets:

```dockerfile
# Desktop target (e.g. Xvfb / Xephyr):
RUN python3 -m venv /opt/cua-venv && /opt/cua-venv/bin/pip install --no-cache-dir \
    "cua-verifier[logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.3/cua_verifier-0.1.3-py3-none-any.whl"

# Web target (Playwright Chromium):
RUN python3 -m venv /opt/cua-venv && /opt/cua-venv/bin/pip install --no-cache-dir \
    "cua-verifier[web,logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.3/cua_verifier-0.1.3-py3-none-any.whl" \
 && /opt/cua-venv/bin/playwright install --with-deps chromium
```

### Web target (inside `tests/test.sh`)

```bash
/opt/cua-venv/bin/cua-verify run \
  --rubric /tests/cua \
  --out-dir /logs/verifier \
  --target-kind web \
  --url http://127.0.0.1:8000 \
  --health-url http://127.0.0.1:8000/api/health \
  --reset-cmd "/tests/reset.sh" \
  --explorer-model "$EXPLORER_MODEL" \
  --judge-model "$JUDGE_MODEL"
```

### X11 desktop target (e.g. `Xvfb :99`)

```bash
/opt/cua-venv/bin/cua-verify run \
  --rubric /tests/cua \
  --out-dir /logs/verifier \
  --target-kind desktop \
  --display :99 \
  --reset-cmd "/tests/reset.sh" \
  --width 1280 --height 800 \
  --enable-bash \
  --block-pattern "/app/rebuild::use /cua/bin/run-submission instead" \
  --judge-bash-output '^/cua/bin/inspect [^;&|<>`$\n]+$' \
  --explorer-model "$EXPLORER_MODEL" \
  --judge-model "$JUDGE_MODEL"
```

### File evidence

By default, the Judge sees the Bash command and exit code. If a criterion
depends on an exported file, use a trusted helper to inspect it. With
`--enable-bash`, add `--judge-bash-output REGEX` for each helper whose
stdout and stderr the Judge needs. The Explorer sees the patterns.

The verifier uses `re.search`. Anchor each pattern and restrict arguments
to the expected characters. Exclude shell operators and newlines. Treat
output as untrusted even when it comes from an approved helper. Commands
over 2,000 characters never qualify. `--judge-bash-output-chars` limits
each result to 4,000 characters by default, clipping the middle.

Use `--bash-user NAME` to run the Explorer's shell under a separate account.
This requires root and `setpriv`. The shell starts in the account's home
with no supplementary groups, no new privileges and a minimal environment.
If the switch fails, verification stops with an infrastructure error.

### Sampling and retries

- `--samples N` runs up to N rollouts per session. `--judge-samples N`
  collects up to N votes per criterion on the same evidence. Both default
  to one and stop early when a majority decides the result.
- `--evidence-reruns N` retries only criteria marked `insufficient_evidence`.
  The new verdict replaces the previous one.
- `--defect-reruns N` retests non-negated criteria marked `app_defect`.
  A higher score can replace the failure. `first_failure` preserves the
  original reason. This can hide intermittent defects.

Both rerun counts default to zero. Each rerun starts a new session with
the configured reset. Include any setup the retried criteria depend on.
At the turn limit, `--on-turn-limit judge` grades the available evidence.
Use `error` to invalidate the run instead.

### Scoring and tracing

- `--scoring` defaults to `weighted_mean`. Use `all_or_nothing` for a
  single pass or fail across the rubric.
- `--unmeasured fail` keeps the Judge's score when evidence remains
  insufficient. `exclude` omits that weight and records `excluded: true`.
  With `exclude`, the run errors if nothing was measured or the missing
  weight exceeds `--max-unmeasured-weight` (default `0.15`). Unverified
  negated criteria retain zero credit.
- `--trace-name swem2.<task>.test_accuracy.jugde.<name>` sets the span name
  when Logfire is installed and configured.

## Verifier output contract

`run` saves traces under `<out-dir>/cua_traces/`. It writes reward files
to `--reward-dir` if supplied, otherwise to `--out-dir`. OpenSCAD stores
the CUA result in `/logs/verifier/ux/`. Its [task verifier](../tasks/static/app_clone/openscad-rebuild/tests/verify.py)
combines that result with scripted checks and writes the final reward one
directory up.

When grading completes, the verifier writes `reward-details.json` and
`reward.json` and exits 0, even if the score is zero. If the report records
an infrastructure error, it removes stale `reward.json`, writes
`reward-details.json` and `cua_error.json`, and exits 2. Treat that trial
as invalid.

## Review a trial

Ask your coding agent to follow [cua-qa after a trial](../resources/skills/cua-qa/references/post-trial.md).
Give it the task version, trial ID, logs, submitted build and matching reference.
[Oddish QA](../resources/ODDISH.md#trial-evidence) reviews saved evidence.
Run the interactive comparison separately. If you only have logs, mark QA incomplete.

1. Find the criterion in `reward-details.json`. Follow `artifacts_dir` to
   the graded attempt, especially after a retry.
2. Compare the instructions in `trajectory.json` and the actions in
   `evidence.json` with `shots_judged`. Check what the Judge actually saw.
3. Repeat the disputed action in both apps from fresh state. Record the
   result and preserve the original grade.

<details>
<summary>Example review from a saved OpenSCAD trial</summary>

**Scope** — Trial `swe-m2_openscad-cuamut-inject-fd33c20d-16`, session 08,
attempt `run_1`. This excerpt covers only `files_tabs.4` on a deliberately
modified reference build.

**Result** — The evidence supports the Reload pass. QA incomplete.
The trial completed and earned 0.8993 on CUA. This control skipped the
scripted suite and recorded a task reward of 0. It has no agent classification.

**Findings** — `must_fix` · T1-03 · REASONED. The
[shared rules](../tasks/static/app_clone/openscad-rebuild/tests/cua/context.md#L67-L69)
forbid file edits, but the
[Reload check](../tasks/static/app_clone/openscad-rebuild/tests/cua/sessions/08-files-tabs.toml#L38-L43)
requires one. An Explorer that follows the ban could miss the test.
Allow this specific setup edit. In the recorded trial, the Explorer
appended a line at step 85 and both editors showed it at step 99.

**Gaps** — This review used saved evidence. Replay the working build and
one that ignores Reload with a fresh marker. Only the working build
should show the new line.

</details>

## Rejudge saved evidence

Use `rejudge` to test a Judge change on saved evidence. If the Explorer
missed the action or never captured the result, run the workflow again.
Keep the original rubric, context and parameters. Place `reward-details.json`
beside `cua_traces/` or pass `--reward-details PATH`.

Replay uses each verdict's recorded attempt and screenshots, even an empty
list. Preserve the session folders. Missing or ambiguous evidence exits 2.
Without a report, keep one attempt or the last evidence retry in a rollout.

- Repeat `--criterion ID` to grade and score only those criteria.
- Use `--max-judge-shots N` to reselect frames. Older traces without a
  recorded selection default to 16.
- To inspect the saved inputs without a model, iterate over
  `cua_verifier.recorded_judge_inputs(run_dir, rubric, report)`.

For a single session without shared context or parameters, set `JUDGE_MODEL`
to the model ID and run from the repository root with your trial paths.

```bash
uv run --project cua --frozen cua-verify rejudge \
  --run-dir /path/to/verifier/run \
  --rubric /path/to/rubric.toml \
  --judge-model "$JUDGE_MODEL" \
  --judge-samples 3 --out rejudged.json
```

## Development

```bash
uv sync --project cua
PYDANTIC_AI_NO_BANNER=1 uv run --project cua --frozen python -m pytest -v cua/tests/
```

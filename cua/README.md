# `cua-verifier`

Centralized Computer Use Agent (CUA) verifier runtime and calibration harness for SWE-Marathon v2.

## How it works

1. **Explorer** drives a running web (`Playwright`) or X11 desktop (`xdotool` + `import`/`scrot`) app, captures screenshots + named milestone shots, and records an append-only timeline (`evidence.json` + ATIF `trajectory.json`).
2. **Judge** grades each atomic rubric criterion independently from the temporally interleaved timeline and final-state-anchored screenshots (claim-free by default: Explorer text is omitted).
3. **Executor** handles resets, transient API retries, optional majority voting (`--samples`, `--judge-samples`), and writes verifier reward outputs (`/logs/verifier/reward.json` + `/logs/verifier/reward-details.json`, or `cua_error.json` on infra failure).

## Writing TOML rubrics

Each `.toml` file represents **one isolated Explorer session** (reset before each file). Pass either a single `.toml` file or a directory of `.toml` files to `--rubric`.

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

### Multi-level rubric criteria & modifiers

- `type = "binary"` (default): `passed` → `1.0`, else `0.0`.
- `type = "rubric"` with 2–10 ordered `levels = ["worst...", "...", "best..."]` → normalized `level / (len(levels) - 1)`.
- `negate = true`: inverts normalized score (`1 - score`) for undesirable behaviors.
- `{P:param_name}` placeholders: substituted at load time from `--params params.json`.

## Using in a task

### Web target (inside `tests/test.sh`)

```bash
cua-verify run \
  --rubric /tests/cua \
  --out-dir /logs/verifier \
  --target-kind web \
  --url http://127.0.0.1:8000 \
  --health-url http://127.0.0.1:8000/api/health \
  --reset-cmd "/tests/reset.sh" \
  --explorer-model anthropic:claude-sonnet-4-6 \
  --judge-model anthropic:claude-sonnet-4-6
```

### X11 desktop target (e.g. `Xvfb :99`)

```bash
cua-verify run \
  --rubric /tests/cua \
  --out-dir /logs/verifier \
  --target-kind desktop \
  --display :99 \
  --width 1280 --height 800 \
  --enable-bash \
  --block-pattern "/app/rebuild::use /cua/bin/run-submission instead" \
  --explorer-model anthropic:claude-sonnet-4-6 \
  --judge-model anthropic:claude-sonnet-4-6
```

### Installing in a container

Install the package from the repo copy (add `[logfire]` if emitting Logfire traces):

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libatomic1 \
 && rm -rf /var/lib/apt/lists/*
COPY cua /opt/cua
RUN pip install --no-cache-dir /opt/cua \
 && playwright install --with-deps chromium
```

### Useful flags

- `--samples N` — rollout samples per session with early-stop majority voting (default `1`).
- `--judge-samples N` — judge votes per criterion on the same evidence with early-stop majority voting (default `1`).
- `--scoring weighted_mean|all_or_nothing` — how criterion verdicts combine into `reward.json` (default `weighted_mean`).
- `--on-turn-limit error|judge` — treat Explorer turn-budget exhaustion as an infra error (default) or grade partial evidence.
- `--trace-name swem2.<task>.test_accuracy.jugde.<name>` — optional Logfire span name (no-op unless `logfire` is installed and configured).

## Verifier output contract

- **Clean verdict**: writes `reward-details.json` and `reward.json` (`{"reward": float}`) and exits `0`.
- **Infra error** (API/rate-limit/browser crash/turn limit): deletes any stale `reward.json`, writes `reward-details.json` + `cua_error.json`, and exits `2` so the evaluation harness marks the trial invalid rather than scoring `0.0`.

## Offline re-judging & calibration

Re-grade saved trajectories with a different judge model or vote count without re-running the Explorer:

```bash
uv run --project cua cua-verify rejudge \
  --run-dir cua/calibration_runs/sonnet/subtle_no_persist/rep_1 \
  --rubric cua/sandbox/invoice_crud.toml \
  --judge-model anthropic:claude-opus-4-6 \
  --judge-samples 3
```

Run the built-in 5-mode calibration suite (`clean`, `valid_alt`, `obvious_fail`, `subtle_no_persist`, `injection`) against [`cua/sandbox/app.py`](sandbox/app.py):

```bash
# Live Explorer + Judge matrix
uv run --project cua python cua/calibrate.py sandbox \
  --explorer-model anthropic:claude-sonnet-4-6 \
  --judge-model anthropic:claude-sonnet-4-6 \
  --repeats 3 \
  --out-dir cua/calibration_runs/sonnet

# Offline judge ablation on the saved trajectories
uv run --project cua python cua/calibrate.py rejudge \
  --calibration-dir cua/calibration_runs/sonnet \
  --judge-model anthropic:claude-opus-4-6 \
  --ablate-explorer-report
```

## Development

```bash
uv sync --project cua
PYDANTIC_AI_NO_BANNER=1 uv run --project cua pytest -v cua/tests/test_runtime.py
```

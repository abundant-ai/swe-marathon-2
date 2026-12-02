# Shared code for the harness optimization tasks

Orange and Strawberry both run code they did not write next to answers it must
not see, and both pay out with the same reward rule. This folder holds what the
two tasks have in common, so a rule changed here changes in both.

It exists at the author's request (2026-12-01). The repository's default is one
directory per task with nothing shared; see the
[shared development rules](../../../../../resources/requirement.md#shared-development-rules).
Add a module here only when both tasks use it.

## What is here

| File | What it holds | Orange uses it in | Strawberry uses it in |
| --- | --- | --- | --- |
| [shared/process_rules.py](shared/process_rules.py) | The rules for a worker process: child processes are allowed; leaving the process group and creating namespaces are not; sockets are limited to one kind. `end_group` ends a worker and everything it started. | `orange_runtime/worker/sandbox.py` (stream sockets) and the broker's `process.py` | `worker_main.py` (Unix sockets only), `sessions/worker.py` and `sessions/memory_pool.py` |
| [shared/reward_rule.py](shared/reward_rule.py) | K × Q × (0.9 + 0.1 × R), the 0.1 weight, and the development record's fixed place, `dev/PROGRESS.MD`. | `tests/verifier/scoring.py`, `checks/test_progress.py` | `tests/verify.py`, `tests/verifier/isolation.py` |
| [oddish_cli.py](oddish_cli.py) | Runs the Oddish CLI with the key from the repository's `.env` and without model or tracing credentials. Author-side only; it is never copied into a task. | run directly | `scripts/hosted.py` |
| [sync.py](sync.py) | Copies the modules under `shared/` into both tasks, or checks the copies. | | |

## Why the modules are copied

A task is uploaded and built from its own directory, so an image cannot import
from this folder. `sync.py` writes a byte-identical copy of each shared module
at the places listed in its `COPIES` table. The copies are ordinary tracked
files inside each task.

To change a shared module, edit the file under `shared/`, then run from the
repository root:

```bash
python tasks/static/ai_research/harness_optimization/commons/sync.py
```

```bash
uv run --frozen pytest -q tasks/static/ai_research/harness_optimization/commons/checks
```

Each task's own checks also fail when one of its copies differs from the
original (`checks/test_commons_copies.py`), so an edit made to a copy is caught
before the task is packaged.

## What each task keeps for itself

The two sandboxes are built differently and stay that way. Orange limits file
access with Landlock inside its runtime service and reaches its services over
TCP. Strawberry runs each store in a separate root folder entered by a small C
launcher and has no network at all. Only the process rules are common.

`process_rules.py` is readable by the code it restricts in both tasks, so it
describes the runtime and says nothing about how either task is assessed. Keep
it that way: Orange's `checks/test_solver_visible.py` scans it.

The judges are not shared. Orange grades answers against reference documents
and Strawberry grades visits against the released per-visit checks, with
different models, prompts and transports.

## Checks

`checks/test_commons.py` runs the seccomp program on sample system calls for
x86-64 and aarch64 and both socket kinds, without needing Linux. It also holds
Orange's program as it ran in hosted trials and requires the shared builder to
return exactly that for x86-64 with stream sockets.

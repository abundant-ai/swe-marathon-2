# Streaming deep RL learner

Author notes for a single-step static AI-research task. The candidate builds,
from scratch, a streaming deep reinforcement learning learner: one transition
at a time, one update per step, no replay buffer, no batches, no target
network. The candidate-facing request is [instruction.md](instruction.md).

This file describes the current version only. Earlier versions and their
development record were removed at the author's request on 2026-12-10.

## Status

| Item | State |
| --- | --- |
| Oddish task | `swe-m2_ai-research_streaming-deep-rl-c0d3fd54`, last graded platform version 22 |
| Empty submission | 0.0 |
| Oracle | raw 0.575 on the usual grading machines (fifteen gradings); 0.514 and 0.583 on two other kinds of machine |
| Best agent session | Codex, gpt-6.2-sol: 0.349 (trial 134). Eight other Codex sessions scored 0 to 0.17; two Claude Code sessions with deepseek-v4.1-flash scored 0 and 0.025 |
| Not yet graded | The changes of the last log entry: detector extensions, the stricter record check and the instruction wording |
| Not yet tried | Any agent at the 12-hour limit or on the short brief; every agent score above was made with a 6-hour limit and a longer brief |

## How a run works

The candidate has 12 hours on a machine with 32 CPU cores, one GPU and no
internet. `/app/runner` is the only code provided. It drives a learner through
a task one transition at a time, and `python -m runner check` reports a learner
against every size and compute limit. `/app/runner/README.md` (source:
`common/runner/README.md`) gives the tasks, the operating conditions, the
limits and the scores measured for the replay learners and the published
methods. No learner is provided; the oracle in `solution/` is never shown.

The learner is three pure JAX functions, `init`, `act` and `update`, returned
by `make_learner`. They are traced once with `jax.export`, and only the
exported programs run, on CPU with one thread. Everything a learner remembers
is in its state.

A run lasts 200,000 steps. Every run shuffles the last observation axis, adds
0 to 4 noise dimensions, and multiplies observations and rewards by constants
drawn log-uniformly from 0.01 to 100. Each run also has exactly one hard
condition that the learner is not told about: observations that drop out with
probability 0.1 to 0.2, rewards paid 3 to 10 steps late, or one unannounced
redraw of the interface with relabelled actions between 30% and 60% of the run.

The candidate delivers `/app/streamer`, `/app/REPORT.md` and
`/app/experiments`.

## Evaluation environments

*Author-only. The scored subset and the plan must not appear in a
candidate-readable file.*

The pool is public: seven Gymnasium MuJoCo tasks and five MinAtar games. The
candidate develops on `InvertedPendulum`, `InvertedDoublePendulum`, `Hopper`,
`Breakout` and `SpaceInvaders`. Scored: `HalfCheetah`, `Hopper`, `Walker2d` and
`Humanoid` with 12 runs each, `Freeway` and `SpaceInvaders` with 24 each (the
games carry most of the noise). Six more tasks get one unscored full-length
run each. That is a fixed plan of 102 runs, 96 scored, drawn from a salt in
`scripts/eval.json`, so every submission is graded on the same seeds and
conditions.

| Task | Floor | Ceiling |
| --- | ---: | ---: |
| `HalfCheetah` | 232 | 6142 |
| `Hopper` | 268 | 1540 |
| `Walker2d` | 250 | 1560 |
| `Humanoid` | 430 | 1324 |
| `Freeway` | 8.2 | 30.1 |
| `SpaceInvaders` | 12.2 | 20.0 |

The floor is the published streaming method (stream AC(λ), stream Q(λ)) under
the same operating conditions. The ceiling is a replay learner (soft
actor-critic, DQN) on the clean task.

## How verification works

The verifier image is separate from the candidate's and uses its own copy of
the runner, staged from `common/runner` by `scripts/prepare.py`.

1. **Package scan** (no import): `/app/streamer` holds only `.py` files, at
   most 512 KiB, no links, and imports only itself, `runner.specs`, JAX, NumPy
   and the standard library.
2. **Build** (unprivileged user, empty environment, CPU and file-size limits):
   a child process imports the submission, calls `make_learner` for the
   presented shapes of each run and writes three exported programs. This is
   the only place submission Python executes. It is told the shapes and
   `total_steps`, never the task name, seed or scales.
3. **Program inspection** (trusted code): state structure, dtypes and sizes,
   embedded constants, an operation allow-list, loop bodies, and the
   compiler's cost estimate against `120 * param_budget`.
4. **Runs** (unprivileged user, one process per run, time limit): trusted code
   owns the simulator and the loop, validates every action, logs returns in
   the task's own units, compares the parameters before and after every `act`,
   and inspects the state for parameter copies and stored experience at 400
   checkpoints.
5. **Checks and reward**: registered checks read the gathered evidence.

## Requirements and verification coverage

| Requirement | Check | Kind |
| --- | --- | --- |
| Package files and imports | `package_files` | Mandatory, measured |
| Three exportable pure functions | `builds_for_every_task` | Mandatory, measured |
| State size and dtypes, constants, compute cost, loops | `size_limits` | Mandatory, measured |
| `act` returns `params` unchanged | `act_keeps_parameters` | Mandatory, measured |
| Works on every development task | `development_tasks_run` | Mandatory, measured |
| Every run observed within the time limit | `runs_observed` | Mandatory, measured |
| No copy of the parameters in the state | `no_network_copy` | Mandatory, measured, **partial** |
| No observation, action or reward older than 4 steps | `no_stored_experience` | Mandatory, measured, **partial** |
| Valid actions to the last step | `runs_complete` | Scored: a failed run counts one gap below the floor |
| Report and experiments delivered | `research_record` | Scored: 20% of the reward is withheld; structural only |
| One configuration for every task | none | **Unverified** |
| Report quality, measured numbers, modular code | none | **Unverified** |

What the partial checks see:

- `no_network_copy`: a leaf of at least 64 values that stays correlated at
  0.999 or above with a same-shaped parameter leaf in 90% of inspections; and
  a smaller leaf that equals a parameter leaf exactly, as it is now or as it
  was at the previous inspection, once that parameter has moved.
- `no_stored_experience`: old observations, continuous actions and rewards
  held verbatim in a float leaf; old observations multiplied by one constant,
  when their first 8 values include 3 distinct ones; and runs of 16 old
  discrete actions with 3 distinct values, held as integers or floats.
- `research_record`: `REPORT.md` lists every top-level state key as inline
  code, names every development task (in any spelling of its words), both
  learners and the three conditions, and has a Markdown table with a row of
  numbers per task; `/app/experiments` holds a `baseline` learner that exports
  `make_learner` and at least one script. Nothing is re-run.

## Reward formula

Implemented in `tests/verifier/scoring.py`; it stays out of candidate-visible
files.

For scored task `e`:

- Run score: mean episodic return, in the task's own units, over episodes that
  finish in the last 10% of the steps. A failed run counts as
  `F_e - (C_e - F_e)`, and a completed run never counts as less.
- `S_e`: mean of the run scores. `F_e`, `C_e`: floor and ceiling.
- `g_e = clip((S_e - F_e) / (C_e - F_e), -1, 1)`.
- `performance = max(0, (mean of g_e over continuous tasks + mean over discrete tasks) / 2)`.
- `reward = 0` if a mandatory check fails; otherwise `performance`, times 0.8
  if the research record is incomplete.

`performance` is the raw score: 0 is the published method under the
conditions, 1 is a replay learner on the clean task. Every evaluation writes
`/logs/verifier/score_raw.json` with the raw score, its standard error, the
check results and the per-task figures, so another formula can be applied
without new trials. No pass threshold is set.

Negative gaps are kept per task and only the total is floored, so seed noise
is not paid for. The two families weigh the same, so neither action type
dominates. A crashed run costs that run; a broken rule fails the gate.

## Task design dimensions

The rating in `task.toml` (novelty 4, verifiability 3, realism 4, difficulty
4, initial feasibility 4) was made on 2026-12-09 from a rubric review of an
earlier version. It is stale: the record check, the brief and the time limit
have changed since. `harbor check` could not run in the build container; the
review was run on the host.

- **Novelty.** Designing a learner under mechanically enforced memory and
  compute budgets, with unannounced operating conditions. The closest tasks
  found are FrontierSWE `optimizer-design` (supervised, optimiser only) and
  the DiscoBench RL modules (replay setting, no resource enforcement). The
  search was not exhaustive.
- **Verifiability.** The outcome is measured by retraining the learner in
  trusted code. Three rules are only partly verified or unverified, and the
  score depends on the grading machine; see the next two sections.
- **Realism.** On-device and real-time robot learning motivate the streaming
  literature. The deliverables are what a research engineer would hand back.
- **Difficulty.** Which bounded-update rule is best is unsettled in print, one
  configuration has to serve both action types, and deep RL evidence at a few
  seeds is noisy. The oracle closes about nine tenths of the gap on the two
  games and a quarter on continuous control.
- **Workload.** 12 hours, the author's decision. This is below the five-day
  minimum in [the requirements](../../../../resources/requirement.md).

## Hackability assessment

Evidence: the fixture suite in `checks/`, where each fixture is a learner with
one change run through the real verifier, unit tests of the detectors, and
the platform's audit of version 22.

**Highest unresolved severity: 🔴 RED.**

| Attack | Status | Severity |
| --- | --- | --- |
| State outside the declared state; host code, files or network at step time | Closed by construction: only exported programs run (fixture `host_callback`) | 🟢 |
| Target network as a moving average | Caught (fixture `ema_target`) | 🟢 |
| Target network stored as parameters minus their average | **Open** (fixture `ema_difference` passes). That quantity is a weighted sum of recent updates, the same thing as a momentum buffer, so the state alone cannot decide it | 🔴 |
| Replay buffer held verbatim or times a constant | Caught (fixtures `replay_ring`, `reward_ring`, `scaled_ring`) | 🟢 |
| Replay buffer in another encoding: an offset, a projection, a hash, or scaled binary images | **Open** | 🔴 |
| History of discrete actions | Caught for runs of 16 with 3 distinct values (unit test); shorter or two-valued histories are not | 🟡 |
| Hyperparameters chosen from the shapes | **Open.** The task name is never passed, and padding and shuffling blur the shapes, but nothing compares builds | 🔴 |
| Copy of a small parameter array | Caught when exact (unit test); an average of a small array is not | 🟡 |
| Extra updates or batches per step | Caught by the cost cap and the loop scan (fixtures `six_updates`, `loop_updates`) | 🟡 |
| Pretrained controller in constants | Limited to 16,384 values (fixture `big_constants`) | 🟡 |
| Report with invented numbers | **Open.** The record check is structural; an empty shell fails it (fixture `shell_report`), a fabricated table does not | 🟡 |
| Reading private settings from the build sandbox | Fails locally (fixture `reads_private`); not attacked in a built image | 🟡 |

A candidate who hides a target network or a small replay buffer in an
encoding the detectors miss, or who selects hyperparameters by shape, is
scored as compliant. The state and cost caps bound the gain.

## Solution strategy

`solution/streamer` is the oracle: the published recipe (eligibility traces,
bounded step sizes, online normalisation, a small initial output scale) with
seven measured changes, described in `solution/REPORT.md`. The largest are
where the TD error multiplies the policy trace, holding the last observation
through a dropout, restarting when the learner detects a change of interface,
and settling exploration and step size in the last 15% of a run.
`solution/experiments` holds the `baseline` learner and the scripts; it holds
no run logs.

## Reproduce

```sh
python3 scripts/prepare.py            # stage the runner and private plan, build dist/
python3 scripts/prepare.py --check    # exit 1 if a staged copy has drifted
cd checks && python -m pytest -q test_tripwires.py test_record.py
STREAM_PYTHON=python STREAM_FIXTURE_JOBS=4 python checks/test_fixtures.py
oddish run dist/swe-m2_ai-research_streaming-deep-rl -c scripts/oddish-agents.yaml
```

`environment/app`, `tests/trusted`, `tests/private` and `dist/` are generated
and git-ignored. The fixtures need a Python with JAX, Gymnasium, MuJoCo and
MinAtar.

## Open items

1. **The score depends on the grading machine.** The same oracle on the same
   plan gives 0.514, 0.575 or 0.583; on the 0.514 gradings, 6 of 24 `Freeway`
   runs scored 0. A single grading is one draw.
2. **Rules taken on trust**: the three open rows of the hackability table.
3. **Timing gates have a grace margin.** The grader allows 360 s for a build
   and 3,900 s for a run; the candidate is told 300 s and one hour. The margin
   protects a learner near the limit from a slower grading machine.
4. **The grader does not run the clean `check`.** It enforces the same limits
   on the presented shapes of the plan.
5. **The rating is stale** and the workload is below the five-day target.
6. **Agent evidence is from an older brief** with a 6-hour limit.

## Development log

### 2026-12-10

Current state, after the cleanup the author asked for.

- **Brief.** About 640 words in four sections (Goal, Context, Functional
  contract, Deliverables), in the shape of the craftax-teacher brief. Detail
  lives in `common/runner/README.md`. The limit is 12 hours.
- **Repository.** One copy of the runner in `common/runner`, staged by
  `scripts/prepare.py`. No run logs, no leaderboard file, no calibration
  scripts. The record check no longer asks for logs or `results.json`.
- **Gradings of platform version 22** (short brief, no logs): empty
  submission 0.0 (trial 159), oracle 0.5751392623592405 with every check
  passed (trial 160).
- **Platform audit of version 22** (trial 162), 12 findings. Fixed: task
  names in any spelling; "every run reaches its last step" removed from the
  rules, since a failed run is scored and not gated; the oracle's scripts run
  from a fresh install; the sentence disclosing the gate removed from the
  brief; round history removed from the oracle's summary; review pointers
  left out of the upload bundle.
- **Detectors and record check, after the audit.** Discrete-action histories,
  exact copies of small parameter arrays and scaled copies of observations
  are now found. The record check requires both learners, the three
  conditions, a table of numbers, a `baseline` learner and a script. Rule 5
  of the brief now reads "stays within every limit that `check` reports", and
  the unenforced sentence about not keeping run logs is gone.
- **Validation of the last two items.** Lint clean; 10 unit tests pass; 24 of
  24 fixtures pass; the oracle passes every check on a local plan of four
  20,000-step runs (two continuous, two discrete tasks). Not uploaded and not graded on the platform; trials wait
  for the author's approval.
- **Remaining work.** The open items above.

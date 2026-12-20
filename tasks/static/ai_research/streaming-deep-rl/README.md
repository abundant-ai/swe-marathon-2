# Streaming deep RL method on USRL

Author notes for a single-step static AI-research task. The candidate proposes
a streaming deep reinforcement learning method (one transition at a time, no
replay buffer, no batches, no target network) on an interface-only copy of the
[USRL framework](https://github.com/QingyuanWuNothing/USRL), and tries to match
a replay DQN on the MinAtar games. The candidate-facing request is
[instruction.md](instruction.md).

This file describes the USRL version of the task. The earlier version, built on
a bespoke runner with continuous control and hard conditions, is on branch
`qingyuan/streaming-rl`.

## Status

| Item | State |
| --- | --- |
| Branch | `qingyuan/streaming-rl-usrl` |
| Oddish task | `swe-m2_ai-research_streaming-deep-rl-usrl-7e386dee`, version 2 (uploaded under a separate name so the earlier task's versions are untouched) |
| Empty submission | 0.0 (trial 4) |
| Oracle | 0.671, every check passed (trial 5); 1 h 43 min of verification on a T4, about 20 min per game |
| Agent trials | Claude Code, deepseek-v4.1-flash, max effort (trial 6): 0.591, every check passed; stopped on its own after 10 h 0 min with one sub-agent; Claude Code, glm-5.3, max effort (trial 9): 0.143 (raw 0.178, record discount for a setting missing from the report's configuration), mandatory checks passed; stopped on its own after 5 h 23 min; Codex, gpt-6.2-sol, max effort (trial 12): 0.0 (raw 0.8 before the gates; Asterix, Breakout, Freeway and SpaceInvaders above replay DQN), failed same_configuration (encoder input size grows nonlinearly with channels), no_parameter_copy (factored optimizer statistics correlated), runs_complete (Seaquest over 2,700 s) and the record rule; stopped on its own after 3 h 03 min |
| Author-side checks | 76 passed, 1 skipped (full suite, after the gate fixes below) |
| Gate fixes after trial 12 | `same_configuration` also accepts one size formula in channels, channels² and actions shared by every game, when more games were built than the formula has unknowns; `no_parameter_copy` no longer compares pairs of non-negative leaves (squared-gradient statistics); the instruction now states the 45-minute T4 limit per game and that the report names every `method.yaml` setting. Re-graded on task version 3: nop (trial 16) 0.0; oracle (trial 17) 0.671, every check passed, per-game scores identical to trial 5 |
| Not verified | `harbor check`; why the first oracle grading's machine shut down after 2 h 38 min |

Oracle per game (trial 5): Asterix 0.454, Breakout 0.171, Freeway 0.853, Seaquest
1.0 (3.32 before the cap), SpaceInvaders 0.877. The verifier draws its own seeds, so
these differ from the reference measurements below.

## How a run works

The candidate image has the framework at `/opt/usrl` (source in
[common/usrl](common/usrl)), a GPU build of JAX, and empty `/app/method` and
`/app/experiments`. The framework keeps the agent interface, the five-stage
update operator with SGD only, the environments, the runner and two textbook
examples. Every published optimizer, initialisation, normaliser and method was
removed.

The candidate writes a preset `/app/method/method.yaml` whose `module:` key
loads their agent code, trains with `usrl-run`, and can run the graded path with
`usrl-export` and `usrl-run-exported`. The package README lists the scores we
measured for the examples, the published streaming methods and the replay DQN.

## Evaluation environments

The five Gymnax MinAtar games: Asterix, Breakout, Freeway, Seaquest and
SpaceInvaders. All five are named in the instruction and scored; MinAtar has no
others to hold out. Each game is run for 1,000,000 steps with 12 seeds on one
T4 GPU.

Reference points, measured on Oddish with the full upstream framework (12
seeds, 1,000,000 steps, mean return of the episodes ending in the last tenth of
the run):

| Game | Classic Q(λ) (score 0) | Replay DQN (score 1) | Oracle, Q(λ)-FSD | Oracle, normalised |
| --- | ---: | ---: | ---: | ---: |
| Asterix | 0.49 | 34.16 | 20.59 | 0.60 |
| Breakout | 2.27 | 50.84 | 9.05 | 0.14 |
| Freeway | 12.40 | 55.41 | 46.90 | 0.80 |
| Seaquest | 0.51 | 3.77 | 13.51 | 1.00 (3.99 before the cap) |
| SpaceInvaders | 9.24 | 108.82 | 95.21 | 0.86 |

Seaquest is a weak target: the replay DQN has barely learned it at this budget
and several published streaming methods beat it. See the open items.

## How verification works

`tests/verify.py` runs in a separate verifier image with its own copy of the
framework.

1. **Package.** `/app/method` is scanned without running it.
2. **Build.** In a sandbox, under an unprivileged user and `python -I`, the
   framework's exporter builds the agent once per game and writes `jax.export`
   programs batched over the verifier's seeds. The step count, seeds and
   environment settings come from the private plan.
3. **Run.** A trusted process loads only the programs and runs training with the
   trusted environment on the GPU. It never imports candidate code. Between
   blocks of steps it reads the whole state as named leaves.
4. **Rules.** The state and trusted records of recent observations, actions and
   rewards are compared at each inspection. Probes re-evaluate the programs
   with one seed's inputs replaced.
5. **Record and score.** The report and experiments are checked, and the reward
   is written with per-game, per-seed evidence.

## Requirements and verification coverage

| Requirement | Check | Mandatory |
| --- | --- | --- |
| `method.yaml` present; no links; at most 50 MiB; no copy or shadow of `usrl`, `gymnax`, `jax` | `package_files` | yes |
| The method exports for every game: pure JAX, no host callbacks, programs at most 8 MiB | `builds_for_every_game` | yes |
| One configuration for every game: one preset document, same state layout across games | `same_configuration` | yes |
| Every run finishes with finite, valid actions within the time budget | `runs_complete` | yes |
| Seeds do not read each other | `seeds_independent` | yes |
| The trusted records agree with the loop | `runs_observed` | yes |
| Learning happens in `update` (`act` changes no large float leaf) | `learns_only_in_update` | yes |
| No copy of the parameters in the state | `no_parameter_copy` | yes |
| No earlier observation, action or reward in the state | `no_stored_experience` | yes |
| Report with results table, state inventory and configuration; non-empty experiments | `research_record` | no, ×0.8 |

Limits the verifier enforces that the instruction does not state: the 50 MiB and
8 MiB caps, the build and run time budgets, and that the report names every
agent setting.

## Reward formula

Implemented in `tests/verifier/scoring.py`; it stays out of candidate-visible
files.

- Final score of a game: the mean over seeds of the mean return of the episodes
  that end in the last 10% of the steps.
- `g = clip((final - low) / (high - low), 0, 1)`, with `low` the classic Q(λ)
  example and `high` the replay DQN from the table above. A game that does not
  build or finish counts as 0.
- `raw = mean of g over the five games`.
- `reward = 0` if a mandatory check fails; otherwise `raw`, times 0.8 if the
  research record is incomplete.

`/logs/verifier/score_raw.json` holds the raw score, the unclipped per-game
values and the per-seed finals, so another formula can be applied without new
trials. No pass threshold is set.

## Task design dimensions

The `metadata.task_rating` block in `task.toml` was made for the earlier
version and is stale. It will be redone after `harbor check` on this version.
Provisional notes:

- **Novelty.** Matching replay with a streaming method is open research. The
  best published methods reach about 0.6 of the gap on four games and 0.14 to
  0.30 on Breakout.
- **Verifiability.** The score is a measured return against fixed reference
  points. The rule checks are mechanical and have known evasions (below).
- **Realism.** The work is what a researcher does with a framework: read it,
  write a method against its interface, run experiments, report.
- **Difficulty.** No published method passes 0.7 under the capped formula.
- **Initial feasibility.** The oracle is a published method written as an
  external module in about 220 lines.

## Hackability assessment

- **Candidate code at grading time.** It runs only in the build sandbox. The
  training loop loads serialized programs, refuses any custom call, and owns
  the environment, seeds, keys and step count.
- **Pretrained weights.** Nothing stops constants up to the 8 MiB program cap
  being embedded in the programs. The oracle embeds 352 bytes. A tighter cap is
  an open item.
- **Per-game tuning.** One preset document is used for every game and the state
  layout must match, but code that branches on the observation shape to change
  a compiled constant, such as a step size, is not detected. Scalar constants
  that differ between games are listed in the evidence.
- **Stored experience.** Rings of observations, rewards and actions, scaled and
  byte-packed forms, and a kept previous observation are caught. Not caught: a
  per-entry random scale and offset over a wide range
  (`checks/fixtures/varying_scale_ring`), buffers written less often than the
  32-step history, processed observations, nonlinear encodings, and anything
  in the seeds that are not inspected (2 of 12 are).
- **Parameter copies.** Clones and EMA targets are caught. Not caught: storing
  the difference to an average (`checks/fixtures/ema_difference`), copies in
  leaves under 64 elements, and reshaped, split or noised copies.
- **Learning outside `update`.** Only `act` is checked. Learning in `observe`
  or `reset_obs` and several updates per step are not detected.
- **Seed leaks.** The probe is a spot check at random steps; a leak gated on
  the step count could avoid it.
- **Report.** The record check is structural. It does not compare the reported
  numbers with the measured ones.

## Solution strategy

The oracle in [solution/](solution) is Watkins Q(λ) with the FSD per-weight
step size applied inside the eligibility trace, on a LayerNorm network with
sparse initialisation, running observation normalisation and reward scaling.
It is the strongest published streaming method we measured, and it reproduces
the upstream framework's `q_lambda_fsd` preset byte for byte on short CPU runs.
Its report gives the table, the contribution of each part and the state
inventory.

## Reproduce

```sh
python3 scripts/prepare.py            # stage the framework and private plan, build dist/
python3 scripts/prepare.py --check    # exit 1 if a staged copy has drifted
STREAM_SCRATCH=/opt/checks_scratch python -m pytest -p no:cacheprovider checks
```

`environment/usrl`, `tests/usrl`, `tests/private` and `dist/` are generated and
git-ignored. The checks need a Python with the framework, Gymnax and
flatbuffers installed, and take about 25 minutes on CPU.

## Open items

- Seaquest: drop it from scoring or keep it capped at 1.
- Find out why the first oracle grading's machine shut down mid-run; the second
  grading, with the searches moved off the training thread, completed.
- Decide whether to state the size and time limits in the instruction.
- Decide on a cap for constants embedded in the programs.
- Run `harbor check` and redo the task rating.

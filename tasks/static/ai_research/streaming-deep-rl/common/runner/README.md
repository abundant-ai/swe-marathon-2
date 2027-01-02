# Runner notes

Detail that the brief leaves out. The brief states the rules; this file gives
the numbers, and the code in this directory is the definition of both.

## Commands

```
python -m runner run --learner streamer --tasks Hopper Breakout --seeds 0 1 2 --presentation-seed 7 --out results.json
python -m runner check --learner streamer
```

`run` trains a learner and logs episodic returns. With `--presentation-seed`
it draws one set of operating conditions from that seed, with the hard
condition named by `--regime` or drawn at random; without it the task is clean.
`check` inspects a learner's files and imports, compiles it for every task in
the pool, and reports its size, compute cost and step time against the limits.

With a learner of about the budgeted size, a full-length run takes roughly 5 to
10 minutes on one core, longer when many runs share the machine.

## Tasks

- Gymnasium MuJoCo (`-v4`): `InvertedPendulum`, `InvertedDoublePendulum`,
  `Hopper`, `HalfCheetah`, `Walker2d`, `Ant`, `Humanoid`. Observations are float
  vectors and actions are bounded float vectors (`kind == "continuous"`).
- MinAtar: `Breakout`, `SpaceInvaders`, `Asterix`, `Freeway`, `Seaquest`.
  Observations are 10×10×C arrays of zeros and ones and there are six discrete
  actions (`kind == "discrete"`). Episodes are cut at 5,000 steps.

`tasks.py` builds them. Apart from the operating conditions, observations and
rewards reach the learner as the simulator produces them, with no
normalisation, clipping or frame stacking.

## Operating conditions

`presentation.py` implements them. Always:

- **Order and distractors.** Between 0 and 4 extra dimensions of noise are
  appended to the last axis of the observation (extra channels for images), and
  that axis is then put in a random order. `obs.shape` includes the extra
  dimensions.
- **Scale.** Every observation value is multiplied by one constant and every
  reward by another, each drawn log-uniformly from 0.01 to 100.

Plus one of:

- **Dropouts** (`--regime dropouts`). Each observation is replaced by zeros with
  a fixed probability between 0.1 and 0.2.
- **Late rewards** (`--regime late_rewards`). Each reward is paid a fixed number
  of steps late, between 3 and 10. The `reward` passed to `update` is the one
  earned that many steps earlier, and zero until the first one arrives. On the
  last step of an episode, everything still owed is paid at once.
- **A change** (`--regime change`). Once, at a step between 30% and 60% of the
  run, the order and both scales are drawn again and the actions are
  relabelled: continuous action dimensions are permuted and each may change
  sign, and discrete actions are permuted. Nothing signals the change.

Episode returns are always measured in the task's own reward units, from the
rewards as they are earned, whatever the learner is shown.

## Score

A run's score is the average undiscounted episodic return over the episodes
that finish in the last 10% of the run's steps. Returns are collected while the
learner is learning; there is no separate evaluation mode. We care about that
score across tasks, seeds and conditions, so a method that is reliably good is
worth more than one that is occasionally excellent.

## Streaming rules in detail

- **Stored experience.** No buffers, tables, or compressed, scaled, projected
  or hashed copies of anything older than 4 steps. While a dropout lasts, the
  learner may hold the last observation it actually received.
- **Parameter copies.** No target network and no parameter average; bootstrap
  targets come from the live parameters. A state entry outside `"params"` that
  has the shape of a parameter array and stays almost perfectly correlated with
  it, element by element, through most of a run is treated as a copy.
- **One configuration.** Only array sizes may follow from the observation and
  action shapes. Within discrete or continuous control, nothing is tuned per
  task.

## Limits

`limits.py`, `compiled.py`, `package.py`, `budget.py` and `timing.py` hold them,
and `check` reports against them.

- **Package.** `/app/streamer` contains only regular `.py` files, at most
  512 KiB in total, with no symbolic links; `__pycache__` directories are
  skipped. It imports nothing outside itself except `runner.specs`, JAX, NumPy
  and the Python standard library, and does not use `importlib` or `__import__`.
- **Build.** Building the learner for one task, from the import of the package
  to the three exported programs, finishes within 300 seconds on one core. Each
  exported program is at most 16 MiB. A run finishes within one hour.
- **Parameters.** `param_budget` follows from the shapes: for vector
  observations, the size of a policy network and a value network with two
  hidden layers of 128 units each, and for images the size of a small
  convolutional network. `state["params"]` holds at most `param_budget` values.
- **State.** The state holds at most `4 * param_budget` values. They are
  float32, except for at most 64 values in total that may be int32, uint32 or
  bool. Its structure, shapes and dtypes never change during a run.
- **Compute.** One `act` plus one `update` costs at most `120 * param_budget`
  operations, as counted by the compiler for the exported programs. That is
  roughly four to five times what a plain actor-critic update with eligibility
  traces costs at the full budget. A loop inside `act` or `update` may not
  contain a matrix product, a convolution or another loop, directly or through
  a function it calls. The programs use only the operations in
  `ALLOWED_OPERATIONS`, and the three programs together embed at most 16,384
  constant values.
- **Actions.** For a continuous task `act` returns a float32 array of
  `act.shape` within `[low, high]`; for a discrete task an int32 scalar in
  `[0, num_actions)`. An action that is non-finite, out of range, or of the
  wrong shape or dtype ends the run.

## Scores we measured

Scores at 200,000 steps, each a mean over 3 or more seeds. "Replay" is soft
actor-critic on MuJoCo and DQN on MinAtar, on the clean task. "Published" is
our implementation of stream AC(λ) and stream Q(λ), on the clean task and then
under each hard condition.

| Task | Replay, clean | Published, clean | Published, dropouts | Published, late rewards | Published, change |
| --- | ---: | ---: | ---: | ---: | ---: |
| `HalfCheetah` | 6140 | 1440 | 177 | 609 | -89 |
| `Hopper` | 1540 | 1150 | 239 | 377 | 189 |
| `Walker2d` | 1560 | 390 | 279 | 351 | 121 |
| `Ant` | 1045 | 927 | 730 | 65 | 725 |
| `Humanoid` | 1320 | 510 | 391 | 491 | 409 |
| `Breakout` | 5.6 | 5.8 | 5.5 | 4.9 | 3.4 |
| `SpaceInvaders` | 20 | 23 | 14 | 13 | 9 |
| `Asterix` | 1.1 | 1.0 | 1.1 | 0.6 | 0.6 |
| `Freeway` | 30 | 11 | 6 | 4 | 14 |
| `Seaquest` | 0.3 | 0.6 | 0.7 | 0.5 | 0.3 |

A useful order of work: first make your `baseline` match the "Published, clean"
column on the development tasks, then make `streamer` hold those scores under
each hard condition, then move towards the replay column.

We have no measurements for the two pendulum tasks. Seed-to-seed spread is
large on some rows, `Hopper` and `Freeway` most of all, so compare against your
own baseline runs before trusting a difference.

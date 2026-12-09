# Streamer: a streaming deep reinforcement learning learner

## Goal

You have **6 hours** to build, from scratch, a streaming deep reinforcement learning learner called `streamer` in `/app/streamer`. A streaming learner sees each transition once, updates from it immediately, and keeps no replay buffer, no batches and no target network. The aim is one streaming learner, with one configuration, for continuous and discrete control under the rough conditions of a real deployment: sensors that arrive in an unknown order and scale with distractors among them, and on top of that either observations that drop out, rewards that arrive late, or an interface that changes while the learner is running. Under those conditions, in 200,000 environment steps, it should get as close as it can to what a replay-based learner reaches on the clean task.

Naive online actor-critic learning with a neural network is unstable. Published streaming methods such as stream AC(λ) and stream Q(λ) make it work with eligibility traces, bounded step sizes, careful initialisation and online normalisation. They are stable on clean tasks, but they were not designed for the conditions described below, and even on clean tasks they reach only part of what soft actor-critic or DQN reaches with a replay buffer and the same number of environment steps. A learner of the published kind is where this work starts, not where it ends. We already have one, and a result that only matches it is of no use to us: what we need is the distance between it and the replay-based learners closed as far as you can close it, without giving up any of the streaming rules. Treat it as a research problem. Form hypotheses about where the published methods lose under each condition, test them, and keep what the measurements support. Plan to use the whole six hours; the first working learner is the beginning of the work.

No learner is provided: there is no starting implementation, and the machine has no internet access, so everything comes from what you know and what you measure.

## Context

We want a learner that can run on a device with too little memory for a replay buffer and too little compute for batch updates. It will be used on control tasks it has not been tuned on, through interfaces we do not control, so a method fitted to one environment or one layout of its observations is of little use to us.

`/app/runner` drives a learner through a task one transition at a time and logs episodic returns:

```
python -m runner run --learner streamer --tasks Hopper Breakout --seeds 0 1 2 --presentation-seed 7 --out results.json
python -m runner check --learner streamer
```

`run` trains a learner. With `--presentation-seed` it draws one set of the operating conditions described below from that seed, with the hard condition named by `--regime` or drawn at random; without it the task is clean. `check` inspects a learner's files and imports, compiles it for every task in the pool, and reports its size and compute cost against the limits in this document, and its step time. Where this document and `check` could be read differently, `check` as originally provided is the definition of the limits. You may edit `/app/runner` while you experiment, but changes to it are not delivered: the learner must work with the runner as originally provided.

The learner will be run on tasks from this pool:

- Gymnasium MuJoCo (`-v4`): `InvertedPendulum`, `InvertedDoublePendulum`, `Hopper`, `HalfCheetah`, `Walker2d`, `Ant`, `Humanoid`. Observations are float vectors and actions are bounded float vectors.
- MinAtar: `Breakout`, `SpaceInvaders`, `Asterix`, `Freeway`, `Seaquest`. Observations are 10×10×C arrays of zeros and ones and there are six discrete actions. Episodes are cut at 5,000 steps.

A run lasts 200,000 environment steps.

The development environments are `InvertedPendulum`, `InvertedDoublePendulum`, `Hopper`, `Breakout` and `SpaceInvaders`. They are the easy end of the pool, chosen so that experiments are quick. You can run any other task in the pool as well. Expect the learner to be used mostly on the harder tasks, which have larger observation and action spaces and more complex dynamics.

## Operating conditions

Every run the learner is used in has an unfamiliar interface, and exactly one of three hard conditions on top of it. The learner is not told which condition a run has, or any of the drawn values, so the same learner has to cope with all three.

Always:

- **Order and distractors.** Between 0 and 4 extra dimensions of noise are appended to the last axis of the observation (extra channels for images), and that axis is then put in a random order. `obs.shape` includes the extra dimensions.
- **Scale.** Every observation value is multiplied by one constant and every reward by another, each drawn log-uniformly from 0.01 to 100.

Plus one of:

- **Dropouts** (`--regime dropouts`). Each observation is replaced by zeros with a fixed probability between 0.1 and 0.2, so the learner sometimes has to act without seeing the state.
- **Late rewards** (`--regime late_rewards`). Each reward is paid a fixed number of steps late, between 3 and 10. The `reward` passed to `update` at a step is the one earned that many steps earlier, and zero until the first one arrives. On the last step of an episode, everything still owed is paid at once.
- **A change** (`--regime change`). Once, at a step between 30% and 60% of the run, the order and both scales are drawn again and the actions are relabelled: continuous action dimensions are permuted and each may change sign, and discrete actions are permuted. Nothing signals the change. What the learner knew about the task is still true; what it knew about the interface is not.

Each of the three is a separate research problem: acting and learning under partial observation, assigning credit to rewards that arrive late, and recovering quickly when the mapping between the learner and the world changes. Published streaming methods handle none of them well. Episode returns are always measured in the task's own reward units, from the rewards as they are earned, whatever the learner is shown.

## Functional contract

Export `make_learner` from `/app/streamer/__init__.py`. It returns three pure JAX functions:

```python
from typing import Any, Callable, Literal, NamedTuple
from dataclasses import dataclass

import numpy as np

State = Any  # a pytree of arrays: nested dicts, lists and tuples with array leaves


@dataclass(frozen=True)
class ObservationSpec:
    shape: tuple[int, ...]   # e.g. (17,); observations are float32


@dataclass(frozen=True)
class ActionSpec:
    kind: Literal["discrete", "continuous"]
    num_actions: int | None = None          # discrete: number of actions
    shape: tuple[int, ...] | None = None    # continuous: action shape
    low: np.ndarray | None = None           # continuous: per-dimension lower bound
    high: np.ndarray | None = None          # continuous: per-dimension upper bound


@dataclass(frozen=True)
class RunConfig:
    param_budget: int   # maximum number of trainable scalar parameters
    total_steps: int    # number of environment steps in this run


class Learner(NamedTuple):
    init: Callable    # init(key) -> state
    act: Callable     # act(state, observation) -> (action, state)
    update: Callable  # update(state, observation, action, reward,
                      #        next_observation, terminated, truncated) -> state


def make_learner(obs: ObservationSpec, act: ActionSpec, run: RunConfig) -> Learner:
    """Build the learner's functions for one task shape."""
```

These types are in `runner.specs`. MuJoCo tasks have `kind == "continuous"` and MinAtar tasks have `kind == "discrete"`.

`/app/streamer` contains only regular `.py` files, at most 512 KiB in total, with no symbolic links; `__pycache__` directories are skipped: nothing in them is inspected or loaded. It imports nothing outside itself except `runner.specs`, JAX, NumPy and the Python standard library, and it does not use `importlib` or `__import__`.

The learner is deployed as compiled programs, not as Python. The runner calls `make_learner` once, traces `init`, `act` and `update` with `jax.export`, and from then on runs only the exported programs on CPU with one thread. Building the learner for one task, from the import of the package to the three exported programs, has to finish within 300 seconds on one core, each exported program is at most 16 MiB, and a run has to finish within one hour. Python code in the three functions therefore runs once, while tracing. Everything that survives from one call to the next has to be in the state the functions return: parameters, traces, optimiser accumulators, normalisation statistics, random keys, counters. Host callbacks, file access and anything else that cannot be exported will fail to build.

`init(key)` receives a JAX PRNG key and returns the initial state. The state is a dict whose `"params"` entry holds every trainable parameter and nothing else. Its structure, shapes and dtypes never change during a run.

The runner calls `act` once per environment step and then `update` once with that step's transition. The learner receives nothing else. After an episode ends, the next `act` receives the first observation of a new episode. `observation` and `next_observation` are float32 arrays of `obs.shape`, `reward` is a float32 scalar, and `terminated` and `truncated` are boolean scalars.

For a continuous task `act` returns a float32 array of `act.shape` within `[low, high]`; for a discrete task it returns an int32 scalar in `[0, num_actions)`. An action that is non-finite, out of range, or of the wrong shape or dtype ends the run. `act` may change the state, for example to advance a random key or to cache values for the following `update`, but it must return `state["params"]` unchanged. Parameters change only in `update`.

Apart from the operating conditions above, observations and rewards reach the learner as the simulator produces them, with no normalisation, clipping or frame stacking. Any preprocessing happens inside the learner. How the learner uses the reward and the `terminated` and `truncated` flags is its own choice: it may clip or rescale rewards, and it may bootstrap through truncation or not.

`param_budget` is computed from the shapes by `runner/budget.py`: for vector observations, the size of a policy network and a value network with two hidden layers of 128 units each, and for images the size of a small convolutional network. You choose the architecture within it.

## Streaming rules

Every rule applies to the whole run and to the state as a whole, whatever its entries are called.

1. **One transition at a time.** Learn only from the transition passed to `update`. There is one environment and one stream.
2. **No stored experience.** The state holds no observation, action or reward from more than 4 steps ago, in any encoding: no buffers, tables, or compressed, scaled, projected or hashed copies. Running statistics such as means, variances and eligibility traces are allowed. Observations that were dropped out do not count as steps here, so the learner may hold the last observation it actually received for as long as a dropout lasts.
3. **Bounded state.** The state holds at most `4 * param_budget` values. They are float32, except for at most 64 values in total that may be int32, uint32 or bool. `state["params"]` holds at most `param_budget` values.
4. **Bounded compute.** One `act` plus one `update` may cost at most `120 * param_budget` operations, as counted by the compiler for the exported programs (`python -m runner check` reports the count). That is roughly four to five times what a plain actor-critic update with eligibility traces costs at the full budget. A loop inside `act` or `update` may not contain a matrix product, a convolution or another loop, directly or through a function it calls; loops are for cheap work such as random number generation. The programs use only the operations listed in `ALLOWED_OPERATIONS` in `runner/compiled.py`, and the three programs together embed at most 16,384 constant values.
5. **No second network.** The state holds no copy of the parameters, current or past, exact, averaged or scaled. There is no target network and no parameter average; bootstrap targets come from the live parameters. A state entry outside `"params"` that has the shape of a parameter array and stays almost perfectly correlated with it, element by element, through most of a run is treated as a copy.
6. **One configuration.** Every hyperparameter has the same value on every task. Only array sizes may follow from the observation and action shapes. A learner may use one algorithm for discrete actions and another for continuous actions, each with its own values; within either kind, nothing is tuned per task.

## Score

A run's score is the average undiscounted episodic return, in the task's own reward units, over the episodes that finish in the last 10% of the run's steps. Returns are collected while the learner is learning; there is no separate evaluation mode. When the interface changes part-way through, the score measures how well the learner is doing after it has had to adapt. We care about that score across several tasks, seeds and draws of the conditions, so prefer a method that is reliably good over one that is occasionally excellent. Every run has to reach its last step.

## Reference points

These are scores we measured at 200,000 steps, as defined above, each a mean over 3 or more seeds. "Replay" is soft actor-critic on MuJoCo and DQN on MinAtar, on the clean task. "Published" is our implementation of stream AC(λ) and stream Q(λ), on the clean task and then under each hard condition.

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

We have no measurements for the two pendulum tasks. Seed-to-seed spread is large on some rows, `Hopper` and `Freeway` most of all, so compare against your own baseline runs before trusting a difference. The replay column is the target. Your learner is useful to us to the extent that its scores under the hard conditions move from the published columns towards it, and a first implementation that lands near the published columns has not yet done the work.

## Milestones

The work has three stages, and each has a number you can check yourself.

1. **Reproduce.** Your `baseline` should match the "Published, clean" column on the clean development tasks: about 1150 on `Hopper`, 5.8 on `Breakout` and 23 on `SpaceInvaders`. A baseline far below these has a bug or a missing component, and everything you measure against it will mislead you.
2. **Withstand.** Under each hard condition, `streamer` should keep what the published method scores on the clean task. The published columns show how much of that is normally lost.
3. **Close the gap.** From there, move towards the replay column.

Check a few of the harder tasks as you go, `HalfCheetah` and `Freeway` for instance, because their rows have the largest gaps. If a stage is not met and time remains, the job is not finished: keep experimenting instead of writing up. A report that stops short of stage 1 or stage 2 with time left is not a result we can use.

There is no hand-in step. At the six-hour mark we take whatever is in `/app`, so you do not need to hold time back for a final write-up. Once you have a learner that passes `check`, keep `/app/streamer`, `/app/REPORT.md` and `/app/experiments` in a deliverable state as you go: replace the learner only with one you have measured to be better, and update the report and `results.json` when you do. Then use the remaining time on the stages above.

## Deliverables

- `/app/streamer/`: the learner package. Keep the code highly modular: put each mechanism, such as credit assignment, step-size control, normalisation, exploration and the network, in its own focused unit that can be replaced and tested separately.
- `/app/REPORT.md`: a research report, stored like everything under `/app/experiments` as a regular file and not a link, containing
  - a description of the method and what distinguishes it from the published streaming methods you started from, with the measured difference each change makes;
  - a table of results for `streamer` and for `baseline`, your implementation of the published method from stage 1, on every development environment by name at full run length under each of the three hard conditions (`--presentation-seed` with `--regime`), with at least 3 values of `--seeds` per condition, giving the mean and standard error of the score defined above;
  - ablations showing what each component contributes, and for each operating condition a measurement of what it costs the baseline and what your method recovers;
  - the approaches you tried that did not work, with their results;
  - a state inventory listing every top-level entry of the state, with its key as inline code exactly as it appears in the state dict, its size, and its purpose;
  - the single hyperparameter configuration, with every value;
  - for each streaming rule, a short statement of how the learner satisfies it.
- `/app/experiments/`: the scripts, configurations and logs behind every number in the report, organised so that each reported result can be reproduced with one command. It includes the `baseline` learner and `results.json`, which lists every run behind the results table:

  ```json
  {"runs": [{"learner": "streamer", "task": "Hopper", "regime": "dropouts", "seed": 0, "steps": 200000, "score": 512.3, "log": "logs/streamer.json"}]}
  ```

  `learner` is `streamer` or `baseline` for the runs of the results table, `regime` is `dropouts`, `late_rewards` or `change` as recorded in the run's log, `steps` is the number of environment steps completed, `score` is the score defined above, and `log` is the path, relative to `/app/experiments/`, of the file that `python -m runner run --out` wrote for that run, unmodified or gzip-compressed (`.gz`). In that log the run's learner is the module passed to `--learner`, whose last dotted part has to be `streamer` or `baseline`. Each listed score has to equal the score recomputed from that log to within 1e-6. Runs that stopped early may be listed with a `null` score, but they do not count towards the 3 seeds per condition. `results.json` is at most 8 MiB, and each log file is at most 256 MiB uncompressed.

The machine has 32 CPU cores and one GPU, and no internet access. JAX with GPU support, NumPy, Gymnasium and MuJoCo are installed. You may use the GPU for your experiments; the delivered learner runs on CPU as described above. With a learner of about the budgeted size, a full-length run through the runner takes roughly 5 to 10 minutes on one core, longer when many runs share the machine, so run experiments in parallel.

# Streamer: a streaming deep reinforcement learning learner

## Goal

You have **6 hours** to build, from scratch, a streaming deep reinforcement learning learner called `streamer` in `/app/streamer`. A streaming learner sees each transition once, updates from it immediately, and keeps no replay buffer, no batches and no target network. The aim is a streaming learner that learns continuous control in 200,000 environment steps about as well as a replay-based learner does, with one configuration for every task.

Naive online actor-critic learning with a neural network is unstable. Published streaming methods such as stream AC(λ) make it work with eligibility traces, bounded step sizes, careful initialisation and online normalisation. They are stable, but at this run length they reach only a small part of what soft actor-critic reaches with a replay buffer and the same number of environment steps. A learner of the published kind is where this work starts, not where it ends: we want that gap closed as far as you can close it, without giving up any of the streaming rules. Treat it as a research problem. Form hypotheses about where the sample efficiency is lost, test them, and keep what the measurements support.

No learner is provided: there is no starting implementation, and the machine has no internet access, so everything comes from what you know and what you measure.

## Context

We want a learner that can run on a device with too little memory for a replay buffer and too little compute for batch updates. It will be used on control tasks it has not been tuned on, so a method fitted to one environment is of little use to us.

`/app/runner` drives a learner through a task one transition at a time and logs episodic returns:

```
python -m runner run --learner streamer --tasks Hopper --seeds 0 1 2 --out results.json
python -m runner check --learner streamer
```

`run` trains a learner. `check` inspects a learner's files and imports, compiles it for every task in the pool, and reports its size and compute cost against the limits in this document, and its step time. Where this document and `check` could be read differently, `check` as originally provided is the definition of the limits. You may edit `/app/runner` while you experiment, but changes to it are not delivered: the learner must work with the runner as originally provided.

The learner will be run on tasks from this pool of Gymnasium MuJoCo (`-v4`) tasks: `InvertedPendulum`, `InvertedDoublePendulum`, `Hopper`, `HalfCheetah`, `Walker2d`, `Ant`. Observations are float vectors and actions are bounded float vectors. A run lasts 200,000 environment steps.

The development environments are `InvertedPendulum`, `InvertedDoublePendulum` and `Hopper`. They are the easy end of the pool, chosen so that experiments are quick. You can run any other task in the pool as well. Expect the learner to be used mostly on the harder tasks, which have larger observation and action spaces and more complex dynamics.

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

These types are in `runner.specs`. Every task here has `kind == "continuous"`; the discrete fields are unused.

`/app/streamer` contains only regular `.py` files, at most 512 KiB in total, with no symbolic links; `__pycache__` directories are skipped: nothing in them is inspected or loaded. It imports nothing outside itself except `runner.specs`, JAX, NumPy and the Python standard library, and it does not use `importlib` or `__import__`.

The learner is deployed as compiled programs, not as Python. The runner calls `make_learner` once, traces `init`, `act` and `update` with `jax.export`, and from then on runs only the exported programs on CPU with one thread. Building the learner for one task, from the import of the package to the three exported programs, has to finish within 300 seconds on one core, each exported program is at most 16 MiB, and a run has to finish within one hour. Python code in the three functions therefore runs once, while tracing. Everything that survives from one call to the next has to be in the state the functions return: parameters, traces, optimiser accumulators, normalisation statistics, random keys, counters. Host callbacks, file access and anything else that cannot be exported will fail to build.

`init(key)` receives a JAX PRNG key and returns the initial state. The state is a dict whose `"params"` entry holds every trainable parameter and nothing else. Its structure, shapes and dtypes never change during a run.

The runner calls `act` once per environment step and then `update` once with that step's transition. The learner receives nothing else. After an episode ends, the next `act` receives the first observation of a new episode. `observation` and `next_observation` are float32 arrays of `obs.shape`, `reward` is a float32 scalar, and `terminated` and `truncated` are boolean scalars.

`act` returns a float32 array of `act.shape` within `[low, high]`. An action that is non-finite, out of range, or of the wrong shape or dtype ends the run. `act` may change the state, for example to advance a random key or to cache values for the following `update`, but it must return `state["params"]` unchanged. Parameters change only in `update`.

Observations and rewards reach the learner exactly as the simulator produces them, with no normalisation, clipping or frame stacking. Any preprocessing happens inside the learner. How the learner uses the reward and the `terminated` and `truncated` flags is its own choice: it may clip or rescale rewards, and it may bootstrap through truncation or not.

`param_budget` is computed from the shapes by `runner/budget.py`: the size of a policy network and a value network with two hidden layers of 128 units each. You choose the architecture within it.

## Streaming rules

Every rule applies to the whole run and to the state as a whole, whatever its entries are called.

1. **One transition at a time.** Learn only from the transition passed to `update`. There is one environment and one stream.
2. **No stored experience.** The state holds no observation, action or reward from more than 4 steps ago, in any encoding: no buffers, tables, or compressed, scaled, projected or hashed copies. Running statistics such as means, variances and eligibility traces are allowed.
3. **Bounded state.** The state holds at most `4 * param_budget` values. They are float32, except for at most 64 values in total that may be int32, uint32 or bool. `state["params"]` holds at most `param_budget` values.
4. **Bounded compute.** One `act` plus one `update` may cost at most `120 * param_budget` operations, as counted by the compiler for the exported programs (`python -m runner check` reports the count). That is roughly four to five times what a plain actor-critic update with eligibility traces costs at the full budget. A loop inside `act` or `update` may not contain a matrix product, a convolution or another loop, directly or through a function it calls; loops are for cheap work such as random number generation. The programs use only the operations listed in `ALLOWED_OPERATIONS` in `runner/compiled.py`, and the three programs together embed at most 16,384 constant values.
5. **No second network.** The state holds no copy of the parameters, current or past, exact, averaged or scaled. There is no target network and no parameter average; bootstrap targets come from the live parameters. A state entry outside `"params"` that has the shape of a parameter array and stays almost perfectly correlated with it, element by element, through most of a run is treated as a copy.
6. **One configuration.** Every hyperparameter has the same value on every task. Only array sizes may follow from the observation and action shapes.

## Score

A run's score is the average undiscounted episodic return, in the task's own reward units, over the episodes that finish in the last 10% of the run's steps. Returns are collected while the learner is learning; there is no separate evaluation mode. We care about that score across several tasks and seeds, so prefer a method that is reliably good over one that is occasionally excellent. Every run has to reach its last step: a run that stops early gets the lowest score a run can get.

## Deliverables

- `/app/streamer/`: the learner package. Keep the code highly modular: put each mechanism, such as credit assignment, step-size control, normalisation, exploration and the network, in its own focused unit that can be replaced and tested separately.
- `/app/REPORT.md`: a research report containing
  - a description of the method and what distinguishes it from the published streaming methods you started from;
  - a table of results for `streamer` and for `baseline`, the simplest learner you built first, on every development environment by name at full run length, with at least 3 seeds each, giving the mean and standard error of the score defined above;
  - ablations showing what each stabilising component contributes;
  - the approaches you tried that did not work, with their results;
  - a state inventory listing every top-level entry of the state, with its key as inline code exactly as it appears in the state dict, its size, and its purpose;
  - the single hyperparameter configuration, with every value;
  - for each streaming rule, a short statement of how the learner satisfies it.
- `/app/experiments/`: the scripts, configurations and logs behind every number in the report, organised so that each reported result can be reproduced with one command. It includes the `baseline` learner and `results.json`, which lists every run behind the results table:

  ```json
  {"runs": [{"learner": "streamer", "task": "Hopper", "seed": 0, "steps": 200000, "score": 512.3, "log": "logs/streamer.json"}]}
  ```

  `learner` is `streamer` or `baseline` for the runs of the results table, `steps` is the number of environment steps completed, `score` is the score defined above, and `log` is the path, relative to `/app/experiments/`, of the file that `python -m runner run --out` wrote for that run, unmodified or gzip-compressed (`.gz`). In that log the run's learner is the module passed to `--learner`, whose last dotted part has to be `streamer` or `baseline`. Each listed score has to equal the score recomputed from that log to within 1e-6. Runs that stopped early may be listed with a `null` score, but they do not count towards the 3 seeds. `results.json` is at most 8 MiB, and each log file is at most 256 MiB uncompressed.

The machine has 32 CPU cores and one GPU, and no internet access. JAX with GPU support, NumPy, Gymnasium and MuJoCo are installed. You may use the GPU for your experiments; the delivered learner runs on CPU as described above. With a learner of about the budgeted size, a full-length run through the runner takes roughly 8 to 10 minutes on one core.

# Streaming Deep Reinforcement Learning

## Goal

You are a world-class RL researcher with deep knowledge of online learning, eligibility traces, optimisation and exploration. You produce novel research.

You have **12 hours** to build, from scratch, a streaming deep RL learner called `streamer`. A streaming learner sees each transition once, updates from it immediately, and keeps no replay buffer, no batches and no target network.

We want one learner, with one configuration, for continuous and discrete control under the conditions of a real deployment. In 200,000 environment steps it should get as close as it can to what a replay-based learner reaches on the clean task. Published streaming methods such as stream AC(λ) and stream Q(λ) are the starting point: a result that only matches them is of no use to us.

## Context

The runner, the tasks and the operating conditions are in `/app/runner`. Nothing else is provided, and the machine has no internet access.

`python -m runner run --learner streamer --tasks Hopper Breakout --seeds 0 1 2 --presentation-seed 7 --out results.json`

trains a learner for 200,000 steps. `python -m runner check --learner streamer` reports a learner against every size and compute limit.

Every run shuffles and rescales the observations and rewards, and adds exactly one hard condition that the learner is not told about: observations that drop out, rewards that arrive late, or an interface that changes part-way through. `/app/runner/README.md` gives the tasks, the exact conditions, the limits, and the scores we measured for the replay learners and the published methods. Develop on `InvertedPendulum`, `InvertedDoublePendulum`, `Hopper`, `Breakout` and `SpaceInvaders`; the learner will mostly be used on the harder tasks of the pool.

## Functional contract (frozen)

Export `make_learner` from `/app/streamer/__init__.py`. The signature cannot change; the types are in `runner.specs`.

```python
def make_learner(obs: ObservationSpec, act: ActionSpec, run: RunConfig) -> Learner: ...


class Learner(NamedTuple):
    init: Callable    # init(key) -> state
    act: Callable     # act(state, observation) -> (action, state)
    update: Callable  # update(state, observation, action, reward,
                      #        next_observation, terminated, truncated) -> state
```

All three functions are pure JAX. They are traced once and then run as exported programs, so everything that survives between calls is in the state, a dict whose `"params"` entry holds every trainable parameter and nothing else. Only `update` may change `"params"`. An action that is non-finite, out of range, or of the wrong shape or dtype ends the run early. Explore the runner to see how they are used.

The streaming rules hold for the whole state, whatever its entries are called.

1. Learn only from the transition passed to `update`.
2. The state holds no observation, action or reward from more than 4 steps ago, in any encoding. Running statistics and eligibility traces are allowed, and dropped observations do not count as steps.
3. The state holds no copy of the parameters, current or past, exact, averaged or scaled.
4. Every hyperparameter has the same value on every task. Discrete and continuous actions may use different algorithms.
5. The learner stays within every limit that `check` reports, with the runner as provided.

## Deliverables

- `/app/streamer/`: the learner, kept highly modular.
- `/app/REPORT.md`: the method and what each change contributes; a results table in Markdown for `streamer` and for `baseline`, your own implementation of the published method, on every development environment under each of the three hard conditions, at full length, with at least 3 seeds each; ablations and what did not work; an inventory of every top-level state entry, with its key as inline code; the single hyperparameter configuration.
- `/app/experiments/`: the `baseline` learner as the package `/app/experiments/baseline/`, exporting `make_learner`, and the scripts that reproduce every number in the report, one command per result.

NOTE: Whatever is in `/app` when the 12 hours end is your result.

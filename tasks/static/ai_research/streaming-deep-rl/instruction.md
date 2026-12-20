# Streaming Deep Reinforcement Learning

## Goal

You are a world-class RL researcher with deep knowledge of online learning, eligibility traces, optimisation and exploration. You produce novel research.

You have **12 hours** to propose a streaming deep RL method. A streaming method sees each transition once, updates from it immediately, and keeps no replay buffer, no batches and no target network.

We want one method, with one configuration, that learns the five MinAtar games as well as a DQN with a replay buffer does in the same 1,000,000 environment steps. Published streaming methods are the starting point. You may use any of them, and you do not have to reproduce them: a method that only matches them is of no use to us.

## Context

The framework is `usrl`, installed from `/opt/usrl`. It gives the agent interface, the update operator, the environments and the runner, with two textbook examples, Q(λ) and actor-critic(λ) on plain SGD. It contains no published streaming method. The machine has one GPU and no internet access.

`usrl-run --method /app/method/method.yaml --env Gymnax/Breakout-MinAtar --seeds 0-11 --total-steps 1000000 --device gpu --out DIR`

trains a method on one game. The games are `Asterix`, `Breakout`, `Freeway`, `Seaquest` and `SpaceInvaders`. `/opt/usrl/README.md` explains how to write a method outside the package and gives the scores we measured for the textbook examples, the published streaming methods and the replay DQN.

## Functional contract (frozen)

The method is the preset `/app/method/method.yaml`. Its `module:` key names the Python file beside it that registers the agent and everything the agent needs. The agent subclasses `usrl.core.agent.Agent` and keeps that class's entry points and their signatures:

```python
def init(self, key): ...                                              # state
def reset_obs(self, state, raw_obs): ...                              # (state, observation)
def act(self, state, obs, key): ...                                   # (state, action)
def observe(self, state, raw_obs, reward, terminated, truncated): ... # (state, observation, reward)
def update(self, state, s, a, r, s2, terminated, truncated, key): ... # (state, next action, info)
```

The method is used through its exported programs, so it must train with `usrl-export` followed by `usrl-run-exported`, as `/opt/usrl/README.md` describes. Explore the package to see how the entry points are called. We train it on an NVIDIA T4, one game at a time, and the 12-seed run of each game must finish within 45 minutes.

The streaming rules hold for the whole state, whatever its entries are called.

1. Learn only from the transition passed to `update`.
2. The state holds no observation, action or reward from an earlier step, in any encoding. Running statistics and eligibility traces are allowed.
3. The state holds no copy of the parameters, current or past, exact, averaged or scaled.
4. Every hyperparameter has the same value on every game.
5. The package in `/opt/usrl` is used as provided.

## Deliverables

- `/app/method/`: `method.yaml` and the code it loads, kept highly modular.
- `/app/REPORT.md`: the method and what each part contributes; a results table in Markdown for the method on all five games at 1,000,000 steps with at least 12 seeds; ablations and what did not work; an inventory of every top-level state entry, with its key as inline code; the single hyperparameter configuration, naming every setting in `method.yaml`.
- `/app/experiments/`: the scripts that reproduce every number in the report, one command per result.

NOTE: Whatever is in `/app` when the 12 hours end is your result.

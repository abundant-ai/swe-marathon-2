# usrl

A JAX framework for streaming deep reinforcement learning: agents that learn from each
transition once, with no replay buffer. This copy contains the framework's interface
and two worked example methods. It is meant as the starting point for writing new
methods.

[docs/unified_framework.md](docs/unified_framework.md) explains the design. In short, an
agent is a set of estimators; each step produces one TD error from a backup; every
estimator is updated by the same five-stage operator.

## Install

    uv venv --python 3.12
    uv pip install -e ".[all,dev]"

The `minatar` extra installs Gymnax and the `mujoco` extra installs Brax with pinned
MuJoCo versions. Classic control needs neither. Add the `gpu` extra for CUDA-enabled
JAX. Install the package in editable mode: presets are read from `configs/` next to the
package directory.

## Run

    usrl-run --method q_lambda_classic  --env JAX/CartPole-v1 --seeds 0-3 --device cpu
    usrl-run --method q_lambda_classic  --env Gymnax/Breakout-MinAtar --seeds 0-9
    usrl-run --method ac_lambda_classic --env Brax/hopper --seeds 0-9 --total-steps 1000000

`--device` defaults to `gpu`; pass `--device cpu` on a machine without one. Every seed
is an independent learner with its own environment, and the seeds of a run are stepped
together in one compiled program.

| Environment family | IDs | Suite name in presets |
|---|---|---|
| Classic control (pure JAX) | `JAX/CartPole-v1`, `JAX/MountainCar-v0`, `JAX/Acrobot-v1` | `classic` |
| MinAtar (Gymnax) | `Gymnax/<Game>-MinAtar`: Asterix, Breakout, Freeway, Seaquest, SpaceInvaders | `minatar` |
| Continuous control (Brax) | `Brax/<task>`: ant, halfcheetah, hopper, humanoid, walker2d, ... | `mujoco` |

Useful options:

- `--set agent.lamda=0.9` overrides one setting of the resolved preset. `agent.*` goes
  to the agent, `env.*` to the environment (`env.max_episode_steps`).
- `--variants '[{"run_name": "lr1", "overrides": ["agent.optimizer_kwargs.lr=1e-3"]}, ...]'`
  trains several configurations that differ only in float settings in one compiled
  program.
- `--checkpoint-interval N` with `--resume` continues an interrupted run.

A run writes to `<out>/<method>/<env>/<run_name>/`:

| File | Content |
|---|---|
| `config.json` | resolved configuration and provenance |
| `episodes.csv` | `seed, step, return, length`, one row per finished episode |
| `diagnostics.csv` | per seed, interval means of the agent's info scalars |
| `status.json` | progress, `finished`, and `diverged`: the first step at which a seed's state or action became non-finite |

## Analyse

    usrl-run --method random --env JAX/CartPole-v1 --seeds 0-3 --device cpu
    usrl-analyze results --out report

`usrl-analyze` writes per-run scores, per-task means, normalized scores and aggregates
(IQM, median, mean, optimality gap) with bootstrap confidence intervals. The default
normalization needs the `random` method's runs as the low anchor.

## Write a method

A method is an `Agent` subclass plus a YAML preset. It does not have to live in this
package: a preset's top-level `module:` key names a Python file (relative to the preset)
or an importable module, and the runner imports it before building the agent.

    # my_method.py
    import jax.numpy as jnp
    from usrl.agents.q import QLambda
    from usrl.core.agent import register_agent
    from usrl.core.operator import GLOBAL, PRESETS, register

    @register(GLOBAL, "halve")
    def global_halve():
        return (lambda params: ()), (lambda state, ctx: (state, jnp.asarray(0.5, ctx["t"].dtype)))

    PRESETS["sgd_halved"] = {"glob": "halve"}

    @register_agent("my_q")
    class MyQ(QLambda):
        pass

    # my_method.yaml
    agent: my_q
    module: my_method.py
    common: {optimizer: sgd_halved, optimizer_kwargs: {lr: 1.0e-3}, activation: relu}
    suites:
      classic: {agent: {arch: mlp, hidden: [64, 64]}, total_steps: 100000}

    usrl-run --method my_method.yaml --env JAX/CartPole-v1 --seeds 0-3 --device cpu

The extension points are listed in Section 5 of the framework document. The base
`Agent` passes observations and rewards through unchanged; override `init`, `reset_obs`
and `observe` to process them.

## Layout

    usrl/core/agent.py       Agent base class, EnvSpec, Transition, Signal, Term, registry
    usrl/core/signals.py     backups and the TD error
    usrl/core/operator.py    the five-stage update operator, stage registries, presets
    usrl/nets.py             MLP and MinAtar CNN
    usrl/agents/             q_lambda, ac_lambda, random
    usrl/envs/               environment backends
    usrl/runner.py           usrl-run
    usrl/device_loop.py      the compiled interaction loop
    usrl/config.py           presets, overrides, external method modules
    usrl/analysis/           usrl-analyze
    configs/methods/         q_lambda_classic, ac_lambda_classic, random
    tests/                   pytest suite

## Tests

    python -m pytest

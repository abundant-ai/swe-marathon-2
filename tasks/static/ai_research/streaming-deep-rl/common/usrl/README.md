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

## Exported runs

A method can also be trained in two steps that run in separate processes.

    usrl-export --method my_method.yaml --env JAX/CartPole-v1 --n-seeds 4 --out programs
    usrl-run-exported --programs programs --env JAX/CartPole-v1 --seeds 0-3 --total-steps 100000 --device cpu

`usrl-export` builds the agent as `usrl-run` does and writes its `init`, `reset_obs`,
`act`, `observe` and `update` as serialized `jax.export` programs, each batched over the
given number of seeds, with a `manifest.json`. It ends by printing the matching
`usrl-run-exported` command, including the preset's environment settings as
`--env-kwargs`. `usrl-run-exported` loads only that directory. It does not import the
agent or the method module. It owns the environment, the seeds, the random keys and the
step count, and it writes `episodes.csv`, `diagnostics.csv` and `status.json` in the
formats of `usrl-run`. A run that grades a method works this way, so a method counts
only through its exported programs. For the two worked examples on `JAX/CartPole-v1` and
`Gymnax/Breakout-MinAtar` the two CSV files are byte for byte those of `usrl-run` with
the same seeds and settings. On `Brax/hopper` they are not: the simulator state differs
in its last bits after a few steps, because the same simulator code is compiled inside a
different program, and the trajectories drift apart from there.

Exporting places these limits on a method:

- The five entry points are pure JAX. `jax.debug.print`, `jax.pure_callback` and other
  host callbacks fail at export, and so does anything that lowers to a custom call, such
  as the LAPACK routine behind `jnp.linalg.cholesky`.
- The state keeps the structure, shapes and dtypes that `init` returns. It crosses the
  boundary as a flat dict of leaves named by their path, such as `q/torso/0/w`.
- Seeds stay independent. During training the executor re-evaluates the programs at
  random steps with one seed's inputs replaced and checks that the outputs of the other
  seeds keep their bits. Failures are listed under `probe` in `status.json`, and
  `usrl-run-exported` exits with an error.
- `total_steps` and the number of seeds are fixed at export. A schedule that depends on
  `total_steps` is compiled into the programs, so pass the same value to both commands.
- The program directory is at most 8 MB by default (`--max-bytes`).

`usrl.exported.load` and `usrl.exported.run` are the same two stages as functions.
`run` takes an `on_block` callback that receives the named state leaves after every
block of steps.

## Measured scores

MinAtar, 1,000,000 steps, 12 seeds, on one GPU. Each cell is the mean return of the
episodes that end in the last tenth of the run, averaged over seeds, ± one standard
error. The first two rows are the worked examples in `configs/methods/`. The published
streaming methods and the replay DQN are not part of this package; their scores come
from our own runs of each method with its authors' MinAtar settings.

| Method | Asterix | Breakout | Freeway | Seaquest | SpaceInvaders |
| --- | ---: | ---: | ---: | ---: | ---: |
| `q_lambda_classic` | 0.49 ± 0.01 | 2.27 ± 0.23 | 12.40 ± 3.26 | 0.51 ± 0.01 | 9.24 ± 0.28 |
| `ac_lambda_classic` | 0.50 ± 0.01 | 0.69 ± 0.00 | 0.52 ± 0.04 | 0.24 ± 0.01 | 9.40 ± 0.25 |
| Stream Q(λ), 2024 | 2.14 ± 0.19 | 9.20 ± 0.65 | 22.22 ± 0.29 | 0.40 ± 0.03 | 26.39 ± 0.73 |
| Stream Q(λ), 2026 | 10.90 ± 1.05 | 13.29 ± 1.06 | 52.49 ± 0.92 | 3.09 ± 0.40 | 97.50 ± 2.06 |
| Stream SARSA(λ), 2026 | 8.62 ± 1.20 | 14.71 ± 0.73 | 56.28 ± 0.59 | 7.26 ± 1.71 | 84.83 ± 2.82 |
| Stream AC(λ), 2026 | 3.61 ± 0.15 | 16.16 ± 1.43 | 39.80 ± 0.53 | 3.41 ± 0.18 | 41.04 ± 1.45 |
| Q(λ)-FSD | 20.59 ± 2.01 | 9.05 ± 0.66 | 46.90 ± 1.32 | 13.51 ± 1.54 | 95.21 ± 2.34 |
| AC(λ)-FSD | 26.05 ± 2.76 | 16.89 ± 2.46 | 21.82 ± 1.79 | 6.95 ± 1.31 | 102.78 ± 6.01 |
| DQN with a replay buffer | 34.16 ± 1.20 | 50.84 ± 2.89 | 55.41 ± 0.60 | 3.77 ± 0.28 | 108.82 ± 1.45 |

The replay DQN uses a buffer of 100,000 transitions, batches of 32, a target network,
Adam at 2.5e-4, and 5,000 steps before learning starts.

## Layout

    usrl/core/agent.py       Agent base class, EnvSpec, Transition, Signal, Term, registry
    usrl/core/signals.py     backups and the TD error
    usrl/core/operator.py    the five-stage update operator, stage registries, presets
    usrl/nets.py             MLP and MinAtar CNN
    usrl/agents/             q_lambda, ac_lambda, random
    usrl/envs/               environment backends
    usrl/runner.py           usrl-run
    usrl/device_loop.py      the compiled interaction loop
    usrl/export.py           usrl-export
    usrl/exported.py         usrl-run-exported
    usrl/config.py           presets, overrides, external method modules
    usrl/analysis/           usrl-analyze
    configs/methods/         q_lambda_classic, ac_lambda_classic, random
    tests/                   pytest suite

## Tests

    python -m pytest

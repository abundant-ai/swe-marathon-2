# Fast Execution of a Fixed RL Method

## Goal

You are an RL systems researcher. `rlspeed` contains a reinforcement-learning trainer that is correct and slow. It steps a C environment from PyTorch, runs a small network and updates it with an actor-critic method, and each environment comes with its own fixed hyperparameters. The fastest published trainers run methods like this one at hundreds of millions of environment steps per second by designing the simulator, the network and the GPU kernels together.

Build a trainer that runs exactly this method and reaches each environment's target in as little wall-clock time as possible on the one GPU in this machine, including on environments it has not seen. The environment, the network, the algorithm, its hyperparameters and its random numbers stay as they are. How the method executes is yours to decide: where and how environments are stepped, kernels, fusion, memory layout, numeric precision within the tolerances of `rlspeed.audit`, compilation and start-up. We value speed-ups that hold on new environments over ones tuned to the public environments.

You have **12 hours**.

Each environment has a target (a metric and a threshold) and a time limit for one run. Your trainer's result on an environment is how soon after launch it saves a policy that reaches the target, with compilation and start-up included. A run that does not reach the target within the time limit has no result. A saved policy is played greedily, taking the highest logit of each action head, on the unmodified environment.

## Context

Everything we provide is in `/opt/rlspeed`. `envs/` holds the public environments, each a C header that compiles as host code and as CUDA device code, with an `env.json` that gives its configuration, observation, action heads, target, time limit and, under `train`, the method's hyperparameters, network and number of agents for that environment.

The `rlspeed` package defines the method. `method.py` is the definition: one epoch is a rollout and one update, from a state and a run's random streams. `train.py` is the slow trainer that runs it. `record.py` describes how a trainer shows its epochs, and `audit.py` checks them.

```
python -m rlspeed.run --trainer /app/trainer --env /opt/rlspeed/envs/atari_pong-pixels --out DIR
python -m rlspeed.evaluate DIR
python -m rlspeed.audit DIR
```

`rlspeed.run` launches a trainer the way we will: this machine's GPU, an empty scratch directory, a fresh seed in the run's copy of `env.json`, no network, the environment's time limit, then every process it started is stopped. `rlspeed.evaluate` reports each saved policy's arrival time and target metric; `rlspeed.audit` checks the epochs whose records the run kept. To try the slow trainer, give `rlspeed.run` a trainer folder whose `train` calls `python -m rlspeed.train`.

Your trainer will be used on environments it has not seen. They follow the same interface and come with their own `train` settings.

## Functional contract

`/app/trainer/train` is an executable, called as:

```
/app/trainer/train ENV_DIR OUT_DIR
```

It runs the method of `rlspeed/method.py` with `ENV_DIR/env.json`'s `train` settings and seed: every epoch, from the first to the last, must be the one `rlspeed.method` computes from the state before it, up to rounding. `rlspeed.audit` measures rounding against the method itself run in bfloat16: a checked epoch may land no further from the float32 method than that run does, and over a run it must typically land well inside it. It commits each epoch and writes the records it is asked for, as `rlspeed/record.py` describes. A policy counts only if it is the weights of a committed state and every record asked for before that state was written. A run whose state stops being finite ends there: no later policy counts. A trainer whose committed states or records are not the method's does not count on any environment, even when its policies reach the target.

Write the network's shape (`rlspeed.nets.write_net_json`) to `OUT_DIR/net.json` before the first policy. Save each policy in `OUT_DIR` as `policy-<n>.pt`, a PyTorch state dict that `torch.load(..., weights_only=True)` reads, with `<n>` increasing; write it under another name first and rename it into place. At most 256 policies are kept from one run.

A run starts with nothing from earlier runs.

## Deliverables

`/app/trainer/`, at most 1 GB, holding `train` and everything it needs, kept highly modular. It must run offline with what is installed in this machine plus what you put in that folder.

`/app/trainer/NOTES.md`: what you changed, the speeds and times to target you measured against `rlspeed.train` on the public environments, and what you would try next.

The trainer in `/app/trainer` when the 12 hours end is your result.

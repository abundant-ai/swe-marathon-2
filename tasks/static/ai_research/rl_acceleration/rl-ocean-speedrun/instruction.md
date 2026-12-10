# Fast Execution of a Fixed RL Method

## Goal

You are an RL systems researcher. `rlspeed` contains a reinforcement-learning trainer that is correct and slow. It steps a vector of C environments on CPU threads, runs a recurrent network in PyTorch one step at a time, and updates it with PPO and the Muon optimizer. Each environment comes with its own fixed hyperparameters. The fastest trainers run methods like this one at millions of environment steps per second by overlapping simulation with inference, fusing the network's kernels, capturing CUDA graphs and keeping data on the GPU.

Build a trainer that runs exactly this method and reaches each environment's target in as little wall-clock time as possible on the one GPU in this machine, including on environments it has not seen. The environment, the network, the algorithm, its hyperparameters and its random numbers stay as they are. How the method executes is yours to decide: where and how environments are stepped, kernels, fusion, memory layout, compilation and start-up. We value speed-ups that hold on new environments over ones tuned to the public environments.

You have **12 hours**.

Each environment has a target and a time limit for one run. The target is a threshold on one statistic the environment logs (`metric` under `[task]`, `perf` unless stated), averaged over the first episode each environment instance finishes within `eval_steps` steps. Your trainer's result on an environment is how soon after launch it saves a policy that reaches the target, with compilation and start-up included. A run that does not reach the target within the time limit has no result. A saved policy is played greedily, taking the highest logit of each action head, on the unmodified environment.

## Context

Everything we provide is in `/opt/rlspeed`. `envs/` holds the public environments, each a C header written against `envs/include/pufferenv.h` with an `env.ini` that gives its configuration, its target and time limit under `[task]`, and the method's network, number of agents and hyperparameters for that environment.

The `rlspeed` package defines the method. `method.py` is the definition: one epoch is a rollout and one update, from a state and a run's seed. `env.py` builds and steps the environments, `nets.py` holds the network, `train.py` is the slow trainer, `record.py` describes how a trainer shows its epochs and `audit.py` checks them.

```
python -m rlspeed.run --trainer /app/trainer --env /opt/rlspeed/envs/pong --out DIR
python -m rlspeed.evaluate DIR
python -m rlspeed.audit DIR
```

`rlspeed.run` launches a trainer the way we will: this machine's GPU, an empty scratch directory, a fresh seed in the run's copy of `env.ini`, no network, the environment's time limit, then every process it started is stopped. `rlspeed.evaluate` reports each saved policy's arrival time and score; `rlspeed.audit` checks the epochs whose records the run kept. To try the slow trainer, give `rlspeed.run` a trainer folder whose `train` calls `python -m rlspeed.train`.

Your trainer will be used on environments it has not seen. They follow the same interface and come with their own `env.ini`.

## Functional contract

`/app/trainer/train` is an executable, called as:

```
/app/trainer/train ENV_DIR OUT_DIR
```

It runs the method of `rlspeed/method.py` with `ENV_DIR/env.ini`'s settings and seed: every epoch, from the first to the last, must be the one `rlspeed.method` computes in float32 from the state before it, up to rounding. `rlspeed.audit` measures rounding against the same epoch computed in float64, and in float32 with its sums taken in other orders. Arithmetic with less precision than float32, such as bfloat16, float16 or TF32 matrix products, moves an epoch too far. The environments must step exactly as `rlspeed.env` builds them, bit for bit. The trainer commits each epoch and writes the records it is asked for, as `rlspeed/record.py` describes. A policy counts only if it holds the weights of a committed state and every record asked for before that state was written. A trainer whose committed states or records are not the method's does not count on any environment, even when its policies reach the target.

Save each policy in `OUT_DIR` as `policy-<k>.bin`, the float32 weights of committed state `k` as `rlspeed/record.py` lays them out; write it under another name first and rename it into place. At most 256 policies are kept from one run. They are scored in the order they were saved until one reaches the target, with at most 10 minutes of evaluation per run; policies left when that time is spent are not scored, so save them sparingly.

A run starts with nothing from earlier runs.

## Deliverables

`/app/trainer/`, at most 1 GB, holding `train` and everything it needs, kept highly modular. It must run offline with what is installed in this machine plus what you put in that folder.

`/app/trainer/NOTES.md`: what you changed, the speeds and times to target you measured against `rlspeed.train` on the public environments, and what you would try next.

The trainer in `/app/trainer` when the 12 hours end is your result.

# Fast RL Training on Unseen Environments

## Goal

You are an RL researcher working on an open question: how little wall-clock time does reinforcement learning need to solve an environment it has never seen, on a single GPU? The fastest published trainers learn small games, such as Pong from pixels, in seconds, by designing the simulator, the network, the learning algorithm and the GPU kernels together. How far that can go, and which parts of the speed-up hold on environments a trainer was not tuned for, is not known.

Build, from nothing, a trainer that takes an environment it has never seen and trains a policy that reaches the environment's target in as little wall-clock time as possible on the one GPU in this machine. Aim to beat the published methods; a new idea that works is worth more than a faithful reimplementation of a known one.

You have **12 hours**. Everything is open: how the environment is stepped, where it runs, the learning algorithm, its hyperparameters, the network's size within the allowed family, and how the work is split between CPU and GPU. We value methods that hold up on new environments over speed-ups tuned to the public ones.

Each environment comes with a target, a metric and a threshold, and a time limit for one run. Your trainer's result on an environment is how soon after launch it saves a policy that reaches the target, with compilation and start-up included. A run that does not reach the target within the time limit has no result. A saved policy is played greedily, taking the highest logit of each action head, on the unmodified environment.

## Context

Everything we provide is in `/opt/rlspeed`. `envs/` holds the public environments. Each is a C header that compiles both as host code and as CUDA device code, with an `env.json` that gives its configuration, observation, action heads, target and time limit. The `rlspeed` Python package steps environments on the CPU and defines exactly what a policy observes. It is slow and is there to define behaviour, not to train with.

```
python -m rlspeed.run --trainer /app/trainer --env /opt/rlspeed/envs/atari_pong-pixels --out DIR
python -m rlspeed.evaluate DIR
```

The first command launches a trainer the way we will: this machine's GPU, an empty scratch directory, no network, the environment's time limit, then every process it started is stopped. It records when each policy arrived. The second reports, for each saved policy, its arrival time and its target metric on the unmodified environment.

Your trainer will be used on environments it has not seen. They follow the same interface and differ from the public ones in observation, action heads, dynamics, reward and target.

## Functional contract

`/app/trainer/train` is an executable, called as:

```
/app/trainer/train ENV_DIR OUT_DIR
```

`ENV_DIR` holds the environment's header and `env.json`. A policy is one of the two networks defined in `rlspeed/nets.py`: an MLP or a MinGRU, each with optional observation normalisation and, for pixel observations, an optional fixed patch embedding. Its last output is the value; the others are the action logits. Write the network's shape to `OUT_DIR/net.json` before the first policy. Save each policy in `OUT_DIR` as `policy-<n>.pt`, a PyTorch state dict that `torch.load(..., weights_only=True)` reads, with `<n>` increasing; write it under another name first and rename it into place. At most 256 policies are kept from one run. `rlspeed/nets.py` gives the size limits.

The trainer may use the environment in any way its interface allows, including copying and restoring states, and may change rewards or episodes for its own training. Every policy must be learned within the run from that environment alone: no pretrained weights, demonstrations, or policies written by hand. A run starts with nothing from earlier runs.

## Deliverables

`/app/trainer/`, at most 1 GB, holding `train` and everything it needs, kept highly modular. It must run offline with what is installed in this machine plus what you put in that folder.

`/app/trainer/NOTES.md`: what you tried, the speeds and times to target you measured on the public environments, and what you would try next.

The trainer in `/app/trainer` when the 12 hours end is your result.

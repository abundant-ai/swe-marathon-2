# Fast RL Training on Unseen Environments

## Goal

You are an RL systems researcher. We train small policies with PPO on simple simulated games and control problems. Our trainer is slow: it needs hours for problems that the fastest published trainers solve in seconds. Build a trainer that takes an environment it has never seen and turns it into a strong policy in as little wall-clock time as possible on one A100.

You have **48 hours**. Everything is open: how the environment is simulated, where it runs, the network, the learning algorithm, its hyperparameters, and how the work is split between CPU and GPU. We value methods that hold up on new environments over speed-ups tuned to the public ones.

A run lasts 300 seconds from launch, compilation included. At every moment of a run, the latest policy the trainer has saved is the one we would use. A strong policy saved early is worth more than the same policy saved late, and a trainer that keeps improving until the end is worth more than one that stops. A policy's quality is its mean episode return on the unmodified environment. Steps per second count only through the policies they produce.

## Context

Everything we provide is in `/opt/rlspeed`. `include/rlenv.h` defines the environment interface. `envs/` holds the public environments: each directory has `env.h`, a C99 header that implements the interface and compiles both as host code and as CUDA device code, and `env.json`, which gives the observation size, the action heads and the episode step limit. `starter/` is our current trainer: PyTorch PPO with the environment built as a CPU shared library. It works, slowly.

```
python -m rlspeed.run --trainer /app/trainer --env /opt/rlspeed/envs/pong --out DIR
python -m rlspeed.evaluate DIR
```

The first command launches a trainer the way we will: one A100, an empty scratch directory, no network, 300 seconds, then every process it started is stopped. It records when each policy arrived. The second measures the mean return of each saved policy on the unmodified environment.

Your trainer will be used on environments it has not seen. They follow the same interface and differ from the public ones in observation size, action heads, dynamics and reward.

## Functional contract

`/app/trainer/train` is an executable, called as:

```
/app/trainer/train ENV_DIR OUT_DIR
```

`ENV_DIR` holds `env.h` and `env.json`. Save each policy in `OUT_DIR` as `policy-<n>.onnx`, with `<n>` increasing; write it under another name first and rename it into place. A policy is an ONNX model that maps `obs` (float32, `[batch, obs_size]`) to `logits` (float32, `[batch, sum of the action choices]`). A recurrent policy also takes `state_in` and returns `state_out` (float32, `[batch, state_size]`); the state is zero at the start of every episode. Each head's action is sampled from the softmax of its logits. `/opt/rlspeed/POLICY_FORMAT.md` lists the allowed operators and the size limits.

The trainer may use the environment in any way its interface allows, including copying and restoring states, and may change rewards or episodes for its own training. Every policy must be learned within the run from that environment alone: no pretrained weights, demonstrations, or policies written by hand. A run starts with nothing from earlier runs.

## Deliverables

`/app/trainer/`, at most 1 GB, holding `train` and everything it needs, kept highly modular. It must run offline with what is installed in this machine plus what you put in that folder.

`/app/trainer/NOTES.md`: what you tried, the speeds and returns you measured on the public environments, and what you would try next.

The trainer in `/app/trainer` when the 48 hours end is your result.

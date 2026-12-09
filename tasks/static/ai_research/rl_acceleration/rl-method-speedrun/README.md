# RL method speedrun: a fixed method, executed fast

Author notes. Status: in development (version A of the fixed-method reformulation of
[rl-speedrun](../rl-speedrun/README.md)).

The candidate gets a correct, slow implementation of one actor-critic method (`rlspeed.method`, a
port of FlashRL's torch backend) and must run the same method, epoch for epoch, as fast as possible.
Score: wall-clock time to target on private environments relative to FlashRL's fused `flash` backend
(the hidden fast implementation, pinned 64a404b7), with rl-speedrun's reward rule.

Shared with rl-speedrun: the environment package, the public and private environments, the
replication of FlashRL on the L40S, the reward rule and the verifier's harness. Their history is in
rl-speedrun's README.

## What is fixed and how it is enforced

The method is fixed per environment by `env.json`'s `train` block: hyperparameters, network, number
of agents, and a per-run seed the verifier draws. The seed fixes the initial weights and the run's
random streams (drawn on the CPU, so the same on every device).

A trainer proves it ran the method with epoch records (`rlspeed/record.py`):

1. after every epoch it appends `k <weights> <opt> <env>` sha256 digests of its state to `commits.log`;
2. the harness decides at random (rate 1/32) whether it wants each epoch's record, after the epoch
   was committed, and appends the decision to `ENV_DIR/requests.log`;
3. for each wanted epoch the trainer writes `record-<k>.pt` (state before, actions, state after).

The verifier (`tests/verifier/score_run.py`) then:

- counts a policy only if its weights are a committed state's weights and every wanted record of an
  earlier epoch was delivered;
- checks the committed initial state against the method's;
- audits up to 40 delivered records before the scored policy (`rlspeed/audit.py`): the env replay
  with the recorded actions must be byte-exact; actions must be the method's samples except at near
  ties; every tensor's change must match the reference update within tolerance.

Any failed audit, in any run, disqualifies the submission (reward 0). A cheat on a fraction f of
epochs before the target escapes one run with probability about (1 - 1/32)^(f N); the same strategy
runs in all 18 scored runs.

## Development log

### 2026-12-09, version A built

- `rlspeed.method` matches FlashRL's torch backend bit for bit on the CPU, for a few epochs each of
  MLP + Anvil2 (cookie-state), MinGRU + Muon (cookie-hide) and patch embedding + Adam (cookie-pixels).
- Headroom (Oddish c27d0fd4, L40S, 3 seeds per config): FlashRL's torch backend (CUDA-graph
  rollouts) needs 2.4x to 34x the flash backend's training time, median about 6x. The plain
  reference loop here is slower still.
- CPU negative tests: a 20% larger learning rate, a doubled entropy coefficient, greedy actions and
  temperature-0.9 sampling all fail the audit; honest runs pass with zero error.
- Pending: the flash oracle's audit errors on the L40S (sets the tolerances), `t_ref`
  recalibration, a full oracle trial.

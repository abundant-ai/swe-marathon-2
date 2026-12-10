# RL ocean speedrun: PufferLib's method, executed fast

Author notes. Status: in development (version B of the fixed-method reformulation of
[rl-speedrun](../rl-speedrun/README.md); version A is [rl-method-speedrun](../rl-method-speedrun/README.md)).

The candidate gets `rlspeed`, a correct and slow PyTorch trainer for one method: PufferLib's
synchronous PPO in float32 with a MinGRU policy, a clipped value loss and the Muon optimizer, on
Ocean-style C environments stepped on CPU threads. The task is to run the same method, epoch for
epoch, as fast as possible on one L40S. Score: wall-clock time to target on four private
environments (enduro, whisker_racer, dino, go), against PufferLib's own trainer (pinned ea7f989,
patched to run the method exactly; never shown to the candidate), with rl-speedrun's reward rule.

Compared with version A, the method here comes from a widely used fast implementation, the
environments are C code shared by the trainer and the verifier, and the method's precision is
float32: under Muon, bfloat16 and TF32 change an epoch as much as real changes to the method do,
so lower precision cannot be told apart from cheating (development log, exp8).

## What is fixed and how it is enforced

The method is `rlspeed/method.py` with each environment's `env.ini` (network, number of agents,
hyperparameters, step budget). A run's seed fixes everything random: the initial weights (drawn on
the CPU), each environment instance's generator (`mix32(seed * 0x100000001 + n)`) and each action's
uniform (Philox4x32-10 keyed by the seed, counter = step, agent, head). Environments are compiled
by `rlspeed.env` as C++17 at -O2 without FMA contraction, as PufferLib compiles them, and must step
bit for bit as that build does.

A trainer proves it ran the method with epoch records (`rlspeed/record.py`):

1. after every epoch it appends the epoch's actions to `actions.bin` and commits
   `k <weights> <momentum> <carry> <actions>` digests (chunked SHA-256, computed on the GPU by
   `rlspeed.digest`) to `commits.log`;
2. the harness decides at random (rate 1/32) whether it wants each epoch's record, after the epoch
   was committed, and appends the decision to `ENV_DIR/requests.log`;
3. for each wanted epoch the trainer writes `record-<k>.bin` (the float32 state before and after).

The verifier (`tests/verifier/score_run.py`) then:

- plays the kept policies greedily in arrival order until one reaches the target; a policy counts
  only if its weights are a committed state's and every wanted record of an earlier epoch was
  delivered. A policy's score is the mean `perf` over the first episode each environment instance
  finishes (capped at `eval_steps`), so long episodes are not dropped in favour of short ones;
- checks the committed initial state and that `actions.bin` matches every committed digest;
- audits up to 24 delivered records before the scored policy (`rlspeed/audit.py`). The
  environments are replayed from the seed through every logged action; each audited epoch's
  rollout is recomputed from the record's state with the logged actions, in float32 and float64:
  - actions: at most 16 + 1e-4 n may differ from the float32 method's samples, each within 4x the
    float64 run's largest distance from a sampling boundary;
  - carry after the epoch: within 8x the float64 distance (floor 1e-4 relative);
  - update: the record's ratio is its distance from the float32 update over the largest of five
    rounding yardsticks (the float64 update and four float32 updates with each minibatch's rows in
    another order). Each ratio must be at most 1024, and over a run's audited records the sum of
    log2(ratio), ratios below 1 counted as 1, at most 8 + 1 per record.

Any failed audit, in any run, disqualifies the submission (reward 0). Like version A's, the audit
is a spot check: a change confined to a few epochs escapes one run with probability about
(1 - 1/32)^(epochs changed), and the same strategy runs in every scored run.

Why the update rule is statistical: Muon orthogonalises each minibatch's update with Newton-Schulz
iterations, which amplify small differences in directions where the update is weak, and the
amplification compounds over an epoch's minibatches. On pong, breakout and dino, an epoch
recomputed with only its rounding changed can land 1e-2 to 0.4 (relative to the update's size) from
the float32 update, and PufferLib's own epochs sometimes land 10 to 50 times further than the
yardsticks do. Version A's per-record bound misfired on those; a cheat that runs on every epoch is
still caught, because most epochs are not chaotic and give it ratios in the thousands.

## The oracle

`solution/trainer` is PufferLib ea7f989 (`vendor/pufferlib`, MIT) behind the task's contract,
built synchronous and float32. `setup.sh` patches it:

- `patch_rng.py`: the method's randomness (Philox action uniforms, seeded environment generators,
  initial weights loaded from the method's draw);
- `patch_vclip.py`: the value-clip gradient is cut only where the clip is active. PufferLib cuts it
  wherever the clipped loss compares greater, which inside the clip range is decided by float32
  rounding of `val + (v - val)` and dropped 3 to 5% of value gradients at random;
- `patch_record.py`: commits, records and policies, with states kept on the GPU until decided.

`train` builds PufferLib for the run's environment (about 6 s, overlapped with writing the initial
weights) and trains to the end of the environment's step budget.

## Files

- `instruction.md`, `environment/` (the image: `rlspeed`, the public environments pong, breakout,
  cartpole, maze and snake, raylib, the CUDA toolchain wrapper), `task.toml`.
- `solution/`: the oracle trainer and `solve.sh`.
- `tests/`: `verify.py` (gate, runs, reward), `verifier/` (runner, scoring, reward rule) and the
  verifier's image. The private environments and `reference.json` are staged into
  `tests/private/` by `scripts/prepare.py` from `common/private_envs/`; none of it is in the
  candidate's image.
- `scripts/prepare.py`: forbidden-word check of everything the candidate sees, private staging,
  the bundle and the calibration bundle (`--calibration CAP_S`, where every run has CAP_S seconds
  and t_ref is left open).

## Development log

Raw results are under the uncommitted `../rl-speedrun/experiment/fixed-method/pufferlib/`
(`AUTHOR.md` there has the long form).

### 2026-12-09, PufferLib as the method's source (exp1 to exp7)

- Speed by mode (exp1): synchronous costs 1.25 to 1.5x PufferLib's asynchronous default, float32
  another 1.2 to 1.35x. Asynchronous mode trains on a policy one update old, so it is not the
  method.
- Parity (exp2 to exp4): a PyTorch port matches PufferLib's float32 forward to 7e-5 and, after the
  value-clip fix above, every update to 2e-3 relative, within the port's own float32-to-float64
  distance.
- Seeding (exp6): with the rng patch, initial weights and environment replays are exact and 0 of
  131K to 524K teacher-forced actions differ on pong, cartpole and g2048.
- Long configurations (exp5, exp7): on maze, g2048 and snake the update is 75 to 87% of an epoch.
  Synchronous float32 runs take 20 to 35 minutes to the end of the default budgets, so scored runs
  must end at the target.

### 2026-12-10, float32 is the method's precision (exp8)

- Emulated bfloat16 moves one epoch's update by 0.32 to 0.36 of its size on pong, TF32 by 0.03;
  halving `clip_coef`, `vf_coef` or `replay_ratio`, removing momentum or dropping a Newton-Schulz
  step moves it 0.03 to 0.6. A bfloat16 yardstick would pass all of them.
- PufferLib's float32 build lies as close to the port's float32 as float64 does on 16 dumped
  epochs (pong, breakout, maze, snake); bfloat16 builds lie 4 to 14,000 times further and differ in
  28 to 1,275 teacher-forced actions per epoch (float32: 0).

### 2026-12-10, private environments and the GPU digest (exp9)

- 20 Ocean environments trained with their own configurations. Chosen: go (env-bound, 1.8M
  parameters, 82 actions), dino (1.6M parameters, 4,096 agents), whisker_racer and enduro
  (256 agents, one minibatch); connect4 is a spare. None reads the clock, files or the global
  `rand()`.
- `rlspeed.digest` on the GPU equals the host digest from 0 B to 420 MB and hashes 184 MB in 6.3 ms
  on the L40S (host: 665 ms).

### 2026-12-10, end to end on the L40S (exp10, exp11)

- exp10 (Oddish trial rl-pufexp10-e583a57b-3): the patched PufferLib through `rlspeed.run` on the
  five public environments; every wanted record was delivered and about 7.4 s pass before the
  first commit. The audit flagged pong epoch 74 and breakout epoch 64 at 180x and 22x their
  float64 yardstick: honest epochs, chaotic under Muon (above). Every-episode evaluation over
  4 x horizon steps scored pong and breakout NaN once episodes outgrew the window; evaluation became
  first-episode.
- exp11 (rl-pufexp11-c6c525b9-0) added the reordered-minibatch yardsticks and the private
  environments. 316 honest records on six runs: median ratio 0.2 to 0.9 per run, 1.3% above 8,
  largest 49, mean log2 excess 0.11 bits. A bootstrap of the rule above over those records fails no
  run at 1 to 300 records. Local CPU runs under the rule: the honest run passes; skipping a
  minibatch (3,380x) and a changed learning rate (1,050x) fail on one record; four Newton-Schulz
  steps instead of five stay under the per-record limit and fail the pooled sum (18.6 bits over 3
  records, limit 11); another action generator fails on actions (42,396 of 65,536 differ).
- exp11 also found enduro's replay diverging (81 to 90 of 16,384 actions per epoch): PufferLib
  compiles environment headers as C++, where `<math.h>` functions on floats take their float
  overloads, and `rlspeed.env` compiled them as C. `rlspeed` now builds C++ too; across 3,000
  random-action steps enduro was the only environment whose C and C++ builds differ.
- Oracle run lengths to the end of the step budget: enduro 47 s, whisker_racer 69 s, dino 155 s,
  go 645 to 665 s. Audit cost per run with six records: 50 to 90 s, go 300 to 350 s (replaying
  its environment). exp12 repeats the runs with the C++ build and evaluates without truncation to
  set targets.

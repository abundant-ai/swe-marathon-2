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
  delivered. A policy's score is the mean of the environment's `[task] metric` (`perf` unless
  stated) over the first episode each environment instance finishes within `eval_steps`, so long
  episodes are not dropped in favour of short ones. Evaluation stops after 600 s of play per run
  (`EVAL_BUDGET_S`); policies left then are not scored;
- checks the committed initial state and that `actions.bin` matches every committed digest;
- audits up to 24 delivered records before the scored policy (`rlspeed/audit.py`). The
  environments are replayed from the seed through every logged action; each audited epoch's
  rollout is recomputed from the record's state with the logged actions, in float32 and float64:
  - actions: at most 16 + 1e-4 n may differ from the float32 method's samples, each within 4x the
    float64 run's largest distance from a sampling boundary;
  - carry after the epoch: within 8x the float64 distance (floor 1e-4 relative);
  - update: the record's ratio is its distance from the float32 update over the largest of five
    rounding yardsticks (the float64 update and four float32 updates with each minibatch's rows in
    another order), the yardstick taken as at least 1e-4. Each ratio must be at most 1024, and over a run's audited records the sum of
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

The 1e-4 floor on the yardstick comes from exp12. Late in a converged run the updates are tiny and
all five yardsticks can sit near 1e-5, while PufferLib's epoch picks up a rare discrete change
(about 1e-3 to 4e-3 relative) that none of the reorderings happened to hit: ratios up to 250, a
quarter of the per-record limit. With the floor, the largest honest ratio over 790 GPU records is
49; every cheat's yardstick is above 2e-4, so their ratios do not change.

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
weights) and trains to the end of the environment's step budget, saving 128 policies spread
evenly over it (`prep.py`).

## Files

- `instruction.md`, `environment/` (the image: `rlspeed`, the public environments pong, breakout,
  cartpole and maze, raylib, the CUDA toolchain wrapper), `task.toml`.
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

### 2026-12-10, targets (exp12)

- exp12 (rl-pufexp12-25b5f91b-0): the same runs with the C++ build, every second (public) or fourth
  (private) policy evaluated over 1,024 agents for up to 32,768 steps. Every run passes its audit,
  enduro included. 474 records: largest ratio 250 (pong, late; see the floor above), largest pooled
  sum 16.8 bits (breakout-101, 80 records, limit 88).
- Curves (time from launch, first-episode means): go reaches 0.98 to 0.99 at 89 s on both seeds
  (0.46 at 48 s); go-102 then collapses to 0.45 after 317 s, which time to target ignores. dino
  oscillates early (14.9 at 37 s, 0.7 at 67 s) and rises steadily from 80 s (20 at 87 to 97 s
  and 78 s; 35 to 44 at 158 s). whisker_racer's `perf` grows with episode length (about
  length / 420): 13 at 12 s, 24 to 36 at 16 to 17 s, 66 to 95 at 21 to 25 s, then a plateau
  where many episodes outlast 32,768 steps. enduro's `perf` is days completed / 10: one day by
  13 s and nothing more within PufferLib's 59M-step budget, but its `score` keeps rising (13.9k,
  23.9k at 10 s, 26.1k to 26.5k at 13 to 16 s, 27.6k plateau). Each enduro episode lasts 13,921
  steps, so every evaluation costs about 13 s.
- pong-101 never ends a game after 9 s: both paddles return everything and no episode finishes in
  32,768 steps (nan, 23 s per evaluation). pong-102 and 103 win 21-0 from 8 to 9 s. breakout
  reaches 0.3 at 9 to 10 s and 1.0 at 13 s, with episodes of 15k to 20k steps at the top.
- Targets (`[task]`): go `perf` 0.95; dino `perf` 20; whisker_racer `perf` 30; enduro `score`
  26,000 (`metric`, new); eval_steps a few times the episode length at the target. Public: pong
  0.9 (only the gate's first valid policy is played), breakout 0.3, cartpole 0.95, maze 0.95 and
  snake 0.55 from exp7's curves (maze and snake changed in exp13).
- Evaluation cost: a policy that never finishes episodes plays the full `eval_steps` (about 1 ms per
  step), and a run may keep 256 policies, so evaluation is capped at 600 s of play per run. The
  oracle now saves 128 policies (go every 5 s, dino every 1.25 s) instead of 64, which halves its
  time-to-target granularity and keeps evaluation before the target near 100 s per run.

### 2026-12-10, public targets (exp13)

The public environments as shipped, through `rlspeed.train`, the audit and `rlspeed.evaluate`. All
seven runs passed their audit (largest update ratio 1.24).

- maze levels off near 0.62 by the end of PufferLib's budget (193 s): 0.05 to 0.10 at 37 s, 0.40 to
  0.43 at 95 s, 0.49 to 0.51 at 110 s, 0.55 to 0.56 at 125 s. Its target is now 0.5; at 4.5 s per
  evaluation the oracle spends about 250 s of evaluation reaching it.
- snake is gone. Each instance holds 256 snakes that respawn, so an instance's first finished
  episode is its first snake death: 4 to 6 episodes per evaluation, perf near 0.01 throughout.
- pong-101 again stops finishing games at 8.6 s. Only the gate plays pong, and it stops at the first
  valid policy. breakout reaches 0.3 at 9.1 s, cartpole 0.95 at 7.5 s.

### 2026-12-10, reference times (calibration)

The oracle through the real verifier (`prepare.py --calibration 240 --hours 1`): 8 runs per private
environment, each capped at 240 s, then scored, evaluated and audited as a submission would be. It
is also the first end-to-end run of this verifier: the gate passed on its first valid pong policy,
and all 32 runs passed their audits (up to 24 records checked per run, largest update ratio 2.0).

| env | times to target (s), sorted | t_ref_s (4th) |
| --- | --- | --- |
| enduro | 13.1, 13.5, 13.6, 13.9, 14.3, 14.4, 15.0, 15.1 | 13.9 |
| whisker_racer | 9.5, 10.2, 12.4, 15.0, 16.9, 17.5, 17.8, 17.8 | 15.0 |
| dino | 25.5, 33.1, 35.0, 37.5, 42.9, 52.6, 63.3, 74.7 | 37.5 |
| go | 68.9, 69.2, 72.5, 73.6, 75.2, 78.1, 82.1, 89.8 | 73.6 |

About 8 s of each time is start-up before the first policy. whisker_racer and dino spread widely
from seed to seed, so their two scored runs each carry noise of about ±0.15 in q; enduro and go are
tight. With these values the time limits are 111, 120, 300 and 589 s. A submission that uses every
time limit and the whole evaluation budget costs about 2 h of the verifier's 4 h (8 runs of limit +
600 s), before audits, which were not timed separately; the calibration averaged about 6 minutes
per run in total, the 240 s go runs included.

### 2026-12-10, final oracle trial

The 12-hour bundle with the reference times above, oracle agent. The first attempt failed after 52
minutes of verification when Harbor could not download the verifier directory from Modal (an
infrastructure error, marked retryable; the directory holds only `reward.json` and
`raw_score.json`). The resubmission scored **0.773**; the verifier took 54 minutes.

| env | run | time to target (s) | q |
| --- | --- | --- | --- |
| enduro | 0, 1 | 13.4, 13.4 | 0.81, 0.81 |
| whisker_racer | 0, 1 | 15.1, 13.6 | 0.80, 0.83 |
| dino | 0, 1 | 69.0, 22.6 | 0.62, 0.95 |
| go | 0, 1 | 152.4, 79.1 | 0.59, 0.78 |

The gate passed on its first valid pong policy and every run passed its audit (largest update ratio
1.08). go run 0 took twice as long as any calibration run, and dino's two runs span a factor of
three: the oracle alone scores between about 0.7 and 0.85 depending on seeds, which is the noise a
submission's score carries too.

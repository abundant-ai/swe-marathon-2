# RL method speedrun: a fixed method, executed fast

Author notes. Status: in development (version A of the fixed-method reformulation of
[rl-speedrun](../rl-speedrun/README.md)).

The candidate gets a correct, slow implementation of one actor-critic method (`rlspeed.method`, a
port of FlashRL's torch backend) and must run the same method, epoch for epoch, as fast as possible.
Score: wall-clock time to target on private environments relative to FlashRL's fused `flash` backend
(the hidden fast implementation, pinned 64a404b7), with rl-speedrun's reward rule. Here t_ref is
the oracle's lower median time to target, the 4th fastest of 8 calibration seeds with a miss counted
slower than every hit: the fixed method misses its target on up to half the seeds of some
environments, which leaves the plain median undefined.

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
- audits up to 40 delivered records before the scored policy (`rlspeed/audit.py`). Each record is
  replayed twice from its state before, with the recorded actions: by the float32 reference and by
  the reference rounded to bfloat16 (weights, activations and their gradients). The bfloat16 run's
  distance from the float32 one is the yardstick for rounding. The env replay must be byte-exact;
  no more actions may differ from the float32 reference's than the bfloat16 run's do, and at most
  16 by more than twice its largest; the update, pooled per part, may differ by at most 8 times the
  bfloat16 run's difference, each tensor by 16 times; and over all audited records of the run the
  median of both ratios must stay below 0.5.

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

### 2026-12-09, audit tolerances from the flash oracle

- First GPU audit (Oddish 712fdb1f; raw results under the uncommitted `experiment/`): initial states and env replays
  matched everywhere, but the flash oracle failed most records under fixed tolerances (update
  errors 0.05 to 2.4 relative, a few tens of actions past the 2e-3 tie band). Flash runs the net in
  float16; a single full-batch step through Adam's normalisation and Anvil2's or Muon's
  orthogonalisation turns rounding into 5 to 40% differences on some tensors late in training.
- One real mismatch: FlashRL's CUDA Muon runs Newton-Schulz in float32 (its own tests say bf16 is
  too coarse for near-low-rank gradients), and the method copied torch.optim.Muon's bfloat16. The
  method now uses float32; recall's per-tensor errors dropped from 10-26% to 1-5%.
- Diagnostics (`scripts/auditexp/diag.py`; Oddish c8c41681, trials auditdiag-760be087 and
  auditdiag-muon-318771c4): per record, the oracle's distance from the float32 reference next to the reference
  rounded to float16 or bfloat16 and next to small method changes. Over 960 records on 10
  environments, the oracle's pooled update ratio to the bfloat16 run has median 0.14 to 0.29 per
  environment and max 2.3 (maze, where Anvil2's aggressive Newton-Schulz map occasionally amplifies
  small differences on one matrix); per tensor at most 5.1; differing actions at most 0.69 of the
  bfloat16 run's (median at most 0.24). Medians for changed methods: lr x1.25 0.65 to 3.3, half
  batch 2.1 to 9.1, value coefficient x2 0.87 to 37; lr x1.1 0.26 to 1.3 (not always caught).
  The float16 emulation is not a usable yardstick: its gradients underflow (the loss averages
  over a quarter million samples).
- The audit was rewritten around the bfloat16 yardstick with those margins. CPU checks: honest
  records pass with zero error; lr x1.25, half batch, entropy x2 and one-update policy lag fail every
  record and the run-level median.
- End-to-end on the L40S (Oddish trial rl-method-auditv2-886fb24b-0), oracle and reference trainer
  through `rlspeed.run` on the six private and six public environments, every delivered record
  audited: the oracle passed 1,044 of 1,044 records and every run-level median (pooled update
  ratio median 0.14 to 0.32 per environment, max 3.3 on maze; per tensor max 6.8; action ratio
  median at most 0.20); the reference trainer passed all 1,215 with zero difference. The per-record
  limits were then widened from 5 and 10 to 8 and 16 for margin over the ~720 records one
  evaluation can audit; the run-level medians carry the detection of changed methods. The oracle
  runs 8 to 31 times as many epochs per second as the reference trainer (maze 96 vs 11, recall 217
  vs 12, cartpole-pixels 188 vs 6).

### 2026-12-10, t_ref from the record-writing oracle

- Calibration (`prepare.py --calibration 180`; Oddish trial
  swe-m2-airesearch-rl-method-speedrun-tref-177d0f73-3): the oracle on seeds 9001 to 9008 of each
  private environment, 48 runs, every delivered record audited, no failure. One swingup run ended
  at its non-finite cutoff (epoch 2299) after reaching the target.
- Times to target in seconds, sorted; a dash is a miss:

  | Environment | Hits | Times | t_ref |
  | --- | --- | --- | --- |
  | maze | 4/8 | 9.4, 10.3, 10.8, 13.2, -, -, -, - | 13.2 |
  | recall | 5/8 | 9.4, 9.4, 11.7, 13.9, 14.0, -, -, - | 13.9 |
  | swingup | 8/8 | 12.1, 12.7, 12.8, 12.8, 12.9, 13.2, 13.4, 40.0 | 12.8 |
  | catch | 6/8 | 12.8, 14.3, 14.4, 15.9, 16.1, 16.5, -, - | 15.9 |
  | workshop | 5/8 | 9.5, 10.0, 10.8, 11.3, 13.4, -, -, - | 11.3 |
  | forager | 5/8 | 6.6, 7.2, 7.8, 12.8, 13.6, -, -, - | 12.8 |

- Every miss is the method's own: the run finished all its epochs (maze 5,000 in 55 s) and the
  training-batch metric never crossed the threshold, so only the periodic policies were saved. A
  candidate running the same method on such a seed misses too, up to rounding. Per-seed outcomes
  are chaotic (rounding alone can flip a hit), so the scored seeds were not filtered; the reward a
  perfect candidate can reach is below 1 by the miss rate.
- t_ref is therefore the lower median (table). The earlier values (maze 35.2, recall 10.3, workshop
  14.3, forager 11.8) came from the oracle before it wrote records and from a different miss
  pattern.
- Full oracle trial with these values (default bundle; Oddish trial
  swe-m2-airesearch-rl-method-speedrun-59d339ce-0): reward 0.572, gate passed. 13 of 18 scored
  runs hit the target (maze 1/3, recall 3/3, swingup 3/3, catch 2/3, workshop 1/3, forager 2/3),
  with q from 0.80 to 0.98 on hits. Every wanted record was delivered and the 342 audited records
  all passed (no run-level failure). One swingup run (7302) hit its non-finite cutoff at epoch 1417,
  after its scored policy at epoch 328.

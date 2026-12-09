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
- Pending: `t_ref` recalibration with the record-writing oracle, a full oracle trial.

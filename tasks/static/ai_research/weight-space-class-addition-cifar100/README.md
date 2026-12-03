# Class-incremental CIFAR-100: a learner that keeps learning

Author notes. Candidates see `instruction.md` and what the agent image puts in `/app`.

Version c100-v3 (c100-v2 with the protocol aligned to the paper's code; anchors are being re-measured). The task follows the class-incremental CIFAR-100 experiment of Dohare et al.,
"Loss of plasticity in deep continual learning" (Nature 2024). A ResNet-18 is trained on five
classes, then ten, up to all hundred. At each of the twenty increments it trains on all images of
all classes seen so far, so nothing has to be remembered without data. What is tested is whether the
network can still learn late in the run as well as a freshly initialised one. The candidate writes
the learning algorithm; the network, data, augmentation and schedule of increments are fixed.

The directory name is kept from c100-v1, which was a different task (ten weight files, each from the
previous file and new classes only; it measured forgetting). Its results are in the development log.

| | |
| --- | --- |
| Network | ResNet-18 for 32x32 images, full width (64 to 512 channels), a bias on every convolution, linear 512 -> 100; `environment/app/protocol.py` |
| Increments | twenty of five classes; order `numpy.random.default_rng(seed).permutation(100)`; nothing is reset when classes arrive |
| Data per increment | all classes seen so far, 450 training and 50 validation images per class (the first 50 of each class in the file) |
| Training | 200 epochs per increment, batch 90, flip, random crop from a reflection-padded copy (4 pixels), rotation by 0 to 15 degrees; the best-validation weights of an increment start the next one |
| Deliverable | `/app/submission/learner.py` with a class `Learner` (five methods; `environment/app/base_learner.py` is the base system: SGD 0.1 stepped down, momentum 0.9 carried across increments, weight decay 5e-4) |
| Metric | 100 x (test accuracy on all 100 classes after increment 20 - 0.752, the from-scratch test accuracy on 100 classes), in points |
| Reward | `clip((A - 0.7054) / (0.7521 - 0.7054), 0, 1)`: 0 at the base learner's final accuracy, 1 at the from-scratch level |
| Budget | one A100, 8 CPUs, 32 GB, 8 hours for the candidate; no network |

## Verification and reward

`tests/verify.py` runs the submitted learner through the same `protocol.py` at 200 epochs on the
grading seed (0). Each increment runs in its own process as an unprivileged user, with a training
file holding only the classes available at that increment and a limit of 300 + 100 k seconds. The
verifier then loads the saved weights into a fresh network and tests them on the 100 test images per
available class. A failed or late increment counts as accuracy 0, and so do the later ones. A grader
fault (missing data, unusable reference) exits non-zero and writes no reward.

`tests/reference.json` holds the from-scratch test accuracy per increment and the two anchors.

- **From-scratch accuracies** were measured, not taken from the paper: a freshly initialised
  ResNet-18 trained 200 epochs on the classes of each increment, seed 0 (Oddish experiment
  `lop-replication`, tasks `lop-c100-scratch-p0` to `p3`). They run from 0.848 on 5 classes through
  0.773 on 50 to 0.752 on 100.
- **Anchors are measured** (seed 0, one run each). LOW is the base learner after twenty increments,
  0.7054 on 100 classes, 4.67 points below from-scratch. HIGH is the from-scratch level, 0.7521. On this
  scale our continual-backpropagation replication run (0.7398) scores 0.74 and Shrink and Perturb
  (0.7489) scores 0.93. A learner must beat from-scratch to be clipped at 1.
- **Only the final network is scored** (decided 2026-12-03). Earlier increments are run and logged
  in `details.json` but do not enter the reward. A failed increment still zeroes the later ones.

The from-scratch runs used the replication script (`../weight-space-class-addition/common/plasticity/launch/cifar100/train.py`),
whose validation split differs slightly from `protocol.py`; the class order for seed 0 is the same.
One grading seed means the reward carries single-run noise. We have not measured it yet.

## Reference solution

`solution/learner.py` is continual backpropagation for ResNet-18. It keeps a running utility for the
units of nine groups (the inner convolution of each of the eight blocks, and the 512 pooled
features): mean absolute activation times summed absolute outgoing weight, decay 0.99. Mature units
(1,000 steps) with the lowest utility are re-initialised at rate 1e-5 per unit per step, with their
outgoing weights and momentum set to zero. `scripts/reference_learners/scratch_learner.py` is the
base learner on a re-initialised network.

## Status

- Nine author-side checks pass (`checks/`), including a two-increment CPU run of all three learners.
- Verifier smoke-tested locally on CPU with one epoch and two increments.
- No-op and oracle trials are running on Oddish (experiment `c100-v2-baseline`). No oracle reward yet.
- No solver trials yet. One trial needs up to 8 A100-hours for the candidate and about 2 to 5 for
  the verifier.
- No Oddish audit, no `harbor check`, no task ratings for this version.

## Building and packaging

    python scripts/build_assets.py /path/to/cifar-100-python.tar.gz
    python scripts/package.py          # bundle under experiment/dist/

Upload with the pinned wrapper (`experiment/oddish_pin.py`), which is needed for GPU tasks.

## Development log

| Version | Task Definition | Key Changes | Experiment Link | QA Results |
| --- | --- | --- | --- | --- |
| c100-v1 | CIFAR-10 v9's format on CIFAR-100: half-width ResNet-18 from random weights, ten increments of ten classes, ten weight files; `model_k` may use only `model_{k-1}` and the 5,000 training images of the ten arriving classes. Reward: clip((metric − 0.26) / (0.79 − 0.26), 0, 1), metric = mean accuracy of the ten files on the classes seen so far. One L4, 120 minutes. | New task. PyTorch grader with batch-norm statistics in the weight file; anchors from a GPU lab; reference solution is distillation plus weight aligning. | https://www.oddish.app/experiments/891995a4 (lab: https://www.oddish.app/experiments/cdf4786f) | With placeholder anchors (0 and 1): nop 0, reference solution metric 0.520 in 12.5 minutes. With the real anchors: nop 0 (trial 4); oracle 0.490 (trial 5, metric 0.520, 12 minutes); GPT-6.2 Sol 0.652 / 0.614 / 0.653 (trials 6 to 8); Gemini 4 Neon 0.652 / 0.473 / 0 (trials 9 to 11; the last wrote no file in time); DeepSeek v4.1 Flash 0.136 (trial 14), three more trials failed on a provider error. No final run reads another increment's images. Frozen-feature oracle variants score 0.01 to 0.32, below the reference solution. Author checks: 8 passed. No QA yet. |
| c100-v2 | Nature-paper protocol: full ResNet-18, twenty increments of five classes, 200 epochs on all seen data, candidate writes `learner.py`; reward is test accuracy relative to from-scratch training over increments 11 to 20 | New task in the same directory. Learner interface, fixed protocol, per-increment unprivileged grading, A100 for candidate and verifier, measured from-scratch reference (seed 0), provisional anchors 0 and 2 points | [c100-v2-baseline](https://www.oddish.app/experiments/ca2c1bd0) (no-op, oracle), [c100-v2-solvers](https://www.oddish.app/experiments/3c40ebb9) (one trial per agent; running) | none yet |
| c100-v3 | c100-v2 with the protocol, base learner and reference learner aligned to the paper's code release; reward formula unchanged, anchors `B` and `S` to be re-measured | Convolution biases, the release's initialisation, validation split, augmentation and no output reset in `protocol.py`; momentum carried across increments in the base learner; reference learner is a port of the release's `ResGnT`; shrink-and-perturb reference learner added | [c100-aligned-replication](https://www.oddish.app/experiments/e6fceea6) (base, continual backpropagation, shrink-and-perturb, from scratch; running) | none yet |

### 2026-12-02 (task built)

- Built from the CIFAR-10 task at the user's request ("extend this cifar-10 task to cifar-100 task
  which needs GPU"). Class order and starting weights are drawn from fixed seeds. First nop and oracle
  trials ran on an L4 through the Harbor pin with placeholder anchors: nop 0, oracle metric 0.520.

### 2026-12-03 (01:40 UTC: anchors, checks, solver trials)

- The lab finished after 108 minutes on one L4 (seven runs side by side). Anchors set to 0.26 and
  0.79 in `tests/grade.py` and `instruction.md`.
- One author check was wrong, not the grader: it expected a last layer filled with 3e38 to give
  non-finite outputs, but in float64 it does not. The check now fills every tensor with 3e38.
- Nop, oracle and nine solver trials (GPT-6.2 Sol, Gemini 4 Neon, DeepSeek v4.1 Flash, three each)
  submitted through the pin. Projected GPU use: at most 18 L4-hours for the solver trials.
- Four oracle-variant tasks (experiment `wsca-c100-oracle`,
  https://www.oddish.app/experiments/e85bb2d0) try frozen features after increment 1 with a head built
  from class statistics: LDA with a covariance estimated from each increment's own classes, with and
  without the rotation task, at 60 and 120 epochs, and nearest class mean.

### 2026-12-03 (02:20 UTC: oracle, first solver result, frozen-feature variants)

- Oracle with the real anchors: 0.490 (metric 0.520), the same metric as the placeholder run.
- The four frozen-feature variants all score below the reference solution (table under "Reference
  solution and anchors"), so `solution/solve.py` stays as it is. The reward scale has room above it:
  the first finished solver trial (GPT-6.2 Sol, trial 7) scores 0.614 with a method that combines
  distillation with a discriminant head stored in the last residual block.
- DeepSeek trial 12 failed on a provider error. Trials 3, 15 and 16 are Oddish's description
  writers, not solvers.

### 2026-12-03 (03:20 UTC: GPT-6.2 Sol trials complete)

- GPT-6.2 Sol: 0.652 / 0.614 / 0.653, all above the reference solution (0.490) and well below the
  forbidden joint reference. All three read one increment file per step. Trial 8 stores statistics
  in weights that feed dead channels, the same kind of storage seen in the CIFAR-10 task.
- DeepSeek trials 12 and 13 failed on the provider (HTTP 400 after 14 minutes) and were not retried.

### 2026-12-03 (04:15 UTC: solver trials complete)

- Gemini 4 Neon: 0.652 / 0.473 / 0. The two scored trials replay images generated from the previous
  network, a different route from GPT-6.2 Sol's; the third ran out of time with nothing written.
- DeepSeek v4.1 Flash: 0.136 from the one trial that ran. Of two resubmissions for the failed
  trials, Oddish created one (trial 20) and it failed on the same provider error; not retried again.
- Trials 3 and 15 to 25 other than 20 are Oddish's description and verifier-explanation writers.

### 2026-12-03 (05:55 UTC: rebuilt as c100-v2)

The c100-v1 results did not line up with the Nature paper because that task measured forgetting
(old data withheld), while the paper measures loss of plasticity (all seen data kept). The task was
rebuilt on the paper's protocol. The from-scratch reference comes from our replication runs (four
A100 jobs, about 30 minutes each). The base, continual-backpropagation and Shrink and Perturb
replication runs were still going at this time, so the HIGH anchor is a placeholder. No-op and
oracle trials submitted as task version 3 on Oddish.

### 2026-12-03 (06:20 UTC: reward anchored on the final network)

Scoring changed from the mean gap over increments 11 to 20 to the gap on all 100 classes after the
last increment: reward 0 at the from-scratch test accuracy 0.752, reward 1 at the accuracy of our
continual-backpropagation replication run (still training; 2 points stands in until it ends).

### 2026-12-03 (08:10 UTC: the planned top anchor is unusable)

Our continual-backpropagation replication run ended at 0.740 on 100 classes, 1.2 points below
from-scratch (0.752), so it cannot be the reward-1 level of a reward that is 0 at from-scratch. The
base learner ended at 0.705 and Shrink and Perturb at 0.749. `reference.json` still holds the
2-point placeholder. Solver trials are on hold until the anchors are decided.

### 2026-12-03 (08:25 UTC: anchors set, solver trials started)

Reward is now 0 at the base learner's 100-class accuracy (0.7054) and 1 at from-scratch (0.7521).
Uploaded as a new task version and started one trial each of GPT-6.2 Sol, Gemini 4 Neon and DeepSeek.

### 2026-12-03 (reference learner compared with the paper's ResNet code)

Compared `solution/learner.py` with `lop/algos/res_gnt.py`, `lop/nets/torchvision_modified_resnet.py`
and `lop/incremental_cifar/incremental_cifar_experiment.py` of https://github.com/shibhansh/loss-of-plasticity.
Same: replacement rate 1e-5, maturity 1,000, contribution utility, fan-in Kaiming-normal fresh weights,
batch norm reset to identity, zero outgoing weights. Different:

- **Which units.** The release treats the 17 convolutions and the linear layer as one chain and
  replaces units in all 17: the stem, both convolutions of every block, and the pooled features
  (3,904 units). Ours covers 9 groups: the inner convolution of each block and the pooled features
  (2,432 units). For a block's output channels the release zeroes only the next convolution's input
  weights; the same channels also feed the skip connection and the 1x1 downsample convolutions,
  which it leaves untouched. We left those channels out for that reason.
- **How many.** The release adds rate x (all units of the layer) per step, about 41,000
  replacements over a run; ours adds rate x (mature units), 25,253 measured.
- **Utility.** The release's activation statistic is never decayed (`mean_feature_mag += (1 - decay) * |h|`),
  is not cleared when a unit is replaced, has no bias correction, and uses the mean outgoing weight
  magnitude at the moment of replacement. Ours is a decayed, bias-corrected running average of
  activation x summed outgoing magnitude, cleared on replacement.
- **Momentum.** Ours zeroes the momentum of replaced weights; the release does not touch the optimiser.
- **Convolution biases.** The release's ResNet has biases on every convolution and zeroes them on
  replacement.

Protocol differences found on the way, which affect every learner and not only this one: the
release does not re-initialise the output units of arriving classes for the base system or continual
backpropagation (`reset_head` is false; head resetting is a separate ablation), and its rotation is
0 to 15 degrees in one direction. Our protocol re-initialises arriving output units and rotates by
up to 15 degrees either way. Not changed: solver trials are running against the current protocol.

Whether these differences explain why our run ended 1.2 points below from-scratch has not been tested.

### 2026-12-03 (09:10 UTC: c100-v3, aligned to the paper's code)

The user asked for the implementation to be aligned with the official release. Changed, each after the
file named:

- `protocol.py` (`lop/nets/torchvision_modified_resnet.py`, `lop/incremental_cifar/incremental_cifar_experiment.py`,
  the `mlproj_manager` transforms): a bias on every convolution; Kaiming-normal convolutions, the linear
  layer with gain 1, zero biases; the first 50 images of each class held out for validation (was a seeded
  random 50); augmentation is flip, then a random 32x32 crop from a copy padded by 4 pixels of reflection,
  then a rotation by 0 to 15 degrees with nearest-pixel sampling (was a shift by up to 4 and a rotation by
  -15 to 15 degrees); the output units of arriving classes are no longer re-initialised.
- `base_learner.py`: the momentum buffers are kept across increments, as the release never rebuilds its
  optimiser.
- `solution/learner.py`: rewritten as a port of `lop/algos/res_gnt.py`. All 17 convolutions and the pooled
  features are covered; a layer adds rate x (its number of units) per step once any unit is mature; the
  activation statistic is the release's undecayed sum; fresh weights are normal with standard deviation
  sqrt(2 / fan-in); the optimiser is not touched.
- `scripts/reference_learners/`: the from-scratch learner re-applies the protocol's initialisation at
  every increment (the release's `reset_network`); new `shrink_perturb_learner.py` (noise of standard
  deviation 1e-5 on every parameter after every update).

Kept different on purpose: mixed precision in the base and reference learners (the release trains in
full precision; this keeps a run near 2 hours on an A100), and one process per increment in the verifier.

The anchors in `tests/reference.json` and the instruction (0.7054 and 0.7521) were measured with the
c100-v2 protocol and are stale until the aligned runs finish. Six jobs on A100s re-measure them through
this task's own `protocol.py` (`scripts/replication/`): base, continual backpropagation,
shrink-and-perturb, and from-scratch in three parts, seed 0. Projected cost about 20 to 28 A100-hours.
The three solver trials started at 08:13 UTC run c100-v2 and will be repeated on c100-v3.

Author checks: 10 passed (the shrink-and-perturb learner joined the run-through test).

### 2026-12-03 (09:38 UTC: fewer runs, reward to be re-anchored)

Runs are limited to two per task from here on, at the user's request: the base learner (the no-op baseline) and the continual-backpropagation reference learner (the oracle). The reward is redesigned on those two: `reward = clip((M - M_base) / (M_oracle - M_base), 0, 1)`, 0 at the unchanged base learner and 1 at the reference learner. Here `M` is the test accuracy on all 100 classes after increment 20. The from-scratch and
shrink-and-perturb jobs (`c100al-sp`, `c100al-scr1` to `scr3`) were cancelled; `c100al-base` and
`c100al-cbp` continue and give the two anchors. `tests/reference.json`, `tests/verify.py`, the instruction
and the checks change when both have finished; until then they still describe the c100-v2 anchors.

### 2026-12-03 (11:17 UTC: c100-v2 oracle through the verifier)

Trial 28 (the c100-v2 reference learner, graded by the verifier with the placeholder anchors it was
uploaded with) finished: test accuracy 0.7448 on all 100 classes after increment 20, increment 20 took
1,104 s of its 2,300 s limit. With the c100-v2 anchors that is (0.7448 - 0.7054) / 0.0467 = 0.84; the
recorded reward of 0 comes from the placeholder anchors. The earlier stand-alone replication of the same
learner gave 0.7398, so one run moves by about half a point. The three solver trials (30 to 32) are still
in their agent phase. All of this is c100-v2; the aligned c100-v3 anchor runs are still training.

### 2026-12-03 11:58 UTC (GPT-6.2 Sol scores 1 on c100-v2; training-free variant lab)

- c100-v2 solver trial 30 (codex / GPT-6.2 Sol, experiment 3c40ebb9): reward 1.0, final 100-class test
  accuracy 0.7655 against the from-scratch anchor 0.7521 and the reference solution's 0.7448. Its learner
  is a tuned fine-tuning recipe, not a plasticity method: Gaussian weight perturbation scaled by depth at
  each increment, Nesterov SGD on a warm-up and cosine schedule, label smoothing 0.08, an exponential weight
  average swapped in at the end of each epoch, and CUDA graphs with bfloat16 (27 to 507 s per increment,
  against about 1,100 s for the reference solution at increment 20). Nothing in it breaks the protocol.
  Since the learner owns the optimiser, schedule and loss, the from-scratch anchor measures recipe tuning.
- The user asked whether the task can be made harder along the lines of WeightBench or of the
  zero-gradient task `wsp-continual-image-classification` (experiment 6dfac7e1, another author; 14 trials,
  mean 0.30, each trial either 0 or 0.74 to 0.90).
- Lab `c100tf-lab-a7d4dd1a` (https://www.oddish.app/experiments/5b5eef4a, `scripts/replication/tf_lab.py`):
  this task's network trained on the first 50 classes of the seed-0 order, then 50 classes added in ten
  increments of five with no gradients. Measured: unchanged start weights, class-mean rows, LDA head with
  and without a grid-searched calibration, LDA on frozen features with all data (forbidden ceiling of
  head-only methods), and joint training on 100 classes. Result pending.

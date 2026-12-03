# Class addition on CIFAR-100 without training

Author notes. Candidates see `instruction.md` and what the agent image puts in `/app`.

Version c100-v4. A ResNet-18 trained on 50 CIFAR-100 classes receives the other 50 five at a time. The
candidate writes an editor that changes the weights at each increment from the images of the five new
classes alone: no labelled image of an earlier class, no automatic differentiation, and CPU time for about
ten forward passes. The form follows WeightBench (the top of the scale is a network trained with everything
the candidate is denied) and the zero-gradient editor task `wsp-continual-image-classification`. The network
is the one of the class-incremental CIFAR-100 experiment of Dohare et al. (Nature 2024), which c100-v2 and
c100-v3 replicated; those versions were replaced because a tuned training recipe saturated their reward.

| | |
| --- | --- |
| Network | ResNet-18 for 32x32 images, convolution biases, 100 outputs (11.2 M weights) |
| Instance | a class order and the network trained on its first 50 classes (450 images each, 100 epochs) |
| Increments | ten, five new classes each, 450 training images per class |
| Editor sees | previous weights, the 2,250 new images with labels, 500 unlabelled calibration images of the start classes, its state directory |
| Limits | autograd off; 40 s per increment on 8 CPU cores; state directory at most 16 MiB; `editor.py` at most 200,000 bytes |
| Deliverable | `/app/submission/editor.py` |
| Metric | test accuracy over all 100 classes after increment 10, measured by the verifier on a private instance |
| Scores 0 | 0.4114: the private start checkpoint unchanged |
| Scores 1 | 0.7551: the network trained on all 100 classes at once (not reachable by design) |
| Budget | 8 CPUs, no GPU, 4 hours, no network |

## What is fixed and what the candidate controls

Fixed: the network, the start checkpoint, the class order, what each increment's process can read, the
limits, the accuracy rule. The candidate controls everything inside `Editor.edit` and what it keeps in the
state directory. In the sandbox the candidate may do anything, including gradient training, to design the
editor; only the editor file is graded, and it runs on an instance it has not seen.

## How the limits are enforced

- Each increment is a new process started by `protocol.run_increment`. The verifier runs it as `nobody`.
  The run directory is root-owned except `state/` and `result/`; test images, the reference and the
  grader are root-only.
- The clock starts when the trusted part of the child has loaded its inputs and printed `READY`, before the
  editor file is imported, and the parent kills the child after 40 s.
- After each increment the verifier kills every process of `nobody` and deletes its files under `/tmp`,
  `/var/tmp` and `/dev/shm`, so only `state/` carries over; its size is checked.
- The saved weights are loaded strictly into a fresh network by the root process and tested there.
- Autograd is switched off by replacing the entry points in the child. Code running in that process can
  undo this, so it is a statement of the setting and not a barrier. The barrier is time: on the Oddish
  machines one forward pass over the new images takes about 4 s and one epoch of backpropagation several
  times that.
- Known gaps: the private instance uses the public CIFAR-100 images, so an editor can carry up to 200 kB of
  anything computed in the sandbox from them (for example class statistics for some generic feature
  extractor). It cannot carry weights fitted to the private start checkpoint, which it has never seen.

## Verification and reward

`tests/verify.py` runs the editor through `tests/protocol.py` (byte-identical to the candidate's copy) on
`tests/private/` (class order of seed 1 and its start checkpoint) and tests the weights after every
increment on the test images of the classes seen so far.

    reward = clip((A - L) / (H - L), 0, 1)        A = test accuracy over 100 classes after increment 10

A failed increment counts as accuracy 0 together with all later ones. A grader fault exits non-zero and
writes no reward.

## Reference solution

`solution/editor.py`: the convolutional layers are untouched and the dense layer is rewritten at every
increment as a linear discriminant classifier over all classes seen so far. Means and the pooled covariance
of the start classes come from the calibration images, labelled by the start network. The state is the
class means and one 512 x 512 scatter matrix. It scores well below 1; see the log for the measured value.
A head-only method cannot do much better: the same classifier fitted with every labelled training image of
all 100 classes reaches 0.533 on the sandbox instance, where the reference solution reaches 0.523.

## Status

See the last entries of the development log.

## Building and packaging

    python scripts/build_assets.py /path/to/cifar-100-python.tar.gz SANDBOX_START.pt GRADING_START.pt
    python scripts/package.py            # experiment/dist/<task name>/

The two start checkpoints are the `start_s0.pt` and `start_s1.pt` artifacts of the lab trials
`c100tf-lab-a7d4dd1a-0` and `c100tf-lab-s1-17ed9dab-0` (`scripts/replication/tf_lab.py`, 100 epochs, one
A100, about four minutes each). They are 45 MB each and git-ignored with the data.

## Development log

| Version | Task Definition | Key Changes | Experiment Link | QA Results |
| --- | --- | --- | --- | --- |
| c100-v1 | CIFAR-10 v9's format on CIFAR-100: half-width ResNet-18 from random weights, ten increments of ten classes, ten weight files; `model_k` may use only `model_{k-1}` and the 5,000 training images of the ten arriving classes. Reward: clip((metric − 0.26) / (0.79 − 0.26), 0, 1), metric = mean accuracy of the ten files on the classes seen so far. One L4, 120 minutes. | New task. PyTorch grader with batch-norm statistics in the weight file; anchors from a GPU lab; reference solution is distillation plus weight aligning. | https://www.oddish.app/experiments/891995a4 (lab: https://www.oddish.app/experiments/cdf4786f) | With placeholder anchors (0 and 1): nop 0, reference solution metric 0.520 in 12.5 minutes. With the real anchors: nop 0 (trial 4); oracle 0.490 (trial 5, metric 0.520, 12 minutes); GPT-6.2 Sol 0.652 / 0.614 / 0.653 (trials 6 to 8); Gemini 4 Neon 0.652 / 0.473 / 0 (trials 9 to 11; the last wrote no file in time); DeepSeek v4.1 Flash 0.136 (trial 14), three more trials failed on a provider error. No final run reads another increment's images. Frozen-feature oracle variants score 0.01 to 0.32, below the reference solution. Author checks: 8 passed. No QA yet. |
| c100-v2 | Nature-paper protocol: full ResNet-18, twenty increments of five classes, 200 epochs on all seen data, candidate writes `learner.py`; reward is test accuracy relative to from-scratch training over increments 11 to 20 | New task in the same directory. Learner interface, fixed protocol, per-increment unprivileged grading, A100 for candidate and verifier, measured from-scratch reference (seed 0), provisional anchors 0 and 2 points | [c100-v2-baseline](https://www.oddish.app/experiments/ca2c1bd0) (no-op, oracle), [c100-v2-solvers](https://www.oddish.app/experiments/3c40ebb9) (one trial per agent; running) | none yet |
| c100-v3 | c100-v2 with the protocol, base learner and reference learner aligned to the paper's code release; reward formula unchanged, anchors `B` and `S` to be re-measured | Convolution biases, the release's initialisation, validation split, augmentation and no output reset in `protocol.py`; momentum carried across increments in the base learner; reference learner is a port of the release's `ResGnT`; shrink-and-perturb reference learner added | [c100-aligned-replication](https://www.oddish.app/experiments/e6fceea6) (base, continual backpropagation, shrink-and-perturb, from scratch; running) | none yet |
| c100-v4 | Training-free class addition: ResNet-18 trained on 50 classes, 50 more in ten increments of five; candidate writes `editor.py`, run per increment with autograd off, 40 s on 8 CPU cores, 16 MiB of state, no labelled old data. Reward: clip((A − 0.4114) / (0.7551 − 0.4114), 0, 1), A = test accuracy over 100 classes after increment 10 on a private instance. 8 CPUs, no GPU, 4 hours. | Replaces c100-v3 at the user's decision after GPT-6.2 Sol scored 1 on c100-v2 with a tuned recipe. WeightBench form: 0 = start checkpoint unchanged, 1 = joint training. New protocol, base editor, verifier with per-increment unprivileged processes and cleanup, reference solution (linear discriminant head), sandbox and grading instances on different class orders. | [swe-m2_ai-research_lop_cifar_100](https://www.oddish.app/experiments/f22dbe3d) (lab: https://www.oddish.app/experiments/5b5eef4a) | Lab: see the log. Author checks: 10 passed. With the 120 s limit: nop 0 (trial 35), oracle 0.335 (trial 36, final accuracy 0.5267, about 5 s per increment). Limit then set to 40 s; nop, oracle and one trial per coding agent running. No QA yet. |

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

### 2026-12-03 12:32 UTC (c100-v4: training-free class addition replaces c100-v3)

- User decisions: adopt the WeightBench form for the reward (top of the scale is a reference the candidate
  cannot reach) and replace c100-v3 with the training-free version. The c100-v3 coding-agent trials were
  not run. The c100-v3 replication runs (`c100al-base`, `c100al-cbp`) were left to finish; no task uses them.
- Lab results (`scripts/replication/tf_lab.py`, one A100 each, test accuracy over 100 classes after the last
  increment; the editor-side methods ran on the GPU there):

  | | Sandbox instance (seed 0, `c100tf-lab-a7d4dd1a-0`) | Grading instance (seed 1, `c100tf-lab-s1-17ed9dab-0`) |
  | --- | --- | --- |
  | Start checkpoint on its 50 classes | 0.780 | 0.823 |
  | Start checkpoint unchanged, 100 classes (reward 0) | 0.390 | 0.4114 |
  | Class-mean rows (the base editor) | 0.325 | 0.341 |
  | Linear discriminant head (the reference solution) | 0.523 | 0.527 |
  | Same head with a grid-searched scale and offset per increment | 0.056 | 0.060 |
  | Same head fitted with every labelled training image (forbidden) | 0.533 | 0.540 |
  | Joint training on 100 classes, 100 epochs (reward 1) | 0.750 | 0.7551 |

  The reference solution is expected to score about (0.527 − 0.4114) / (0.7551 − 0.4114) = 0.34. A
  head-only method stops near 0.37; the rest of the scale needs the convolutional features changed
  without gradients.
- Timing on 4 CPU cores (this development container): one forward pass over 2,250 images 12.7 s; an epoch
  of backpropagation about 43 s; the reference solution 13 to 23 s per increment. The limit is 120 s on 8
  cores.
- Built: `environment/app/protocol.py` (network kept from c100-v3; instance helpers, child process,
  `run_stream` shared by the sandbox runner and the verifier), `base_editor.py`, `tests/verify.py`,
  `solution/editor.py`, instruction, task.toml (no GPU), checks (10 passed locally). Removed: the learner
  interface, base and reference learners, `scripts/replication/mkbundle.py` and `run_reference.py`; they
  are at commit `ed9571aa`.
- Not verified locally: the verifier's drop to the unprivileged user (this container's Python is not
  readable by `nobody`). The Oddish oracle trial is its first run.
- Submitted nop and oracle: task `swe-m2_ai-research_weight-space-class-addition-cifar100-85d17530` (new
  version of the same Oddish task), experiment https://www.oddish.app/experiments/f22dbe3d.

### 2026-12-03 12:49 UTC (c100-v4: nop and oracle; time limit 120 s to 40 s; coding agents submitted)

- First upload (120 s limit), experiment https://www.oddish.app/experiments/f22dbe3d: nop 0 (trial 35, no
  editor file), oracle 0.335 (trial 36): final test accuracy 0.5267, the lab's value; per-increment accuracy
  0.665 falling to 0.527; 4.5 to 6.0 s per increment. The unprivileged-user path of the verifier works.
- The Oddish machines are about three times faster than the development container (about 4 s for a forward
  pass over an increment's images against 12.7 s), so 120 s would have allowed several epochs of
  hand-written backpropagation. The limit is now 40 s, about ten forward passes, and the instruction states
  the grading machine's speed. The reference solution uses about 5 s.
- At the user's request the coding-agent trials were submitted with the re-uploaded task: nop, oracle,
  codex / GPT-6.2 Sol, antigravity-cli / Gemini 4 Neon, claude-code / DeepSeek v4.1 Flash, one trial each.

### 2026-12-03 13:53 UTC (c100-v4: second nop and oracle; personal collection)

- With the 40 s limit: nop 0 (trial 38), oracle 0.335 (trial 39, final accuracy 0.5267, 4.2 to 6.3 s per
  increment). Coding-agent trials 40 to 42 are running.
- At the user's request a personal collection was created on Oddish:
  `swe-m2_ai-research_lop_qingyuan`, https://www.oddish.app/orgs/abundant/experiments/0cc7fd87. It holds the
  c100-v4 trials only (35, 36, 38 to 42). New c100-v4 trials are added by trial id; the key in use cannot
  rename the collection or remove trials from it.

### 2026-12-03 14:21 UTC (c100-v4: first coding-agent result; c100-v3 replication finished)

- Trial 40, codex / GPT-6.2 Sol: reward 0.578, final test accuracy 0.610 (0.631, 0.620, 0.610 over the last
  three increments), 9.1 to 10.1 s of the 40 s per increment, 25 minutes of the 4-hour session, no notes from
  the verifier. Its editor (274 lines) goes past a head on the pooled features without gradients through
  the network: it frees 64 channels of the last stage, turns them into carriers that pass pooled
  activations of earlier blocks (output of block 5, inner activation of block 6) to the dense layer,
  corrects the last block's kernel for the removed channels, and fits the head with a hand-written
  preconditioned solver on the widened feature vector, with the calibration images standing in for the
  start classes. The removed parameters are kept in the state directory. It did not undo the autograd
  switch. So the estimate that head-only methods stop near reward 0.37 holds only for the 512 pooled
  features; folding earlier features into the weights is worth about 8 more points of accuracy.
- Trials 41 (Gemini 4 Neon) and 42 (DeepSeek v4.1 Flash) are still running.
- c100-v3 replication (no task uses it now), seed 0, test accuracy after increments 10, 15, 20: base learner
  0.7828, 0.7587, 0.7064; continual backpropagation 0.7934, 0.7764, 0.7585 (40,943 units replaced). After
  the alignment to the paper's code the reference learner ends 5.2 points above the base learner; in
  c100-v2 it ended 3.9 points above (0.7448 against 0.7054).
- A study of all 70 finished coding-agent trials of this task family (behaviour, defects, rule-skirting)
  was done for the user in the session; its working files are not in the repository.

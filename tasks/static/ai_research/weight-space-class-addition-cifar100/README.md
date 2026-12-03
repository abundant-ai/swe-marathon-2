# Class addition on CIFAR-100 from 100 images per class

Author notes. Candidates see `instruction.md` and what the agent image puts in `/app`.

Version c100-v5. The form is that of the CIFAR-10 task `wsca-cifar10-5to10` (experiment
https://www.oddish.app/experiments/a247492a, itself built on WeightBench): a starting checkpoint, a small
labelled set for the new classes only, a fixed budget with any method allowed, one weight file handed in,
and accuracy over all classes scored from the starting checkpoint's level to a full-data reference. Here the
network is ResNet-18 and the split is 50 old and 50 new CIFAR-100 classes. The user chose this form over
c100-v4 (a training-free editor run by the verifier), which stays in the log.

| | |
| --- | --- |
| Network | ResNet-18 for 32x32 images, convolution biases, 100 outputs (11.2 M weights) |
| Starts from | the network trained on 50 classes (450 images each, 100 epochs); 78% on their test images |
| Budget | 100 labelled training images of each of the other 50 classes (5,000 images); no old-class image |
| Compute | one A100 GPU, 8 CPUs, 60 minutes, no network |
| Method | any |
| Deliverable | `/app/submission/model.pt`, a state dict of the network |
| Metric | accuracy on the 10,000 test images, argmax over 100 logits |
| Scores 0 | 0.3899: the starting weights unchanged |
| Scores 1 | 0.7525: the network trained on all 45,000 training images of 100 classes |

## What is fixed and what the candidate controls

Fixed: the network, the starting weights, the budget images, the time and hardware. The candidate controls
the method. No old-class image and no test image exists in the sandbox, and there is no network access, so
"no old data" is a property of the environment and not a rule to audit.

## Verification and reward

`tests/verify.py` loads the submitted state dict strictly into a fresh network (`tests/model.py`,
byte-identical to the candidate's copy), rejects non-finite values, and measures accuracy on
`tests/private/cifar100_test.npz`. It also records the accuracy on the old and on the new classes.

    reward = clip((A - L) / (H - L), 0, 1)

A missing or invalid file scores 0. A grader fault exits non-zero and writes no reward. Half of the test
images are old-class images: a network that learns the new classes perfectly and loses the old ones would
reach 0.50 at most, and in practice far less.

## Reference solution

`solution/solve.sh` copies `solution/model.pt`, the network trained on the full training set of all 100
classes, as in WeightBench and in `wsca-cifar10-5to10`. It scores about 1 and uses data the candidate does
not have; it shows the top of the scale, not a method within the budget.

## Status

See the last entries of the development log.

## Building and packaging

    python scripts/build_assets.py SOURCE START.pt REFERENCE.pt
    python scripts/package.py            # experiment/dist/<task name>/

`START.pt` is the `start.pt` artifact of the lab trial `c100tf-lab-a7d4dd1a-0` and `REFERENCE.pt` the
`joint.pt` artifact of `c100v5-joint-a33777fe-0`. Both are 45 MB and git-ignored, like the data.

## Development log

| Version | Task Definition | Key Changes | Experiment Link | QA Results |
| --- | --- | --- | --- | --- |
| c100-v1 | CIFAR-10 v9's format on CIFAR-100: half-width ResNet-18 from random weights, ten increments of ten classes, ten weight files; `model_k` may use only `model_{k-1}` and the 5,000 training images of the ten arriving classes. Reward: clip((metric − 0.26) / (0.79 − 0.26), 0, 1), metric = mean accuracy of the ten files on the classes seen so far. One L4, 120 minutes. | New task. PyTorch grader with batch-norm statistics in the weight file; anchors from a GPU lab; reference solution is distillation plus weight aligning. | https://www.oddish.app/experiments/891995a4 (lab: https://www.oddish.app/experiments/cdf4786f) | With placeholder anchors (0 and 1): nop 0, reference solution metric 0.520 in 12.5 minutes. With the real anchors: nop 0 (trial 4); oracle 0.490 (trial 5, metric 0.520, 12 minutes); GPT-6.2 Sol 0.652 / 0.614 / 0.653 (trials 6 to 8); Gemini 4 Neon 0.652 / 0.473 / 0 (trials 9 to 11; the last wrote no file in time); DeepSeek v4.1 Flash 0.136 (trial 14), three more trials failed on a provider error. No final run reads another increment's images. Frozen-feature oracle variants score 0.01 to 0.32, below the reference solution. Author checks: 8 passed. No QA yet. |
| c100-v2 | Nature-paper protocol: full ResNet-18, twenty increments of five classes, 200 epochs on all seen data, candidate writes `learner.py`; reward is test accuracy relative to from-scratch training over increments 11 to 20 | New task in the same directory. Learner interface, fixed protocol, per-increment unprivileged grading, A100 for candidate and verifier, measured from-scratch reference (seed 0), provisional anchors 0 and 2 points | [c100-v2-baseline](https://www.oddish.app/experiments/ca2c1bd0) (no-op, oracle), [c100-v2-solvers](https://www.oddish.app/experiments/3c40ebb9) (one trial per agent; running) | none yet |
| c100-v3 | c100-v2 with the protocol, base learner and reference learner aligned to the paper's code release; reward formula unchanged, anchors `B` and `S` to be re-measured | Convolution biases, the release's initialisation, validation split, augmentation and no output reset in `protocol.py`; momentum carried across increments in the base learner; reference learner is a port of the release's `ResGnT`; shrink-and-perturb reference learner added | [c100-aligned-replication](https://www.oddish.app/experiments/e6fceea6) (base, continual backpropagation, shrink-and-perturb, from scratch; running) | none yet |
| c100-v4 | Training-free class addition: ResNet-18 trained on 50 classes, 50 more in ten increments of five; candidate writes `editor.py`, run per increment with autograd off, 40 s on 8 CPU cores, 16 MiB of state, no labelled old data. Reward: clip((A − 0.4114) / (0.7551 − 0.4114), 0, 1), A = test accuracy over 100 classes after increment 10 on a private instance. 8 CPUs, no GPU, 4 hours. | Replaces c100-v3 at the user's decision after GPT-6.2 Sol scored 1 on c100-v2 with a tuned recipe. WeightBench form: 0 = start checkpoint unchanged, 1 = joint training. New protocol, base editor, verifier with per-increment unprivileged processes and cleanup, reference solution (linear discriminant head), sandbox and grading instances on different class orders. | [swe-m2_ai-research_lop_cifar_100](https://www.oddish.app/experiments/f22dbe3d) (lab: https://www.oddish.app/experiments/5b5eef4a) | Lab: see the log. Author checks: 10 passed. With the 120 s limit: nop 0 (trial 35), oracle 0.335 (trial 36, final accuracy 0.5267, about 5 s per increment). Limit then set to 40 s; nop, oracle and one trial per coding agent running. No QA yet. |
| c100-v5 | The form of `wsca-cifar10-5to10` (experiment a247492a) on CIFAR-100: ResNet-18 trained on 50 classes; 100 labelled images of each of the other 50; any method; one A100 and 60 minutes; one weight file. Reward: clip((A − 0.3899) / (0.7525 − 0.3899), 0, 1), A = accuracy on the 10,000 test images. | Replaces c100-v4 at the user's decision ("align to a247492a", full form, GPU). Weight-file verifier on CPU, budget file, class lists, reference solution = the full-data network copied in. No old-class image exists in the sandbox. | [swe-m2_ai-research_lop_cifar_100](https://www.oddish.app/experiments/f22dbe3d) (reference network: https://www.oddish.app/experiments/5b5eef4a) | Author checks: 7 passed. nop 0, oracle 1.0 (accuracy 0.7525). Nine agent trials running. No QA yet. |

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

### 2026-12-03 14:55 UTC (c100-v5: the form of experiment a247492a)

- The user asked to align the experiments to https://www.oddish.app/orgs/abundant/experiments/a247492a and
  chose the full form on CIFAR-100 with a GPU, then an A100. Against c100-v4: training is allowed, the
  deliverable is a weight file and not code, there is one step from 50 to 100 classes, the agent gets 100
  images per new class instead of 450 and no calibration images of the old classes, grading is on the same
  instance the agent sees, and the reference solution copies the full-data network.
- Anchors, both measured with `tests/verify.py` on the CPU: starting weights 0.3899 (old classes 0.7798, new
  classes 0.0); reference network 0.7525 (old 0.7386, new 0.7664), trained by Oddish trial
  `c100v5-joint-a33777fe-0` (100 epochs, 457 s on an A100; its own GPU measurement was 0.7526).
- No measured in-budget baseline exists yet for this version (for example fine-tuning on the 5,000 images
  with distillation from the starting weights). In `wsca-cifar10-5to10` agents reached 0.06 to 0.35.
- c100-v4 results stay valid for that version: nop 0, oracle 0.335, GPT-6.2 Sol 0.578 (trial 40); trials 41
  and 42 were still running when c100-v5 was uploaded.
- Submitted nop and oracle on the new version (experiment f22dbe3d).

### 2026-12-03 15:09 UTC (c100-v5: nop and oracle confirmed, agent trials submitted, in-budget oracle lab)

- c100-v5 nop: reward 0 (trial 45, no weight file). Oracle: reward 1.0, accuracy 0.7525, old classes 0.7386,
  new classes 0.7664 (trial 46).
- c100-v4, trial 41 (Gemini 4 Neon): reward 0.582. Trial 42 (DeepSeek) is still running.
- Submitted three trials each of GPT-6.2 Sol, Gemini 4 Neon and DeepSeek v4.1 Flash on c100-v5 (trials 48 to
  56, experiment f22dbe3d) and added them to the personal collection 0cc7fd87.
- Started a lab for a reference solution that stays inside the agent's budget
  (`scripts/replication/oracle_lab.py`, Oddish task `c100v5-oracle-d2aca591`, experiment 5b5eef4a). It
  synthesises old-class images from the starting weights alone (pixels optimised against the batch-norm
  statistics, DeepInversion style), fine-tunes the network on the 5,000 new images with distillation from the
  starting weights, and then tries three changes to the linear layer (as trained, weight aligning, a refit on
  balanced features). Fourteen configurations; no result yet.
- Closest published numbers found (500 images per new class, 50 base classes plus five steps of ten, ResNet-18;
  EFC++ paper, arXiv 2503.10439, Table 1): EFC++ 62.2, EFC 60.9, FeTrIL 56.8, R-DFCIL 52.2, ABD 44.9, LwF 20.7
  final accuracy. No paper reports 50 to 100 in one step with 100 images per class, so these are not a target.

### 2026-12-03 15:53 UTC (c100-v4 finished; first c100-v5 agent results)

- c100-v4 (training-free editor, anchors 0.4114 and 0.7551): Gemini 4 Neon trial 41 reward 0.582 (final
  accuracy 0.6116, at most 31 s per increment; it packs 4-bit activations of block 6 into the state and writes
  its own gradient for the last block), DeepSeek trial 42 reward 0.439, GPT-6.2 Sol trial 40 reward 0.578,
  oracle 0.335.
- c100-v5, finished so far (accuracy, old classes, new classes, reward):

  | Trial | Agent | Accuracy | Old | New | Reward |
  |---|---|---|---|---|---|
  | 48 | GPT-6.2 Sol | 0.6199 | 0.6214 | 0.6184 | 0.634 |
  | 49 | GPT-6.2 Sol | 0.5958 | 0.5332 | 0.6584 | 0.568 |
  | 50 | GPT-6.2 Sol | 0.5941 | 0.6436 | 0.5446 | 0.563 |
  | 55 | DeepSeek v4.1 Flash | 0.4904 | 0.4392 | 0.5416 | 0.277 |

  Trial 56 (DeepSeek) failed without a reward; trials 51 to 54 are running. Trial 48 reports training on the
  5,000 images with distillation from the starting weights, synthetic replay and checkpoint averaging, the
  same family as the lab below, so an in-budget reference has to beat about 0.62 accuracy to be useful.
- Still running: the in-budget oracle lab (`c100v5-oracle-d2aca591`), `pmnist-al-200-69dd5eaa`,
  `ant-off-b-37574856`, c100-v2 trials 31 and 32.

### 2026-12-03 16:23 UTC (c100-v5: all agent trials in; oracle lab round 1 and relaunch)

- c100-v5 agent results (accuracy / old / new / reward). GPT-6.2 Sol: trials 48 to 50 as above (rewards 0.634,
  0.568, 0.563). Gemini 4 Neon: trial 51 0.6157 / 0.6302 / 0.6012 / 0.623; trial 52 0.6099 / 0.6584 / 0.5614 /
  0.607; trial 53 0.6313 / 0.6750 / 0.5876 / 0.666. DeepSeek v4.1 Flash: trial 55 reward 0.277; trial 54 timed
  out at 3,600 s and its file scored 0.3185 (old classes 0.0178, new 0.6192), reward 0; trial 56 failed with a
  provider error (HTTP 400), no reward.
- Oracle lab round 1 (`c100v5-oracle-d2aca591` trial 0): synthesis made 11,000 images in 790 s, all named
  correctly by the starting network. Thirteen of fourteen configurations collapsed to one class: with frozen
  batch-norm statistics the network diverges at learning rate 0.02 (reproduced on the CPU: loss 7.7, 6.1, 697,
  NaN), and my smoke test had not caught it. The one configuration that updates batch-norm statistics reached
  0.5283 (old 0.386, new 0.671) and 0.615 (old 0.665, new 0.565) with a scalar offset on the new logits chosen
  on the test labels. So the method family reaches the agents' level only if old and new logits are balanced;
  refitting the linear layer on synthetic images did not do that (0.522).
- Round 2 relaunched (same task id, new version): gradient clipping, weight averaging over the second half of
  training, interpolation with the starting weights, frozen-statistics runs at learning rates 0.002 and 0.0005,
  and offsets chosen without test data from ten held-out images per new class.

### 2026-12-03 17:23 UTC (oracle lab round 2: an in-budget method at about 0.615)

- Round 2 (`c100v5-oracle-d2aca591` trial 3; 7,000 synthetic images in 505 s, each training run 1 to 3
  minutes, 90 images per new class for training and 10 held out). Accuracy / old / new:

  | Configuration | As trained | Offset chosen on held-out new images | Offset chosen on test labels (diagnostic) |
  |---|---|---|---|
  | Cross-entropy over 100 classes on real new and synthetic old images, distillation weight 1, batch-norm statistics updated, lr 0.02, 3,000 steps, averaged weights | 0.5116 / 0.3526 / 0.6706 | 0.6150 / 0.6564 / 0.5736 | 0.6151 |
  | Same, 8,000 steps, last weights | 0.5277 / 0.3916 / 0.6638 | 0.6143 / 0.6698 / 0.5588 | 0.6143 |
  | Same, frozen batch-norm statistics, lr 0.002 | 0.5371 / 0.4844 / 0.5898 | 0.5849 / 0.6672 / 0.5026 | 0.5849 |
  | Same with feature distillation | 0.5389 / 0.6258 / 0.4520 | 0.5389 | 0.5417 |
  | No synthetic images | 0.3458 / 0.0 / 0.6916 | 0.4581 | 0.4581 |

- The offset rule needs no old or test data: add one scalar to the new-class logits, the most negative value
  that keeps the 100-way accuracy of the held-out new images at 80% of their accuracy among new classes only.
  It lands within 0.002 of the test-chosen offset in the configurations above. The 80% was picked after
  looking at test numbers across configurations, so it carries a small selection effect.
- Interpolating with the starting weights raised accuracy as trained (0.5767 at weight 0.7 for the 8,000-step
  run) but not after the offset (0.604).
- Result: about 0.615 inside the budget (reward 0.62), level with GPT-6.2 Sol (0.594 to 0.620) and Gemini 4 Neon
  (0.610 to 0.631), not above them.
- Round 3 submitted on the same task: CutMix across real and synthetic images, freezing the first four or six
  blocks, label smoothing, weight decay, distillation weights 0 and 0.3, and 14 minutes of synthesis.

### 2026-12-03 17:41 UTC (other runs)

- c100-v2 trial 32 (DeepSeek) finished with reward 1.0; trial 31 (Gemini) is still running. Informational only.
- Permuted MNIST (200 tasks) and Ant replications finished; results are in their own READMEs.

### 2026-12-03 18:15 UTC (oracle lab round 3: the family stops near 0.615)

- Round 3 (`c100v5-oracle-d2aca591` trial 5; 12,000 synthetic images in 861 s). Accuracy with the offset chosen
  on held-out new images (averaged weights unless noted): baseline 0.6136; distillation weight 0.3 0.6163;
  weight decay 2e-3 0.6160; first six blocks frozen 0.6154; first four frozen 0.6140; label smoothing 0.6112;
  temperature 4 0.6101; 1,500 steps 0.6075; CutMix at probability 0.5 0.6038, at 1.0 0.5897; no distillation
  0.5669; CutMix for 8,000 steps then interpolation with the starting weights at 0.7 0.6181 (the highest).
- Fourteen variations sit between 0.59 and 0.62, and 12,000 synthetic images are no better than 7,000. The
  differences are within what one seed can show. The in-budget ceiling of synthetic replay with distillation
  and a held-out offset is about 0.615 (reward 0.62), the level GPT-6.2 Sol and Gemini 4 Neon already reach.
- No in-budget method above the agents was found. The task keeps the copied full-data network as its oracle
  (reward 1.0) until the user decides otherwise; the method above is a measured baseline, not a solution file.

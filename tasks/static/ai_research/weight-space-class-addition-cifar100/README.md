# Weight-space class addition, CIFAR-100

Author notes. Candidates see `instruction.md` and what the agent image puts in `/app`.

The GPU version of the sibling task `weight-space-class-addition` (v9 there). Teach a half-width
ResNet-18 the hundred CIFAR-100 classes ten at a time, starting from random weights. After each of
the ten increments the candidate hands in a weight file that must classify every class seen so far.
The file of an increment may be computed only from the previous file and the images of the ten
classes that have just arrived.

| | |
| --- | --- |
| Network | ResNet-18 for 32x32 images at half width (stem and blocks of 32, 32, 64, 64, 128, 128, 256, 256 channels, batch norm, global average pool, linear 256 -> 100); about 2.8 million weights; `environment/inputs/model.py` |
| Starts from | random weights (PyTorch default initialisation of `Net()`, seed 20261209) |
| Increments | ten of ten classes; the order is `numpy.random.default_rng(20261208).permutation(100)` |
| Data per increment | all 500 training images of each of the ten arriving classes (5,000 images) |
| Rule | `model_k` comes from `model_{k-1}` and `increment_k.npz` only; no earlier images, no side state |
| Deliverable | `model_1.safetensors` to `model_10.safetensors` (102 float32 tensors each, 11.3 MB), plus the code of the run for a reviewer |
| Metric | mean over the ten files of the accuracy on the test images of the classes seen so far, argmax over those classes |
| Scores 0 | 0.26: training on each increment's images in turn (measured 0.2557) |
| Scores 1 | 0.79: the network trained at every increment on all classes seen so far (measured 0.7917), which the rule forbids |
| Budget | one L4 GPU, 4 CPUs, 16 GB, 120 minutes, no network |

## Differences from the CIFAR-10 task

- The network has batch normalisation, so a weight file also holds running means and variances, and
  the verifier runs the model in evaluation mode with PyTorch (float64, CPU), not a NumPy forward pass.
- There is one linear layer after the pooled features, not two. The CIFAR-10 reference solution keeps
  a covariance matrix in `fc1`; that place does not exist here.
- Training needs a GPU: 60 epochs on one increment take about one minute on an L4, and the joint
  reference trains on 5.5 times as many images (an estimated hour; it was only run alongside six other jobs).

## How the rule is enforced

As in the CIFAR-10 task, by instruction and by the code the candidate leaves in
`/app/submission/code/`, not by the sandbox: every class is new at some increment, so all 50,000
training images are in `/app/inputs`. The verifier checks only the ten files.

## Verification and reward

`tests/grade.py` loads `model_k` into `Net`, in evaluation mode and float64 on a CPU, and scores it on
the 100 x 10k test images of the classes seen through increment k, with the argmax over those
classes' logits. The test file is pinned by SHA-256.

    metric = mean of the ten accuracies
    reward = clip((metric - 0.26) / (0.79 - 0.26), 0, 1)

A missing or invalid file, or one with non-finite outputs, counts as accuracy 0 for its increment
and the others still count. Missing or altered private data raises before a reward is written.

## Reference solution and anchors

`solution/solve.py`, run in the sandbox by `solve.sh` (about 12 minutes on an L4). Increment 1 trains
on its ten classes. Each later increment trains a copy of the previous network on the ten new classes
with cross-entropy over the new logits and a distillation term that keeps the earlier classes' logits
close to the previous network's (Learning without Forgetting), then rescales the new rows of the last
layer to the mean norm of the earlier rows (weight aligning).

Method lab on Oddish (`c100-lab-a-5549e77f`, one L4, 60 epochs per increment, seed 0; accuracy after
increments 1, 2, 5 and 10):

| Method | Width | 10 | 20 | 50 | 100 classes | mean of ten |
| --- | --- | --- | --- | --- | --- | --- |
| Train on each increment in turn | 32 | 0.83 | 0.46 | 0.18 | 0.09 | 0.2557 |
| Train on each increment in turn | 64 | 0.84 | 0.46 | 0.18 | 0.09 | 0.2577 |
| Distillation | 32 | 0.82 | 0.76 | 0.51 | 0.33 | 0.5229 |
| Distillation plus weight aligning (reference solution) | 32 | 0.83 | 0.77 | 0.52 | 0.33 | 0.5291 |
| Distillation plus weight aligning | 64 | 0.83 | 0.77 | 0.52 | 0.34 | 0.5296 |
| All seen classes at every increment (forbidden) | 32 | 0.83 | 0.86 | 0.81 | 0.74 | 0.7917 |
| All seen classes at every increment (forbidden) | 64 | 0.85 | 0.87 | 0.82 | 0.77 | 0.8113 |

The task uses width 32. Doubling the width changes no method by more than 0.02, so the smaller
network was kept. The anchors are the width-32 rows rounded to two decimals. The reference solution
lands near the middle of the scale (about 0.5); a frozen-feature method like the CIFAR-10 reference
solution is being tried (see the log).

## Running on Oddish

GPU trials need the Harbor pin described in the CIFAR-10 README (Oddish's default Harbor rejects the
`modal_exact_gpu_type` option its own server injects). Submit with
`python experiment/oddish_pin.py run <bundle> -c <sweep>.yaml -E <experiment>`, run with the Python
of the `oddish` tool, in place of `oddish run`.

## Status

- Author checks: 8 passed. Not done: Oddish QA review, `harbor check`, task ratings.
- The rule is enforced by instruction, as in the CIFAR-10 task.
- Anchors come from one seed.

## Building and packaging

`python scripts/build_assets.py /path/to/cifar-100-python.tar.gz` writes the test file, the ten
increment files and the starting weights (all git-ignored), both copies of `spec.json` and
`scripts/manifest.json`. `python scripts/package.py` stages the runtime bundle.
`python -m pytest checks` runs the author checks.

## Development log

| Version | Task Definition | Key Changes | Experiment Link | QA Results |
| --- | --- | --- | --- | --- |
| c100-v1 | CIFAR-10 v9's format on CIFAR-100: half-width ResNet-18 from random weights, ten increments of ten classes, ten weight files; `model_k` may use only `model_{k-1}` and the 5,000 training images of the ten arriving classes. Reward: clip((metric − 0.26) / (0.79 − 0.26), 0, 1), metric = mean accuracy of the ten files on the classes seen so far. One L4, 120 minutes. | New task. PyTorch grader with batch-norm statistics in the weight file; anchors from a GPU lab; reference solution is distillation plus weight aligning. | https://www.oddish.app/experiments/891995a4 (lab: https://www.oddish.app/experiments/cdf4786f) | With placeholder anchors (0 and 1): nop 0, reference solution metric 0.520 in 12.5 minutes. With the real anchors: nop 0 (trial 4); oracle (trial 5) and nine solver trials (6 to 14, three per agent) running. Author checks: 8 passed. No QA yet. |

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

# Online Permuted MNIST: a learner that keeps learning

Author notes. Draft: the protocol and learners exist, the candidate brief, verifier and images do not yet.

After the Online Permuted MNIST experiment of Dohare et al., "Loss of plasticity in deep continual
learning" (Nature 2024). A small feed-forward network learns MNIST under one pixel permutation after
another, one image at a time. Plain backpropagation learns each new permutation a little worse than the
last. The candidate writes the learning algorithm; the network, the data stream and its order are fixed.

| | |
| --- | --- |
| Stream | 200 tasks (the paper uses 800; shortened so one run takes about 5 hours); each is MNIST under a new pixel permutation, 60,000 images once each in random order |
| Updates | one image per update; no mini-batches, no second pass |
| Network | 784 -> 100 -> 100 -> 100 -> 10, ReLU, Kaiming-uniform weights (the paper's main network has 2,000 units per layer; 100 is one of its sizes) |
| Deliverable (planned) | `learner.py` with a class `Learner`; `update(x, y)` is called for every image |
| Base learner | SGD, step size 0.003 |
| Reference learner | continual backpropagation (replacement rate 1e-5, maturity 100, decay 0.99), hand-written forward and backward pass |
| Budget | one GPU (three hidden layers of 2,000 units, one image at a time); speed being measured |

## Planned verification and reward

Not built. Plan: the verifier runs the submitted learner on a permutation sequence the candidate has not
seen, one unprivileged process per task, each given a file with only that task's already permuted
stream, so a learner cannot look ahead. The protocol reports online accuracy, but it runs in the
learner's process and could be tampered with. So the verifier also loads the network saved after each
task and measures its accuracy on that task's permuted test images itself; the reward is built from
that number over the later tasks, between the base learner (0) and a measured stronger level (1).

Open points: a learner could read the task file and make extra passes over it; a per-task time limit
bounds this. End-of-task test accuracy is a stand-in for the paper's online accuracy and has to be
checked against it in the replication.

## Task design dimensions

| Dimension | Argument | Evidence so far | Next validation |
| --- | --- | --- | --- |
| Novelty | Maintaining plasticity under continual learning; the submission is an algorithm run by a fixed protocol, not a trained artefact. Sibling tasks in this repository use the same idea on other problems (`../weight-space-class-addition-cifar100`, `../plasticity-ant-locomotion`, `../plasticity-permuted-mnist`, `../plasticity-continual-imagenet`); whether to keep all of them is open. External comparison unverified. | none | compare with public research-benchmark tasks |
| Verifiability | Accuracy of saved networks on permuted test images is measured by the verifier; anchors are measured runs. | protocol runs locally | build the verifier; measure seed variance |
| Realism | A researcher asked to keep a continually trained network learning would run these experiments. | none | none planned |
| Difficulty | The candidate has to find why plain training degrades over a long run and a remedy that holds, with runs that take hours. | none | solver trials |
| Initial feasibility | The paper reports that continual backpropagation and L2-style regularisation keep performance up. | pending replication | Oddish experiment `pmnist-lop-replication` |

No task ratings yet: `harbor check` has not been run.

## Development log

| Version | Task Definition | Key Changes | Experiment Link | QA Results |
| --- | --- | --- | --- | --- |
| pmnist-v0 (draft) | Online Permuted MNIST, 400 tasks, 100-unit network; candidate writes `learner.py`; reward planned from late-task accuracy between measured anchors | Protocol, base learner, reference learner, replication bundle | [pmnist-lop-replication](https://www.oddish.app/experiments/8adff73b) (running) | none |

### 2026-12-03 (draft and replication)

Wrote `environment/app/protocol.py`, `environment/app/base_learner.py` and `solution/learner.py` (a PyTorch
port of the NumPy learner in `../weight-space-class-addition/common/plasticity/permuted_mnist_learner.py`).
Local smoke test, two tasks of 20,000 images: base 0.881 and 0.897 online accuracy, reference 0.881 and
0.895; about 1,400 and 1,750 images per second. A two-task probe ran on Oddish. Submitted base and
continual backpropagation on seeds 0 to 2 at 400 tasks (about 5 hours expected). Nothing measured yet.

### 2026-12-03 (checked against the paper's code)

The user pointed to the paper's code release (https://github.com/shibhansh/loss-of-plasticity). Read
from its configuration files and compared with this draft:

- Matches: 60,000 images per task, one image per update, step size 0.003, three hidden layers,
  continual backpropagation with "adaptable contribution" utility, accumulated replacement, maturity
  100, decay 0.99. The release sweeps replacement rates 1e-4, 1e-5 and 1e-6; this draft uses 1e-5.
- Different by choice: 100 units per layer and 400 tasks here, 2,000 units and 800 tasks in the
  release's main configuration (which runs on a GPU).

### 2026-12-03 (09:10 UTC: aligned to the paper's code)

Read `lop/permuted_mnist/online_expr.py`, `lop/algos/cbp.py`, `lop/algos/gnt.py`, `lop/nets/deep_ffnn.py`
and the `cfg` files line by line and changed the draft to match:

- **Scale.** Three hidden layers of 2,000 units and 800 tasks (was 100 units and 400 tasks). The
  protocol now runs on the GPU when there is one; at this width a CPU core manages about 40 images per
  second.
- **Initial weights.** The output layer uses the gain for a linear layer (bound sqrt(3 / fan-in)); the
  hidden layers keep sqrt(6 / fan-in).
- **Continual backpropagation.** Mean instead of summed weight magnitudes (the ranking within a layer is
  the same). The bias compensation is removed: in `gnt.py` the mean activation is cleared before the
  compensation reads it, so the release adds nothing.

The 100-unit runs (`pmnist-lop-a`) are left to finish as a small-network data point; the release has a
100-unit configuration for backpropagation (`cfg/bp/small_net.json`). A three-task probe at the aligned
size is on an A100 (`pmnist-al-probe`) to measure the time per task before the 800-task runs are
submitted. Experiment: https://www.oddish.app/experiments/82e88266

### 2026-12-03 (09:38 UTC: fewer runs)

Runs are limited to two per task from here on, at the user's request: the base learner (the no-op baseline) and the continual-backpropagation reference learner (the oracle). The reward is redesigned on those two: `reward = clip((M - M_base) / (M_oracle - M_base), 0, 1)`, 0 at the unchanged base learner and 1 at the reference learner. Here `M` will be the mean online accuracy over the last tasks of the run; the window is set when
the runs are in. The 100-unit runs (`pmnist-lop-a`) were cancelled. The three-task probe at the official
size is still running.

### 2026-12-03 (09:54 UTC: speed at the official size)

`pmnist-al-probe` finished (A100, base and continual backpropagation sharing the GPU, three tasks, seed 0):

| Learner | Online accuracy, tasks 1 / 2 / 3 | Seconds per task |
| --- | --- | --- |
| Base | 0.9420 / 0.9476 / 0.9489 | about 83 |
| Continual backpropagation | 0.9416 / 0.9471 / 0.9490 | about 95 (183 on the first task) |

At 800 tasks that is about 18.5 hours for the base learner and 21 hours for continual backpropagation,
about 21 A100-hours with both on one GPU. The time is per-image overhead (one image per step), not
arithmetic. A verifier that re-runs a submission at this size would also take about 18 hours. The
800-task run has not been submitted; this needs the task owner's decision.

### 2026-12-03 (10:00 UTC: 200 tasks)

The user chose the official network and hyperparameters with fewer tasks. `TASKS` is 200. Submitted
`pmnist-al-200`: base and continual backpropagation, seed 0, sharing one A100, about 5.5 hours
(about 5.5 A100-hours). Whether the base learner degrades enough over 200 tasks to anchor a reward is the
question this run answers. Experiment: https://www.oddish.app/experiments/82e88266


### 2026-12-03 (17:41 UTC: 200-task result)

`pmnist-al-200-69dd5eaa` finished (seed 0; online accuracy per task, mean over the task's examples):

| Learner | Tasks 1-10 | Tasks 96-105 | Tasks 191-200 | All 200 |
| --- | --- | --- | --- | --- |
| Base (backpropagation) | 0.9498 | 0.9472 | 0.9453 | 0.9474 |
| Continual backpropagation | 0.9490 | 0.9519 | 0.9519 | 0.9515 |

The base learner loses 0.0045 over 200 tasks and the gap to continual backpropagation at the end is 0.0066.
That is a real effect of the expected sign, but with one seed and a gap this small it cannot anchor a reward:
seed noise has not been measured and is likely of the same order. A usable task needs either more tasks (the
paper shows the large loss at 800 tasks, about four times this run's 5.5 A100-hours) or a configuration that
degrades faster (larger step size). No verifier is built on these numbers.

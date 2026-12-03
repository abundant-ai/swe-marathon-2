# Online Permuted MNIST: a learner that keeps learning

Author notes. Draft: the protocol and learners exist, the candidate brief, verifier and images do not yet.

After the Online Permuted MNIST experiment of Dohare et al., "Loss of plasticity in deep continual
learning" (Nature 2024). A small feed-forward network learns MNIST under one pixel permutation after
another, one image at a time. Plain backpropagation learns each new permutation a little worse than the
last. The candidate writes the learning algorithm; the network, the data stream and its order are fixed.

| | |
| --- | --- |
| Stream | 400 tasks (draft scale; the paper uses 800); each is MNIST under a new pixel permutation, 60,000 images once each in random order |
| Updates | one image per update; no mini-batches, no second pass |
| Network | 784 -> 100 -> 100 -> 100 -> 10, ReLU, Kaiming-uniform weights (the paper's main network has 2,000 units per layer; 100 is one of its sizes) |
| Deliverable (planned) | `learner.py` with a class `Learner`; `update(x, y)` is called for every image |
| Base learner | SGD, step size 0.003 |
| Reference learner | continual backpropagation (replacement rate 1e-5, maturity 100, decay 0.99), hand-written forward and backward pass |
| Budget | CPU only; one run uses one core, about 43 s per task locally |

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

# Continual ImageNet: a learner that keeps learning

Author notes. Draft: the protocol and learners exist; the data, candidate brief, verifier and images do not.

After the Continual ImageNet experiment of Dohare et al., "Loss of plasticity in deep continual
learning" (Nature 2024). A small convolutional network learns thousands of two-class ImageNet problems
one after another. With plain backpropagation the accuracy on new problems falls over the sequence,
eventually below what a freshly initialised network reaches. The candidate writes the learning
algorithm; the network, data, order and number of updates are fixed.

| | |
| --- | --- |
| Tasks | 2,000 binary tasks; each takes two random classes of ImageNet at 32x32, 600 training and 100 test images per class |
| Training | 250 epochs per task, mini-batches of 100; the two output units are reset at every task |
| Network | conv 5x5 (32), conv 3x3 (64), conv 3x3 (128), each with ReLU and 2x2 max pooling; dense 128, dense 128; 2 outputs |
| Deliverable (planned) | `learner.py` with a class `Learner`; `update(x, y)` is called for every mini-batch |
| Base learner | SGD with momentum 0.9, step size 0.01 |
| Reference learner | continual backpropagation on the five hidden layers (rate 1e-4, maturity 100, decay 0.99) |
| Budget | one GPU; time per task not yet measured on a GPU |

## Blocker: the data

The task needs ImageNet downsampled to 32x32 (about 2 GB for 700 images of each of 1,000 classes).

- **Access.** It is not in this repository and could not be fetched from the development container.
  A probe on Oddish (`cin-data-probe`) checks which sources a task build can reach.
- **Licence.** ImageNet is released for non-commercial research and its terms do not allow
  redistribution. Putting the images into a task image may not be permitted. This needs a decision
  from the task owner before any image with the data is built.

Until then the code has only been run on a stand-in built from CIFAR-100 (100 classes, 500 training
images per class), which checks the mechanics and says nothing about results.

## Planned verification and reward

Not built. Plan: the verifier holds the data and runs the learner in one long-lived unprivileged
process, handing it the arrays of a task only when that task starts, so a learner cannot look ahead or
pretrain on later classes. The network is saved after every task and tested by the verifier on the
task's held-out images. Reward: mean test accuracy over the later tasks, between the base learner (0)
and a measured stronger level (1). To keep pretrained weights out, the learner file would be limited to
a size well below the network's (about 177,000 weights), and grading would use classes that are not in
the candidate's sandbox.

## Task design dimensions

| Dimension | Argument | Evidence so far | Next validation |
| --- | --- | --- | --- |
| Novelty | Maintaining plasticity under continual learning; the submission is an algorithm run by a fixed protocol, not a trained artefact. Sibling tasks in this repository use the same idea on other problems (`../weight-space-class-addition-cifar100`, `../plasticity-ant-locomotion`, `../plasticity-permuted-mnist`, `../plasticity-continual-imagenet`); whether to keep all of them is open. External comparison unverified. | none | compare with public research-benchmark tasks |
| Verifiability | Test accuracy of saved networks is measured by the verifier; anchors are measured runs. | protocol runs locally | build the verifier; measure seed variance |
| Realism | A researcher asked to keep a continually trained network learning would run these experiments. | none | none planned |
| Difficulty | The candidate has to find why plain training degrades over a long run and a remedy that holds, with runs that take hours. | none | solver trials |
| Initial feasibility | The paper reports that continual backpropagation and L2-style regularisation keep performance up. | pending replication | replication on Oddish once the data question is settled |

No task ratings yet: `harbor check` has not been run.

## Development log

| Version | Task Definition | Key Changes | Experiment Link | QA Results |
| --- | --- | --- | --- | --- |
| cin-v0 (draft) | 2,000 binary ImageNet-32 tasks on a small CNN; candidate writes `learner.py`; reward planned from late-task test accuracy between measured anchors | Protocol, base learner, reference learner; data probe | [cin-lop-replication](https://www.oddish.app/experiments/ec6dde81) (data probe only) | none |

### 2026-12-03 (draft)

Wrote `environment/app/protocol.py`, `environment/app/base_learner.py` and `solution/learner.py`. Smoke
test on the CIFAR-100 stand-in, CPU, three tasks: the base learner and the reference learner both
train (reference: 0.715, 0.735, 0.905 test accuracy at 20 epochs). The network layout and the
hyperparameters are written from memory of the paper and need checking against it. Submitted a probe
to Oddish that lists reachable sources of downsampled ImageNet. No replication has been run.

# Continual ImageNet: a learner that keeps learning

**Parked (2026-12-03).** The authors' data archive cannot be fetched from Oddish; the task owner decided to park this task and finish the other three. Nothing here has been run on real data.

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
| Reference learner | continual backpropagation on the five hidden layers (rate 3e-4, maturity 100, decay 0.99) |
| Budget | one GPU; time per task not yet measured on a GPU |

## Blocker: the data

The task needs ImageNet downsampled to 32x32 (about 2 GB for 700 images of each of 1,000 classes).

- **Access.** It is not in this repository and could not be fetched from the development container.
  A probe on Oddish (`cin-data-probe`) found an ungated copy a task build can reach: the Hugging Face
  dataset `benjamin-paine/imagenet-1k-32x32` (parquet, about 600 MB of training images). Nothing was
  downloaded.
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

### 2026-12-03 (checked against the paper's code)

The user pointed to the paper's code release (https://github.com/shibhansh/loss-of-plasticity). Read
from its configuration files and compared with this draft:

- Matches: the network (`lop/nets/conv_net.py`), 2,000 tasks, 250 epochs, mini-batch 100, 600 training
  and 100 test images per class, SGD with momentum 0.9 and step size 0.01 for backpropagation.
- Changed here: continual backpropagation uses replacement rate 3e-4 (was 1e-4); classes now come in
  a random order without reuse until all have been used, as in the release.
- Still different: the release's utility is "adaptable contribution" (contribution divided by the
  summed incoming weight magnitude) with bias correction; the reference learner here uses plain
  contribution. Inputs here are scaled to [-1, 1]; the release's scaling was not checked.
- Data: the release links a Google Drive archive of per-class arrays (700 images per class). That
  answers where the 32x32 data can come from; the licence question above is unchanged.
- The release states one run of 2,000 tasks takes about 12 hours on an A100. The speed of this
  protocol on a GPU has not been measured.

### 2026-12-03 (09:10 UTC: aligned to the paper's code; data probe)

Read `lop/imagenet/single_expr.py`, `lop/algos/convCBP.py`, `lop/algos/convGnT.py`, `lop/nets/conv_net.py`
and the `cfg` files line by line. The protocol already matched (network, 250 epochs, batch 100, 600 and
100 images per class, zeroed output units, a new class permutation on every pass, PyTorch's default
initial weights). The reference learner was rewritten:

- utility is the release's "adaptable contribution": mean |feature - bias-corrected mean feature| times
  mean outgoing magnitude, over mean incoming magnitude, on the pooled features;
- a layer adds rate x (its number of units) per update once any unit is mature;
- fresh weights are uniform within 1 / sqrt(fan-in) and the bias is zero;
- the momentum buffers are not reset.

Not settled: the release feeds the stored arrays to the network as they are. Whether those arrays are
0 to 255 or already scaled cannot be seen without the archive; this protocol scales to [-1, 1]. The
release runs backpropagation for 2,000 tasks and the other methods for 5,000; this draft uses 2,000.

The data probe finished: a build can reach the Hugging Face copy named above. The licence question is
unchanged and nothing will be built with the images until the task owner decides.

### 2026-12-03 (09:38 UTC: official data; fewer runs)

The user decided that the data question follows the official implementation: the task uses the authors'
archive (the Google Drive file named in `lop/imagenet/README.md`, `data/classes/<class>.npy`). A probe on
Oddish (`cin-drive-probe`, https://www.oddish.app/experiments/649584ff) downloads it in the agent phase and reports the file layout, array shape, type
and value range, which also settles the open question about input scaling.

Runs are limited to two per task from here on, at the user's request: the base learner (the no-op baseline) and the continual-backpropagation reference learner (the oracle). The reward is redesigned on those two: `reward = clip((M - M_base) / (M_oracle - M_base), 0, 1)`, 0 at the unchanged base learner and 1 at the reference learner. Here `M` will be the mean test accuracy over the last tasks of the run.

### 2026-12-03 (11:17 UTC: the official archive cannot be fetched from Oddish)

Four probe runs tried to download the authors' Google Drive archive inside an Oddish sandbox with
`drive.google.com`, `drive.usercontent.google.com` and `docs.google.com` allowed: `gdown` was redirected
to a per-file `doc-*-docs.googleusercontent.com` host that the allowlist cannot name in advance; a direct
request to `drive.usercontent.google.com` had its connection closed without a response, with Python and
with curl. The development container's own network policy blocks Google Drive as well. No data was
obtained, so the layout and value range of the official arrays are still unknown. The task stays blocked
until the archive is available from a host a build can reach.

### 2026-12-03 (11:20 UTC: parked)

The user decided to park this task. No further runs or probes; the protocol, base learner and reference
learner stay as drafts aligned to the paper's code. To resume, the authors' archive (or an agreed
substitute) has to be reachable from a task build.


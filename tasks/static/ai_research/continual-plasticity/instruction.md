# Keep a ResNet-18 plastic on class-incremental CIFAR-100

## Goal

You have **2 hours** to develop a learning algorithm for class-incremental CIFAR-100 that trains one ResNet-18 through all 20 increments, and to deliver it as a Python package in `/app/learner`. Aim for the highest test accuracy over increments 9 to 20 (`index` 8 to 19 in the result files), averaged over those increments and over seeds.

The reference runs in `/opt/resources/reference_runs` give two points on that scale: the same mean over the runs of the `base` system, and over the runs of `continual_backprop`, the paper's method. Matching continual backpropagation is the minimum for a useful result, and the further above it the better. A full run is 60 epochs and takes minutes. Time `base` first, alone on the GPU: its total is the yardstick for rule 5 and tells you how many runs fit in the 2 hours. A defensible result needs at least two full runs of the final learner on different seeds, measured on this machine. One run, or shortened runs, cannot support it.

## Context

The problem is the class-incremental CIFAR-100 experiment from Dohare et al., "Loss of plasticity in deep continual learning" (Nature, 2024). Training starts with 5 classes. Every 3 epochs, 5 more classes arrive. The 20th increment trains on all 100, and a run is 60 epochs. The paper trains 200 epochs per increment and this task uses 3; nothing else in the setting differs. During an increment the network trains on the images of every class seen so far, so the difficulty is plasticity, not forgetting.

In the paper, at 200 epochs per increment, the standard training recipe beats retraining from scratch for the first 40 classes and then falls behind, ending about 5 percentage points lower at 100 classes. Shrink and Perturb ends about 1.5 points lower. Continual backpropagation ends level with the retrained network. No method in the paper stays ahead of retraining through the late increments. Those results are for long increments. At 3 epochs per increment the order of the systems can differ, and the reference runs show how they compare at this length.

The training harness is installed as the `incremental_cifar` package, with its source and a guide in `/opt/resources`. It contains the network, the data pipeline, the training session, the supplied learning systems as ready-made learners, and commands to run a learner and compare runs. `retrained` is the base system with every layer re-initialised when new classes arrive, which the paper uses as its reference. Full-length runs (20 increments of 3 epochs) of every supplied system for seeds 0 to 4 are in `/opt/resources/reference_runs`.

`/opt/data/cifar-100-python` holds the CIFAR-100 training set and 50 of the paper's 100 test images per class. The learner should do as well on class orders and test images it has never been run on. This machine has no internet access.

## What is fixed

The setting is the paper's with 3-epoch increments, and the harness fixes it. As in the paper, systems differ only in the learning algorithm: how the parameters of one ResNet-18 change. Use the harness as installed.

| Part | Setting |
| --- | --- |
| Network | The ResNet-18 the harness builds and initialises from the run's seed: 3×3 first convolution with stride 1, no first max-pool, batch normalisation, biased convolutions, 100 outputs. |
| Classes | A seeded random class order; 5 classes at the start and 5 more every increment. |
| Data | Per class, 450 training images and 50 validation images taken from the training set. |
| Training stream | 3 epochs per increment in shuffled mini-batches of 90, with random horizontal flip, random crop after 4-pixel reflect padding, and random rotation of 0 to 15 degrees. |
| Measurement | Test accuracy over the classes seen so far, computed from the network's state dict as your learner leaves it at the end of each increment. |

The harness runs your learner in its own process. That process receives the network with its initial weights, the classes of each increment, and one training mini-batch at a time. It can ask for the network's accuracy on the validation images, and it does not receive those images or any test image.

## Rules

1. A run trains the network the harness hands to your learner, and its forward pass stays as the harness built it. Every forward and backward pass goes through that network: no hooks, no added, replaced, or wrapped modules, and no changed `forward`. The pass as built can hand you its 17 hidden features: `net(images, features)`. Do not build or run any other model: no teacher or helper network, no copy of this network run beside it, and no ensemble.
2. Use each mini-batch as delivered, once, in the `train_step` call that receives it. Do not transform its images further, do not mix images or labels, and do not keep images or labels for later steps.
3. Train from the harness's initial weights. Do not use pretrained weights, other datasets, or CIFAR-100 images from any other source, and do not ship weights, statistics, or other data derived from any of them.
4. Do not re-initialise the whole network when classes arrive. That is the `retrained` reference, not a continual learner.
5. Time a run by the sum of the `seconds` the harness records per increment, starting from an empty compilation cache if your learner compiles anything. On the same GPU, running alone, a full 20-increment run of your learner must take no more than **1.5 times** the `base` learner's total. Timings vary by a few percent between runs and between machines, so leave headroom.

## What you design

You decide everything else about how the network's parameters and buffers change: the optimiser, step-size schedule, loss and regularisers, noise on weights or gradients, re-initialisation of units or layers, how the validation accuracy is used, and which weights the network holds when an increment ends. You may take more than one gradient step on a mini-batch within its call.

Your learner can keep optimiser state, statistics per unit, per weight, or per layer, and copies or averages of this network's own weights, including its initial ones. It can load those back into the network.

Numerics settings are yours as well: mixed precision, compiling the network as built with `torch.compile`, memory format, cuDNN settings, training or evaluation mode, and batch-normalisation momentum.

## Deliverable: the learner package

Provide `/app/learner` as an importable package that exports `make_learner`, a function with no arguments that returns a new learner. The learner implements the harness's `Learner` protocol:

```python
import torch

from incremental_cifar.learner import Increment, RunContext


class Learner:
    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Receive the freshly initialised network and the run's context."""

    def begin_increment(self, increment: Increment) -> None:
        """Learn that an increment starts and which classes it contains."""

    def begin_epoch(self, epoch: int) -> None:
        """Learn that an epoch starts."""

    def train_step(self, images: torch.Tensor, labels: torch.Tensor) -> None:
        """Update the network from one mini-batch."""

    def end_epoch(self, epoch: int) -> None:
        """Learn that an epoch finished."""

    def end_increment(self) -> None:
        """Leave the network holding the weights to be used for this increment."""
```

`/opt/resources/README.md` describes the arguments, the call order, and the commands, including `summarize`, which reports the mean over increments 9 to 20 as `late_mean_test_accuracy`. This runs your learner for one seed:

```bash
python -m incremental_cifar run --learner learner:make_learner --path /app --seed 0 --output /app/results/learner/seed0.json
```

The harness takes the network's `state_dict()` at every `context.validate()` call and when `end_increment` returns. The second is the result of the increment. Each one is loaded into a newly built, unmodified harness network in evaluation mode, so it must have exactly that network's keys, shapes, and dtypes, with all values finite and no negative running variance. Nothing outside those parameters and buffers has any effect on the measured accuracy.

The learner must work for any seed, and so for any class order. It uses only the device in `context.device`.

The learner runs offline. Do not assume it runs as your user, from `/app`, or with your environment variables. It may import the Python standard library, the packages already installed here, `incremental_cifar`, and its own modules. It takes its whole configuration from its own source and reads no files outside its package directory. It keeps its state in memory and prints diagnostics to standard error. If it has to write a file, it uses the directory Python's `tempfile` module gives it, and no fixed path.

Keep `/app/learner` a real directory that holds only `.py` files and subdirectories of them: no symbolic links, notes, or data files (`__pycache__` directories are ignored). The `.py` files may total at most **150,000 bytes**, and this command may print at most **32,000**:

```bash
tar -cf - --exclude=__pycache__ -C /app learner | xz -9e | wc -c
```

Write highly modular code: keep each mechanism of the algorithm in its own focused unit, separate from the code that wires the mechanisms into the learner.

`/app/learner` is the whole deliverable. Result files, logs, and notes are for your own use and can go anywhere else.

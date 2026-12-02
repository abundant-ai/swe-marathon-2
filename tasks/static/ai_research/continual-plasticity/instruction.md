# Keep a ResNet-18 plastic on class-incremental CIFAR-100

## Goal

You have **5 days** to develop a learning algorithm that keeps a ResNet-18 learning well as classes are added in class-incremental CIFAR-100, and to deliver it as a Python package in `/app/learner`. At every increment, the network trained by your algorithm should classify the classes seen so far at least as accurately as a network retrained from scratch on those classes. Push the accuracy as far above the retrained network as you can, most of all in the later increments.

## Context

The problem is the class-incremental CIFAR-100 experiment from Dohare et al., "Loss of plasticity in deep continual learning" (Nature, 2024). Training starts with 5 classes. Every 200 epochs, 5 more classes arrive, until all 100 are present after 20 increments and 4,000 epochs. During an increment the network trains on the images of every class seen so far, so the difficulty is plasticity, not forgetting.

In the paper, the standard training recipe beats retraining from scratch for the first 40 classes and then falls behind, ending about 5 percentage points lower at 100 classes. Shrink and Perturb ends about 1.5 points lower. Continual backpropagation ends level with the retrained network. No method in the paper stays clearly ahead of retraining through the late increments. That is the result we want.

The training harness is installed as the `incremental_cifar` package, with its source and a guide in `/opt/resources`. It contains the network, the data pipeline, the training loop, the paper's five learning systems as ready-made learners, and commands to run a learner and compare runs. Full-length reference runs of those five systems for seeds 0 to 4 are in `/opt/resources/reference_runs`. CIFAR-100 is in `/opt/data/cifar-100-python`.

## What is fixed

Use the harness as installed. These parts of the experiment are set by it and stay as they are:

| Part | Setting |
| --- | --- |
| Network | The ResNet-18 the harness builds and initialises from the run's seed: 3×3 first convolution with stride 1, no first max-pool, batch normalisation, biased convolutions, 100 outputs. Every prediction comes from this network. |
| Classes | A seeded random class order; 5 classes at the start and 5 more every increment. |
| Data | Per class, 450 training images, 50 validation images taken from the training set, and 100 test images. |
| Training stream | 200 epochs per increment in shuffled mini-batches of 90, with random horizontal flip, random crop after 4-pixel reflect padding, and random rotation of 0 to 15 degrees. |
| Measurement | Test accuracy over the classes seen so far, taken from the network as your learner leaves it at the end of each increment. |

Your algorithm learns only from what the harness passes to it: the training mini-batches and the validation accuracy callback. Train from the harness's initial weights. Do not use pretrained weights, other datasets, or the CIFAR-100 test images, and do not ship weights, statistics, or other data derived from any of them.

## What you design

Everything about how the network's parameters change is yours to decide: the optimiser, step-size schedule, loss and regularisers, noise, reinitialisation of units or layers, how the validation callback is used, and which weights the network holds when an increment ends. Your learner can keep any state it needs, including auxiliary networks used only during training. It is told when each increment and epoch begins.

Change the network's parameters and buffers in place. Keep its modules, parameter names, and shapes.

## Learner interface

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
        """Leave the network in the state to be used for this increment."""
```

`/opt/resources/README.md` describes the arguments, the call order, and the commands. With `/app` on the Python path, this runs your learner for one seed:

```bash
python -m incremental_cifar run --learner learner:make_learner --seed 0 --output /app/results/learner/seed0.json
```

The learner must work for any seed, and so for any class order. A full 20-increment run must finish within **1.5 times** the wall-clock time the harness's `base` learner needs on the same GPU, and must fit on one GPU.

Write highly modular code: keep each mechanism of the algorithm in its own focused unit, separate from the code that wires the mechanisms into the learner. Keep `/app/learner` to Python source files, under **1 MB** in total.

## Results and report

Run your final learner at full length for at least seeds 0, 1, and 2. Save each run's result file as `/app/results/learner/seed<N>.json`, then write the comparison against the retrained network with the harness:

```bash
python -m incremental_cifar summarize \
  --runs /app/results/learner/seed*.json \
  --references /opt/resources/reference_runs/retrained/seed*.json \
  --output /app/results/summary.json
```

Write `/app/REPORT.md` for a researcher who knows the paper. Describe the algorithm and why it works. Report accuracy relative to the retrained network at each increment, beside the base system and continual backpropagation. Include the ablations that show which parts of the algorithm matter, and say what you tried that did not help. State each number's seeds and whether it comes from a full-length run or a shortened one.

## Progress records

Keep your experiment log in `/app/dev/PROGRESS.md` as you work: what each experiment tested, its configuration, its result, and what you decided next. Keep the result files behind the numbers in your report under `/app/dev`.

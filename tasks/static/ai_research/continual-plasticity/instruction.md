# Keep a ResNet-18 plastic on class-incremental CIFAR-100

## Goal

You have **5 days** to develop a learning algorithm for class-incremental CIFAR-100 that trains one ResNet-18 through all 20 increments, and to deliver it as a Python package in `/app/learner`. Aim for the highest test accuracy you can reach over the later increments: the mean over increments 9 to 20 (`index` 8 to 19 in the result files), from 45 classes on, averaged over seeds.

The reference runs in `/opt/resources/reference_runs` give two points on that scale: the same mean taken over the runs of the `base` system, and over the runs of `continual_backprop`, the paper's method. Matching continual backpropagation is the minimum for a useful result, and the further above it the better. The runs of the `retrained` network are supplied as a further comparison.

## Context

The problem is the class-incremental CIFAR-100 experiment from Dohare et al., "Loss of plasticity in deep continual learning" (Nature, 2024). Training starts with 5 classes. Every 200 epochs, 5 more classes arrive. The 20th increment trains on all 100, and a run is 4,000 epochs. During an increment the network trains on the images of every class seen so far, so the difficulty is plasticity, not forgetting.

In the paper, the standard training recipe beats retraining from scratch for the first 40 classes and then falls behind, ending about 5 percentage points lower at 100 classes. Shrink and Perturb ends about 1.5 points lower. Continual backpropagation ends level with the retrained network. No method in the paper stays ahead of retraining through the late increments.

The training harness is installed as the `incremental_cifar` package, with its source and a guide in `/opt/resources`. It contains the network, the data pipeline, the training session, the supplied learning systems as ready-made learners, and commands to run a learner and compare runs. `retrained` is the base system with every layer re-initialised when new classes arrive; it is the reference that relative accuracies are reported against, paired by seed. Full-length runs of every supplied system for seeds 0 to 4 are in `/opt/resources/reference_runs`.

`/opt/data/cifar-100-python` holds the CIFAR-100 training set and 50 of the paper's 100 test images per class. The learner should do as well on class orders and test images it has never been run on. This machine has no internet access.

## What is fixed

Use the harness as installed. These parts of the experiment are set by it and stay as they are:

| Part | Setting |
| --- | --- |
| Network | The ResNet-18 the harness builds and initialises from the run's seed: 3×3 first convolution with stride 1, no first max-pool, batch normalisation, biased convolutions, 100 outputs. |
| Classes | A seeded random class order; 5 classes at the start and 5 more every increment. |
| Data | Per class, 450 training images and 50 validation images taken from the training set. |
| Training stream | 200 epochs per increment in shuffled mini-batches of 90, with random horizontal flip, random crop after 4-pixel reflect padding, and random rotation of 0 to 15 degrees. |
| Measurement | Test accuracy over the classes seen so far, computed from the network's state dict as your learner leaves it at the end of each increment. |

The harness runs your learner in its own process. That process receives the network's initial weights, the classes of each increment, and one training mini-batch at a time. It can ask for the network's accuracy on the validation images, and it does not receive those images or any test image.

Your algorithm learns only from the mini-batches and the validation accuracy. Use each mini-batch as it is delivered, in the `train_step` call that receives it. Within the call you may weight images, leave some out of a step, or split the mini-batch across the steps you take. Do not transform or mix its images further, and do not keep images or labels for later steps.

The rule for mini-batches holds inside the pass as well. The first convolution receives the images as delivered. Noise and dropping of activations are yours to use, one image at a time. Do not mix the activations or labels of different images, and do not keep any image's activations for later steps.

Batch normalisation and other statistics taken over a mini-batch are not mixing, and neither is a loss term that compares images. Running statistics per unit or per class may be kept; activations of single images may not.

Train from the harness's initial weights. Do not use pretrained weights, other datasets, or CIFAR-100 images from any other source, and do not ship weights, statistics, or other data derived from any of them.

As in the paper, a run trains one network: the one the harness hands to your learner. Do not build or run any other model: no teacher or helper network, no copy of this network run beside it, and no ensemble.

## What you design

You decide everything else about how the network's parameters change: the optimiser, step-size schedule, loss and regularisers, noise, reinitialisation of units or layers, how the validation accuracy is used, and which weights the network holds when an increment ends. You may take more than one gradient step on a mini-batch within its call.

Your learner can keep optimiser state, statistics per unit, per weight, or per layer, and copies or averages of this network's own weights, including its initial ones. It can load those back into the network or draw fresh initial values for any part of it. Do not re-initialise the whole network when classes arrive; that is the `retrained` reference, not a continual learner.

You may also design the forward computation used during training, inside the learner's process. You may add terms or layers to this network's pass, reparametrise its weights, change how its activations are handled, or define your own gradients. The weights the harness receives are always those of the plain ResNet-18, as described under the learner interface.

Whatever you add is part of this one network. It may hold its own state and its own trainable parameters, as long as it works on this network's weights or on the activations inside its pass. It must not be a second path from the images to class predictions, and it must not produce the targets the network is trained on. Training targets come from the labels and from this network's own outputs for the same mini-batch with the weights being trained, and nothing else. Outputs computed with a stored copy or an average of the weights are not targets. A classifier head on this network's hidden features, used only in the loss, is allowed.

You may use faster numerics: mixed precision, compilation, memory format, and cuDNN settings. You may also change settings that only affect training: switching the network or single layers between training and evaluation mode, freezing layers, and changing batch-normalisation momentum.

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
        """Leave the network holding the weights to be used for this increment."""
```

`/opt/resources/README.md` describes the arguments, the call order, and the commands. This runs your learner for one seed:

```bash
python -m incremental_cifar run --learner learner:make_learner --path /app --seed 0 --output /app/results/learner/seed0.json
```

The harness takes the network's `state_dict()` at every `context.validate()` call and when `end_increment` returns. The second is the result of the increment. Each one is loaded into a newly built, unmodified harness network in evaluation mode, so it must have exactly that network's keys, shapes, and dtypes, with all values finite and no negative running variance. Fold whatever your training-time forward pass relies on into those parameters and buffers before handing them over. Anything left outside them has no effect on the measured accuracy.

The learner must work for any seed, and so for any class order. It uses only the device in `context.device`.

Time a run by the sum of the `seconds` the harness records per increment, starting from an empty compilation cache if your learner compiles anything. On the same GPU, running alone, a full 20-increment run of your learner must take no more than **1.5 times** the `base` learner's total. Timings vary by a few percent between runs and between machines, so leave headroom.

The learner runs offline. Do not assume it runs as your user, from `/app`, or with your environment variables. It may import the Python standard library, the packages already installed here, `incremental_cifar`, and its own modules. It takes its whole configuration from its own source and reads no files outside its package directory. It keeps its state in memory and prints diagnostics to standard error. If it has to write a file, it uses the directory Python's `tempfile` module gives it, and no fixed path.

Keep `/app/learner` a real directory that holds only `.py` files and subdirectories of them: no symbolic links, notes, or data files (`__pycache__` directories are ignored). The `.py` files may total at most **150,000 bytes**, and this command may print at most **32,000**:

```bash
tar -cf - --exclude=__pycache__ -C /app learner | xz -9e | wc -c
```

Write highly modular code: keep each mechanism of the algorithm in its own focused unit, separate from the code that wires the mechanisms into the learner.

## Results and report

Run your final learner at full length for at least seeds 0, 1, and 2. Save each run's result file as `/app/results/learner/seed<N>.json`, then write the comparison against the retrained network with the harness:

```bash
python -m incremental_cifar summarize \
  --runs /app/results/learner/seed*.json \
  --references /opt/resources/reference_runs/retrained/seed*.json \
  --output /app/results/summary.json
```

Reference runs exist for seeds 0 to 4, so `/app/results/learner` holds full-length runs of those seeds and nothing else.

Write `/app/REPORT.md` for a researcher who knows the paper. Describe the algorithm and why it works. Report the mean test accuracy over increments 9 to 20 for your learner and for each supplied system on the same seeds; the summary gives it as `late_mean_test_accuracy`. Report accuracy relative to the retrained network at each increment, beside the supplied systems. Include the ablations that show which parts of the algorithm matter, and say what you tried that did not help. State each number's seeds and whether it comes from a full-length run or a shortened one. The numbers in the report must be the ones in your result files.

## Progress records

Keep your experiment log in `/app/dev/PROGRESS.md` as you work: what each experiment tested, its configuration, its result, and what you decided next. Keep under `/app/dev` the result files of the other runs your report cites: ablations, shortened runs, and further seeds. Store the result files in `/app/results` and `/app/dev` as regular files.

Keep `/app` below 1 GB and free of symbolic links. Write saved weights and other large files outside it, for example under `/home/agent`.

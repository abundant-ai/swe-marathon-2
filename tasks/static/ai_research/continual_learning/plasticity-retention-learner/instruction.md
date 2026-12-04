# Plasticity-retention learner: keep learning new classes and keep the old ones, without keeping examples

## Goal

I need a continual learner in `/app/plasticity_retention_learner` within **12 hours**. You have one A100 GPU for that time. It trains one small neural network on a stream of classification tasks in which new classes keep arriving and old ones stop appearing. At the end of the stream it should still learn the newest classes as fast as a freshly initialised network would, and it should still classify the classes it was taught earlier. It has to do both without keeping any of the examples it was shown. Optimize both as hard as you can. I will run the learner on CIFAR-100 streams with class orders it has not seen and measure it on images I have held back.

## Context

A network trained on one task after another has two known failures. It forgets earlier tasks, and after enough tasks it also stops being able to learn new ones. Published methods usually address one of the two, and the usual remedy for forgetting is to store past examples and replay them. I want one learner that handles both and stores no examples, as it would have to where the data cannot be retained.

The stream is image classification without any pretrained model. Its class schedule follows the class-incremental CIFAR-100 experiment of Dohare et al., "Loss of plasticity in deep continual learning" (Nature, 2024): 100 classes arrive five at a time over 20 tasks. Unlike that experiment, a task here delivers only its own five classes, so earlier classes are never shown again.

- **Data.** CIFAR-100, with the split of that experiment: 450 training and 50 validation images per class. Each task draws about 50,000 examples from 500 of the training images of its five classes, about 100 passes over them, in mini-batches of 32. With this many passes the supplied Adam learner stops learning new classes about halfway through the stream; a network started fresh on the same task learns it without trouble. Task lengths vary by up to 30%, and one batch can hold examples of two tasks.
- **Network.** A small convolutional network with one head of 100 output units, present from the start. Its layer sizes are given. The activation and the normalisation are yours to choose from a short menu.
- **Labels.** The classes of task *k* use output units 5*k* to 5*k*+4. The stream does not say where one task ends and the next begins, and it carries no task identifier.

The network should classify all classes seen so far at once, with the single head and no knowledge of which task an image came from.

The example stream, the training and validation images, and a plain Adam learner are in `/opt/plasticity_retention`. Start with `/opt/plasticity_retention/README.md`. Use them to run experiments end to end. My streams use other class orders, task lengths, and seeds, with the same schedule, network, and allowances. The official CIFAR-100 test images are not supplied; do not obtain them.

## Functional contract

Implement this class in `/app/plasticity_retention_learner/__init__.py` and export it. `StreamSpec` and `build_network` come from the supplied `plasticity_retention_runtime` package; do not change them.

```python
from pathlib import Path

import torch

from plasticity_retention_runtime import StreamSpec, build_network


class Learner:
    network: torch.nn.Module
    # The network returned by build_network. Predictions are read from it.

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network with build_network(spec, ...) and any learner state."""

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Learn from the next mini-batch of the stream."""

    def save(self, path: Path) -> None:
        """Write the network and all learner state to one file."""

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        """Restore a learner that continues where save() left it."""
```

`StreamSpec` gives the input shape, the number of output units, the network family and its layer sizes, the device, `state_limit_bytes`, and `time_limit_seconds`.

**The layers are fixed; the activation and normalisation are yours.** `network` must be the module that `build_network(spec, activation=..., normalization=...)` returns. The layer sizes and the single head come from `spec` and stay the same for the whole stream. You choose the activation (`"relu"`, `"leaky_relu"`, `"elu"`, `"gelu"`, `"silu"`, `"tanh"`, or `"sigmoid"`) and the normalisation placed between each hidden layer and its activation (`"none"`, `"layer"`, or `"batch"`). The defaults are `"relu"` and `"none"`. Make the choice once, in the constructor, and keep it for the whole stream. A prediction is the output of `network(inputs)` in evaluation mode and nothing else. You can set the parameter values in any way: gradient steps, resets, rescaling, or direct assignment. Do not add other parameters, layers, or a second model at prediction time. My analysis code builds its own copy of the network from the choice recorded in the checkpoint and loads the saved values into it, so anything else would be lost.

**Everything the learner knows is in the checkpoint.** `save` writes one file with `torch.save`: a dict whose `"network"` entry is `network.state_dict()` and whose `"network_options"` entry is `{"activation": ..., "normalization": ...}` with the two names you chose (it can be left out when both are the defaults), with any other learner state under other keys. The file must load with `torch.load(path, weights_only=True)`. It must not exceed `spec.state_limit_bytes`. That allowance covers the network and optimizer statistics. Our cluster preempts jobs, so the learner is saved often, at regular intervals, and the stream can be stopped at any save and resumed with `load` in a new process. The resumed learner must continue as an uninterrupted one would, with the same results up to floating-point noise. That includes random-number state: save the generators you draw from. Keep no other state: no files, no global variables, no data gathered outside `observe`. Anything outside the checkpoint does not survive a preemption.

**No examples are kept.** The images of a batch cannot be retained once `observe` returns. Do not keep them, or anything computed from a single example, in the learner or the checkpoint: no raw, downsampled, quantised, compressed or encoded images, no activations, features or gradients of individual examples, no stored labels of individual examples, and not the most recent batch. Statistics accumulated over many examples are fine: counts, means, covariances, running averages, per-unit or per-weight estimates. So are copies of the network's weights.

**Each stream has a time allowance.** The `observe` calls of a whole stream must take no more than `spec.time_limit_seconds` in total on the supplied GPU. `observe` receives inputs as float32 in `[0, 1]` with shape `(batch, C, H, W)` and labels as int64 output-unit indices, both on `spec.device`.

**Nothing known in advance.** The learner can adapt to what it observes in the stream and to the fields of `StreamSpec`. It must not carry knowledge of CIFAR-100 into a stream: no weights, features, statistics, or class information prepared beforehand. Every stream starts from a random initialisation and learns only from its own batches.

Use only the data that arrives through `observe`. Do not use pretrained weights, downloaded data, or the supplied images inside the learner. The learner runs offline, and the comparison with published methods has to start from the same random initialisation.

I work from the saved files only. Each saved network is asked to predict batches that arrive before the next save, which shows how fast it picks up the classes being taught. It is also asked to classify held-out examples of the classes taught in earlier tasks.

## Deliverables

I will take whatever is in `/app/plasticity_retention_learner` at the 12-hour mark and run it on my own streams. Keep a working learner there throughout, and replace it only with a version you have measured to be better.

- `/app/plasticity_retention_learner/`: the learner, written as highly modular code. It gets vendored into our repository, so keep the whole folder under 1 MB: source code and the report, no data or weight files. Keep the update rule, weight operations, accumulated statistics, and checkpointing in separate focused units that can be tested alone. Write plain, readable source, with no generated, encoded or obfuscated code, so that a reader can see what state the learner carries from one batch to the next.
- `/app/plasticity_retention_learner/REPORT.md`: the method, the reason for each component, and the measured effect of removing it. State plainly what did not work.
- `/app/experiments/`: the scripts and result files behind the report, so that each number in it can be regenerated.
- `/app/experiments/PROGRESS.md`: a dated log of the hypotheses you tested and what you concluded from each.

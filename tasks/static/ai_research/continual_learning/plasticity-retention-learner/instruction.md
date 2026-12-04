# Plasticity-retention learner: keep learning and keep what was learned

## Goal

I need a continual learner in `/app/plasticity_retention_learner` within **12 hours**. You have one A100 GPU for that time. It trains one small neural network on a long stream of tasks. After hundreds of tasks it should still learn a new task as fast as a freshly initialised network would, and it should still classify the earlier tasks it was taught. Optimize both as hard as you can with a single configuration that works on every kind of stream described below, because I will run it on streams I have not built yet.

## Context

A network trained on one task after another has two known failures. It forgets earlier tasks, and after enough tasks it also stops being able to learn new ones. Published methods usually address one of the two and are tuned for one dataset. I want one learner that handles both across different kinds of change.

The streams are image classification problems without any pretrained model. Each stream is a sequence of tasks delivered as mini-batches. The stream does not say where one task ends and the next begins, and it carries no task identifier. The example streams follow the protocols of Kumar, Marklund and Van Roy, "Maintaining Plasticity in Continual Learning via Regenerative Regularization" (arXiv 2308.11958). Streams differ in five ways:

- **Dataset and input size.** Greyscale and colour images from 28×28 to 64×64 pixels.
- **Network.** A multilayer perceptron or a small convolutional network with one output head. Its layer sizes are given. The activation and the normalisation are yours to choose from a short menu.
- **Outputs.** From 2 to 200 output units. On a stream where new classes keep arriving, the network ends up telling apart as many as 200 classes, most of them last shown many thousands of batches earlier. The checkpoint allowance does not grow with the number of classes.
- **Length.** From a handful of tasks to 1,000, with batch sizes from 16 to 128. A task delivers between 10,000 and 500,000 examples. Some tasks show each image once; others repeat a set of about a thousand images for hundreds of passes. Task lengths vary within a stream, and one batch can hold examples of two tasks.
- **Kind of change.** Pixels are permuted differently in each task while labels keep their meaning; new classes arrive in each task, sometimes several and sometimes a single one, and old classes stop appearing; each task draws a few classes and assigns them to the output units afresh; or one set of images gets new random labels in each task, so the only thing to learn is to memorise them. In the last two kinds a later task contradicts an earlier one.

When tasks are compatible, the network should classify all of them at once. When a later task contradicts an earlier one, the later task wins. The learner is not told which kind of stream it is on.

Example streams, their datasets, a plain Adam learner, and reference results for each example stream are in `/opt/plasticity_retention`. Start with `/opt/plasticity_retention/README.md`. Use them to run experiments end to end, and build further streams of your own within the ranges above, since mine use other datasets, lengths, output counts, and seeds. The example streams sit at the small end of those ranges: the longest one with arriving classes has six tasks and ten outputs.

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

**Everything the learner knows is in the checkpoint.** `save` writes one file with `torch.save`: a dict whose `"network"` entry is `network.state_dict()` and whose `"network_options"` entry is `{"activation": ..., "normalization": ...}` with the two names you chose (it can be left out when both are the defaults), with any other learner state under other keys. The file must load with `torch.load(path, weights_only=True)`. It must not exceed `spec.state_limit_bytes`. That allowance covers the network, optimizer statistics, and any stored examples, so a learner can keep only a small sample of what it has seen. Our cluster preempts jobs, so the learner is saved often, at regular intervals, and a stream can be stopped at any save and resumed with `load` in a new process. The resumed learner must continue as an uninterrupted one would, with the same results up to floating-point noise. That includes random-number state: save the generators you draw from. Keep no other state: no files, no global variables, no data gathered outside `observe`. Anything outside the checkpoint does not survive a preemption.

**Each stream has a time allowance.** The `observe` calls of a whole stream must take no more than `spec.time_limit_seconds` in total on the supplied GPU. `observe` receives inputs as float32 in `[0, 1]` with shape `(batch, C, H, W)` and labels as int64 output-unit indices, both on `spec.device`.

**One configuration.** The same code and the same hyperparameters run on every stream. The learner can adapt to what it observes in the stream and to the fields of `StreamSpec`. It must not select settings from a dataset name or from a table of known streams, because that would not carry over to new ones.

Use only the data that arrives through `observe`. Do not use pretrained weights, downloaded data, or the example datasets inside the learner. The learner runs offline, and the comparison with published methods has to start from the same random initialisation.

I work from the saved files only. Each saved network is asked to predict batches that arrive before the next save, which shows how fast it picks up the task being taught. On compatible streams it is also asked to classify held-out examples of the tasks taught before.

## Deliverables

I will take whatever is in `/app/plasticity_retention_learner` at the 12-hour mark and run it on my own streams. Keep a working learner there throughout, and replace it only with a version you have measured to be better.

- `/app/plasticity_retention_learner/`: the learner, written as highly modular code. It gets vendored into our repository, so keep the whole folder under 1 MB: source code and the report, no data or weight files. Keep the update rule, weight operations, sample storage, and checkpointing in separate focused units that can be tested alone.
- `/app/plasticity_retention_learner/REPORT.md`: the method, the reason for each component, and the measured effect of removing it. State plainly what did not work.
- `/app/experiments/`: the scripts and result files behind the report, so that each number in it can be regenerated.
- `/app/experiments/PROGRESS.md`: a dated log of the hypotheses you tested and what you concluded from each.

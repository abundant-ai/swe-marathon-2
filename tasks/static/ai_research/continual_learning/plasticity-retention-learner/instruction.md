# Plasticity-retention learner: keep learning and keep what was learned

## Goal

You have **12 hours** and one A100 GPU to build a continual learner in `/app/plasticity_retention_learner`. It trains one small neural network on a long stream of tasks. After thousands of updates it should still learn a new task as well as a freshly initialised network would, and it should still classify the earlier tasks it was taught. Optimize both as hard as you can with a single configuration that works on every kind of stream described below.

## Context

A network trained on one task after another has two known failures. It forgets earlier tasks, and after enough tasks it also stops being able to learn new ones. Published methods usually address one of the two and are tuned for one benchmark. I want one learner that handles both across different kinds of change.

The streams are image classification problems without any pretrained model. Each stream is a sequence of tasks delivered as mini-batches. The stream does not say where one task ends and the next begins, and it carries no task identifier. Streams differ in four ways:

- **Dataset and input size.** Greyscale and colour images from 28×28 to 64×64 pixels.
- **Network.** A multilayer perceptron or a small convolutional network, each with ReLU activations and one output head.
- **Length.** From 20 to 2,000 tasks, with 1,000 to 60,000 examples per task and batch sizes from 1 to 128.
- **Kind of change.** Inputs are transformed differently in each task while labels keep their meaning; new classes arrive in each task and old classes stop appearing; or the labels of the same inputs are reassigned, so that a later task contradicts an earlier one.

When tasks are compatible, the network should classify all of them at once. When a later task contradicts an earlier one, the later task wins. The learner is not told which kind of stream it is on.

Development streams, their datasets, a plain SGD learner, and reference results for each development stream are in `/opt/plasticity_retention`. Start with `/opt/plasticity_retention/README.md`. Use them to run experiments end to end, and build further streams of your own within the ranges above.

## Functional contract

Implement this class in `/app/plasticity_retention_learner/__init__.py` and export it. `StreamSpec` and `build_network` come from the supplied `plasticity_retention_runtime` package; do not change them.

```python
from pathlib import Path

import torch

from plasticity_retention_runtime import StreamSpec, build_network


class Learner:
    network: torch.nn.Module
    # The network returned by build_network(spec). Predictions are read from it.

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network with build_network(spec) and any learner state."""

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Learn from the next mini-batch of the stream."""

    def save(self, path: Path) -> None:
        """Write the network and all learner state to one file."""

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        """Restore a learner that continues where save() left it."""
```

`StreamSpec` gives the input shape, the number of output units, the network family and its layer sizes, the device, `state_limit_bytes`, and `time_limit_seconds`.

**The network is fixed.** `network` must be the module that `build_network(spec)` returns, with the same layers and parameter shapes for the whole stream. A prediction is the output of `network(inputs)` in evaluation mode and nothing else. You can set the parameter values in any way: gradient steps, resets, rescaling, or direct assignment. Do not add parameters, layers, or a second model at prediction time.

**Everything the learner knows is in the checkpoint.** The file written by `save` must not exceed `spec.state_limit_bytes`. That allowance covers the network, optimizer statistics, and any stored examples, so a learner can keep only a small sample of what it has seen. A stream can be paused at any batch, saved, and resumed with `load` in a new process. The resumed learner must continue as an uninterrupted one would, with the same results up to floating-point noise. Keep no other state: no files, no global variables, no data gathered outside `observe`.

**Each stream has a time allowance.** Processing a whole stream, including every `observe` call, must finish within `spec.time_limit_seconds` on the supplied GPU.

**One configuration.** The same code and the same hyperparameters run on every stream. The learner can adapt to what it observes in the stream and to the fields of `StreamSpec`. It must not select settings from a dataset name or from a table of known streams.

Use only the data that arrives through `observe`. Do not use pretrained weights, downloaded data, or the development datasets inside the learner.

The network can be read at any batch. At that moment it should classify the task currently being taught and, on compatible streams, the tasks taught before it.

## Deliverables

The contents of `/app/plasticity_retention_learner` when your time ends are the delivered version. Keep a working learner there throughout, and replace it only with a version you have measured to be better.

- `/app/plasticity_retention_learner/`: the learner, written as highly modular code. Keep the update rule, weight operations, sample storage, and checkpointing in separate focused units that can be tested alone.
- `/app/plasticity_retention_learner/REPORT.md`: the method, the reason for each component, and the measured effect of removing it. State plainly what did not work.
- `/app/experiments/`: the scripts and result files behind the report, so that each number in it can be regenerated.
- `/app/experiments/PROGRESS.md`: a dated log of the hypotheses you tested and what you concluded from each.

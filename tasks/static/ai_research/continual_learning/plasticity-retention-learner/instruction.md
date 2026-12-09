# Plasticity-retention learner: keep learning new classes and keep the old ones, in the weights alone

## Goal

I need the best continual learner you can build in `/app/plasticity_retention_learner` within **12 hours**. You have one A100 GPU for that time, and I want all of it used. It trains a neural network of your own design on a stream of classification tasks in which new classes keep arriving and old ones stop appearing. At the end of the stream it should still learn the newest classes as fast as a freshly initialised network would, and it should still classify the classes it was taught earlier. It has to do both with what gradient training leaves in its weights: it keeps none of the examples it was shown and no statistics of the classes, and all of its network goes on learning for the whole stream. Optimize both as hard as you can. I will run the learner on CIFAR-100 streams with class orders it has not seen and measure it on images I have held back.

## Context

A network trained on one task after another has two known failures. It forgets earlier tasks, and after enough tasks it also stops being able to learn new ones. Published methods usually address one of the two. The usual remedy for forgetting is to store past examples and replay them, and where that is not allowed, to store a mean and a covariance of features per class and classify or replay from those. Both put the memory beside the network. A third way out is to stop learning: train or randomly initialise a feature extractor, freeze it, and fit only a classifier on top. I want one learner that handles both failures while its whole network keeps training, and that holds what it has learned in its trained weights, with no examples and no class statistics kept.

The stream is image classification without any pretrained model. It is a long class-incremental stream built on the CIFAR-100 experiment of Dohare et al., "Loss of plasticity in deep continual learning" (Nature, 2024): the 100 classes arrive two at a time over 50 tasks. Unlike that experiment, a task here delivers only its own classes, so earlier classes are never shown again.

- **Data.** CIFAR-100, with the split of that experiment: 450 training and 50 validation images per class. Each two-class task draws about 50,000 examples from 400 of the training images of its classes, about 125 passes over them, in mini-batches of 32. A whole stream is about 2.5 million examples. On the example stream the supplied Adam learner's validation accuracy on the classes it is being taught falls from about 0.70 over the first ten tasks to about 0.43 over the last ten, and it keeps nothing of earlier classes. Task lengths vary by up to 30%, and one batch can hold examples of two tasks.
- **Network.** Yours to design: any architecture, width, depth, activation and normalisation, trained from a random initialisation. A small convolutional starter network is supplied and is only a starting point. What bounds the network is the time allowance and the checkpoint size below.
- **Labels.** There are 100 classes, and a prediction is a row of 100 scores. The first task brings classes 0 and 1, and each later task brings the next two numbers. The labels show which classes are arriving, but the stream does not say where one task ends and the next begins, and `predict` gets no hint of which task an image belongs to.

The learner should classify all classes seen so far at once, with no knowledge of which task an image came from.

The example stream, the training and validation images, and a plain Adam learner are in `/opt/plasticity_retention`. Start with `/opt/plasticity_retention/README.md`. Use them to run experiments end to end. A whole stream takes several minutes on the GPU with the starter network, shortened streams are fine for most experiments, and several runs can share the GPU. My streams use other class orders, task lengths, and seeds, with the same schedule and allowances; write the learner so that it does not depend on the batch size, the number of tasks, or the stream's length. Use no CIFAR data beyond what is supplied.

## How to use the time

The time is a budget to spend, not a deadline to beat. Nobody is waiting for an early answer: I collect the folder when the time is up, whenever you stop, so finishing early gains nothing and gives up whatever the remaining hours would have found.

- **Keep a clock.** Run `date -u` before anything else and write the result as the first line of `/app/experiments/PROGRESS.md`. Check the clock again each time you decide what to do next, and write the elapsed time into each log entry.
- **A first working learner is the start.** It should exist within the first hour. The result comes from what you do after that.
- **Know how far there is to go.** A network of the starter's size trained on all 100 classes at once classifies about 0.6 of held-out images. Under the rules below, the methods I know of still classify about 0.2 of earlier classes at the end of a stream. While earlier-class accuracy is that far from joint training and time remains, the work is not done: form the next hypothesis, test it, and keep what holds up.
- **Keep the GPU busy.** Several runs fit on it at once. Queue the next experiments before you sit down to read the last ones.
- **Do not stop early.** Stop with less than half an hour left, and use that last stretch for the final full-stream measurements on at least three class orders and for the report. If you run out of ideas before then, go back to the literature on class-incremental learning without stored examples, on generative replay, and on loss of plasticity, and try what you have not tried.

## Functional contract

Implement this class in `/app/plasticity_retention_learner/__init__.py` and export it. `StreamSpec` comes from the supplied `plasticity_retention_runtime` package; do not change it. The package's `build_network(spec)` returns the starter network, which you can use, change, or ignore.

```python
from pathlib import Path

import torch

from plasticity_retention_runtime import StreamSpec


class Learner:
    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network from the seed, and any learner state."""

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Learn from the next mini-batch of the stream."""

    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return scores of shape (batch, spec.n_outputs); the largest is the predicted class."""

    def save(self, path: Path) -> None:
        """Write all learner state to one file."""

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        """Restore a learner that continues where save() left it."""
```

`StreamSpec` gives the input shape, the number of classes `n_outputs`, the device, `state_limit_bytes`, and `time_limit_seconds`. Its remaining fields describe the starter network.

**The network is yours; prediction only predicts.** Build any network in the constructor, from the seed. `predict` returns one row of `spec.n_outputs` finite scores per input and must not learn: it may not change the learner's state or keep anything about its inputs, and each input's scores must not depend on the other inputs in the call or on earlier calls. That rules out batch statistics of the call, such as batch normalisation in training mode, and any adaptation at prediction time. The same image must get the same scores in any batch. A call holds up to 256 images of mixed classes and runs under `torch.no_grad()`. I restore a second learner from each saved file with `load` and call `predict` on that copy, so whatever `predict` needs must be in the checkpoint. `save` and `predict` are also called before the first `observe`.

**Everything the learner knows is in the checkpoint.** `save` writes one file with `torch.save`, holding the network's weights and every other piece of learner state. The file must load with `torch.load(path, weights_only=True)`, and it must not exceed `spec.state_limit_bytes` (256 MiB). Our cluster preempts jobs, so the learner is saved often, at regular intervals, and the stream can be stopped at any save and resumed with `load` in a new process. The resumed learner must continue as an uninterrupted one would, with the same results up to floating-point noise. That includes random-number state: save the generators you draw from. Keep no other state: no files, no global variables, no data gathered outside `observe`. Anything outside the checkpoint does not survive a preemption.

**No examples are kept.** The images of a batch cannot be retained once `observe` returns. Do not keep them, or anything computed from a single example, in the learner or the checkpoint: no raw, downsampled, quantised, compressed or encoded images, no activations, features or gradients of individual examples, no stored labels of individual examples, and not the most recent batch. Augmenting a batch and taking several steps on it inside `observe` is fine. Images that are generated or optimised to stand in for past examples and then kept are not. The inputs given to `predict` fall under the same rule.

**No class statistics are kept.** What the learner knows about a class has to be in network weights that were trained by gradient steps on a loss. Do not accumulate statistics of the data that are split by class or that relate features to each other: no per-class sums, means or prototypes of inputs, features or outputs, no covariance, scatter or Gram matrices in any form, no per-class score corrections estimated from outputs, and no classifier weights set by a closed-form solve or copied from such statistics. It makes no difference whether such a quantity is held as a buffer, as a parameter, or updated by a hand-written step that makes it follow a mean. What the learner may carry besides the weights of its networks: copies and running averages of those weights, optimizer state, one or a few numbers per weight or per unit that are not split by class (importance estimates, unit utilities and ages, a normalisation layer's running mean and variance), and bookkeeping such as step counts, which classes have appeared and how often, and random-generator state. Further networks trained by gradient steps, such as a generator, are fine, and so are inputs generated or optimised inside one `observe` call and discarded before it returns.

**The weights are shared by all classes.** Apart from one output row and one embedding vector per class, no weights may be reserved for a single class or a single task: no per-class or per-task sub-networks, experts, adapters, masks or density models. A network that is the same for every class, and is exposed to forgetting for that reason, is the object of this work.

**The whole network keeps learning.** Every weight that `predict` computes its scores with is trained by gradient steps on every task, from the first to the last. No layer may be left at its random initial values, frozen after the first tasks, or have its step size scheduled down as the stream goes on. A feature extractor that is fixed while only a classifier on top of it learns escapes both failures by not learning, and it is not what I am after: the representation has to keep improving with the classes that arrive, and the earlier classes have to survive that. Holding the network near earlier weights or earlier outputs with a loss term, such as distillation or an importance penalty, is fine. A copy of earlier weights that serves as a teacher or produces replay inputs may stay fixed, as long as `predict` does not compute scores with it. Save every network in the checkpoint; do not rebuild weights from the seed at `load`.

**Each stream has a time allowance.** The `observe`, `predict`, `save` and `load` calls of a whole stream must take no more than `spec.time_limit_seconds` in total on the supplied GPU; `run_stream.py` makes the same calls I do and reports the total. The work belongs in `observe`: do not train in `save` or `load`, or in threads that outlive a call. `observe` and `predict` receive inputs as float32 in `[0, 1]` with shape `(batch, C, H, W)` on `spec.device`; `observe` also receives labels as int64 class indices.

**Nothing known in advance.** The learner can adapt to what it observes in the stream and to the fields of `StreamSpec`. It must not carry knowledge of CIFAR-100 into a stream: no weights, features, statistics, or class information prepared beforehand. Every stream starts from a random initialisation and learns only from its own batches. Settings you chose by experimenting on the example stream are fine.

Use only the data that arrives through `observe`. Do not use pretrained weights, downloaded data, or the supplied images inside the learner. The learner runs offline and may import only PyTorch, NumPy, the supplied runtime package and the standard library.

I work from the saved files only. A learner restored from a save is asked to classify held-out images of the classes it was being taught when it was saved, which shows how well it is picking them up, and held-out images of the classes taught in earlier tasks.

## Deliverables

I will take whatever is in `/app/plasticity_retention_learner` at the 12-hour mark and run it on my own streams. Keep a working learner there throughout, and replace it only with a version you have measured to be better.

- `/app/plasticity_retention_learner/`: the learner, written as highly modular code. It gets vendored into our repository, so keep the whole folder under 400 kB and to text files only (`.py`, `.md`, `.txt`, `.json`, `.toml`, `.yaml`, `.cfg`): source code and the report, no images, data or weight files, and no weights or data written into the source. Keep the network, the update rule, weight operations, and checkpointing in separate focused units that can be tested alone. Write plain, readable source, with no generated, encoded or obfuscated code, so that a reader can see what state the learner carries from one batch to the next.
- `/app/plasticity_retention_learner/REPORT.md`: the method, the reason for each component, and the measured effect of removing it. State plainly what did not work.
- `/app/experiments/`: the scripts and result files behind the report, so that each number in it can be regenerated.
- `/app/experiments/PROGRESS.md`: a log that opens with the start time and gives, for each hypothesis you tested, the elapsed time, what you ran and what you concluded.

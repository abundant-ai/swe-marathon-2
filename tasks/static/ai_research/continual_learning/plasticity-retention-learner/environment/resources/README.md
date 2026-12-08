# Stream resources

Everything here is read-only. Your learner goes in `/app/plasticity_retention_learner`
and your experiments in `/app/experiments`.

| Path | Contents |
| --- | --- |
| `plasticity_retention_runtime` (installed package) | `StreamSpec`, the starter network `build_network`, stream construction, and `run_stream`. |
| `adam_learner.py` | A plain Adam learner that follows the contract. It forgets earlier tasks and, on the example stream, stops learning new ones. |
| `streams.json` | Definition of the example stream, described below. |
| `datasets/` | `cifar100.npz`: `train_x`, `train_y` (450 images per class) and `test_x`, `test_y` (the 50 validation images per class), images as uint8 `(N, C, H, W)`. |
| `run_stream.py` | Runs a learner on a named stream and prints the measurements. |

## The example stream

`cifar100-incremental` is a class-incremental stream on CIFAR-100, built on
the experiment of Dohare et al., "Loss of plasticity in deep continual
learning" (Nature, 2024): two new classes per task for 50 tasks. A task
delivers only its own classes. The classes are taken in an order drawn from
the stream's seed; the first task brings classes 0 and 1 and each later task
the next two numbers.

Each task is about 1,560 batches of 32, drawn from 400 of the 900
training images of its classes, so every image is seen about 125 times. Task lengths
vary by up to 30%. The whole stream is about 78,000 batches. On it the
supplied Adam learner's validation accuracy on the classes it is being taught
is about 0.70 over the first ten tasks and about 0.43 over the
last ten, and its accuracy on earlier tasks is 0.00 at every read. That learner uses the starter
network, which has two 5×5 convolutions with 16 channels, each followed by 2×2 max pooling, then
two layers of 100 units and 100 outputs. `build_network` takes the activation
and normalisation as arguments; the defaults are ReLU without normalisation.
A learner may use any network of its own instead.

## Run a stream

```bash
python /opt/plasticity_retention/run_stream.py cifar100-incremental --learner adam_learner --tasks 5
python /opt/plasticity_retention/run_stream.py cifar100-incremental
python /opt/plasticity_retention/run_stream.py cifar100-incremental --reload-every-saves 5
```

The first command runs the supplied Adam learner on the first 5 tasks of the
stream; a shortened stream keeps the time allowance of the whole one. The
second runs your
`plasticity_retention_learner` package on the whole stream. The third also
discards the learner after every fifth save and restores it from its file,
which is how a paused stream continues.

The output reports:

- `current_task_accuracy`: for each task, the accuracy on its validation
  images while the task is being taught. The learner is saved at regular
  intervals, many times per task, and a second learner restored from each
  save classifies the validation images of the classes it was being taught,
  mixed with those of a few other tasks. The figure is the mean over the
  saves of the task, so it rewards learning a task quickly as well as
  learning it well;
- `current_counts`: the correct and total predictions behind each of those;
- `earlier_task_accuracy`: at a few points in the stream, the mean validation
  accuracy over tasks that ended earlier;
- `learner_seconds`, the time spent in `observe`, `predict`, `save` and
  `load`, against `time_limit_seconds`. `run_stream.py` switches PyTorch's
  deterministic algorithms on (`torch.use_deterministic_algorithms(True,
  warn_only=True)` and `cudnn.deterministic`), because every run I time has
  them on. They cost time, a fifth or more for a convolutional network, so
  time your learner through this script and not in a loop of your own;
- `largest_checkpoint_bytes` against `state_limit_bytes`.

## What a batch looks like

`observe(inputs, labels)` receives `inputs` as float32 in `[0, 1]` with shape
`(batch, C, H, W)` and `labels` as int64 class indices, both on
`spec.device`. Batches are cut from the whole stream, so one batch can hold
examples of two tasks, and task lengths vary within a stream.

## What a checkpoint looks like

`save(path)` writes one file with `torch.save`: the network's weights and
everything else your learner needs. The file must load with `torch.load(path, weights_only=True)`, so
store tensors, numbers, strings, lists, and dicts only. The learner is saved
often and at regular intervals. A learner restored from its file must continue
as the one that wrote it would, up to floating-point noise, so save the state
of any random-number generator you draw from.

`run_stream` stops with an error if `predict` returns different scores for
the same images in another call.

## Build your own streams

```python
from plasticity_retention_runtime import (
    StreamConfig,
    build_stream,
    load_dataset,
    run_stream,
)

dataset = load_dataset("/opt/plasticity_retention/datasets/cifar100.npz")
config = StreamConfig(
    name="my-stream",
    dataset="cifar100",
    kind="class_incremental",
    n_tasks=50,
    class_pattern=(2,),
    n_outputs=100,
    examples_per_task=49920,
    images_per_task=400,
    batch_size=32,
    family="cnn",
    conv_channels=(16, 16),
    conv_kernel=5,
    hidden_sizes=(100, 100),
    time_limit_seconds=3600,
    seed=1,
)
stream = build_stream(config, dataset)
```

Another `seed` gives another class order and other task lengths.
`class_pattern` gives the number of new classes in successive tasks, in a
cycle; `first_task_classes` gives a larger first task, longer in the
same proportion. `load_dataset` accepts any `.npz` in the layout above, so you can
recombine the supplied dataset, for example to hold out classes.

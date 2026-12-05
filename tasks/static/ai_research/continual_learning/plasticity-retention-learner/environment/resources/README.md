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

`cifar100-incremental` is a class-incremental stream on CIFAR-100. Its class
schedule is that of Dohare et al., "Loss of plasticity in deep continual
learning" (Nature, 2024): five new classes per task for 20 tasks. A task
delivers only its own five classes. The classes are taken in an order drawn
from the stream's seed, and the classes of task *k* are numbered 5*k* to
5*k*+4 of the 100.

Each task is about 1,560 batches of 32, drawn from 500 of the 2,250 training
images of its classes, so every image is seen about 100 times; task lengths
vary by up to 30%. On this stream the supplied Adam learner's accuracy on
incoming examples falls to almost nothing after about ten tasks, with nearly
every unit of its last hidden layer inactive, while a network started fresh
on any single task reaches about 0.8. That learner uses the starter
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

The first command runs the supplied Adam learner (add `/opt/plasticity_retention`
to `PYTHONPATH`) on the first 5 tasks of the stream. The second runs your
`plasticity_retention_learner` package on the whole stream. The third also
discards the learner after every fifth save and restores it from its file,
which is how a paused stream continues.

The output reports:

- `current_task_accuracy`: for each task, the accuracy on its training
  examples as they arrive. The learner is saved about twenty times per task,
  and a second learner restored from each save predicts a sample of the
  batches delivered before the next save;
- `online_counts`: the correct and total predictions behind each of those;
- `earlier_task_accuracy`: at a few points in the stream, the mean held-out
  accuracy over tasks that ended earlier;
- `observe_seconds`, the time spent in `observe` and `predict`, against
  `time_limit_seconds`;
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
exactly as the one that wrote it, so save the state of any random-number
generator you draw from.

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
    n_tasks=20,
    class_pattern=(5,),
    n_outputs=100,
    examples_per_task=49920,
    batch_size=32,
    family="cnn",
    conv_channels=(16, 16),
    conv_kernel=5,
    hidden_sizes=(100, 100),
    seed=1,
)
stream = build_stream(config, dataset)
```

Another `seed` gives another class order and other task lengths.
`class_pattern` gives the number of new classes in successive tasks, in a
cycle. `load_dataset` accepts any `.npz` in the layout above, so you can
recombine the supplied dataset, for example to hold out classes.

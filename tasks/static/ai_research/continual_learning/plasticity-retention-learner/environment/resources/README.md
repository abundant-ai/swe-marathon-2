# Stream resources

Everything here is read-only. Your learner goes in `/app/plasticity_retention_learner`
and your experiments in `/app/experiments`.

| Path | Contents |
| --- | --- |
| `plasticity_retention_runtime` (installed package) | `StreamSpec`, `build_network`, stream construction, and `run_stream`. |
| `adam_learner.py` | A plain Adam learner that follows the contract. It forgets earlier tasks and loses plasticity on long streams. |
| `streams.json` | Definitions of the example streams, listed below. |
| `datasets/` | `mnist.npz` and `cifar10.npz`: `train_x`, `train_y`, `test_x`, `test_y`, images as uint8 `(N, C, H, W)`. |
| `references.json` | For each example stream, what plain Adam reaches and what separately trained networks reach. |
| `run_stream.py` | Runs a learner on a named stream and prints the measurements. |

## Example streams

The recipes are those of Kumar, Marklund and Van Roy (arXiv 2308.11958,
section 4.2), on MNIST and CIFAR-10. The multilayer perceptron has two hidden
layers of 100 units. The convolutional network has two 5×5 convolutions with
16 channels, each followed by 2×2 max pooling, then two layers of 100 units.
`build_network` takes the activation and normalisation as arguments; the
results in `references.json` use the defaults, ReLU without normalisation.

| Stream | Kind | Tasks | Each task |
| --- | --- | --- | --- |
| `mnist-permuted` | `input_permutation` | 500 | 10,000 images seen once, batch 16 |
| `mnist-random-label` | `random_label` | 50 | 1,200 images for 400 passes, batch 16 |
| `cifar10-random-label` | `random_label` | 50 | 1,200 images for 400 passes, batch 16 |
| `cifar10-incremental` | `class_incremental` | 6 | 780 batches of 32, alternating two new classes and one |
| `cifar10-class-pairs` | `label_reassignment` | 500 | two classes, 1,200 images for 10 passes, batch 100 |

Task lengths vary by up to 30% around these values. The random-label streams
are long; `--tasks` shortens any stream for a quick run.

## Run a stream

```bash
python /opt/plasticity_retention/run_stream.py mnist-permuted --learner adam_learner --tasks 20
python /opt/plasticity_retention/run_stream.py mnist-permuted
python /opt/plasticity_retention/run_stream.py mnist-permuted --reload-every-saves 5
```

The first command runs the supplied Adam learner (add `/opt/plasticity_retention`
to `PYTHONPATH`) on the first 20 tasks of a stream. The second runs your
`plasticity_retention_learner` package on the whole stream. The third also
discards the learner after every fifth save and restores it from its file,
which is how a paused stream continues.

The output reports:

- `current_task_accuracy`: for each task, the accuracy on its training
  examples as they arrive. The learner is saved about twenty times per task,
  and each saved network predicts a sample of the batches delivered before
  the next save. A task that brings a single class is left out;
- `online_counts`: the correct and total predictions behind each of those;
- `earlier_task_accuracy`: at a few points in the stream, the mean held-out
  accuracy over tasks that ended earlier (empty when tasks contradict);
- `observe_seconds` against `time_limit_seconds`;
- `largest_checkpoint_bytes` against `state_limit_bytes`.

## What a batch looks like

`observe(inputs, labels)` receives `inputs` as float32 in `[0, 1]` with shape
`(batch, C, H, W)` and `labels` as int64 output-unit indices, both on
`spec.device`. Batches are cut from the whole stream, so one batch can hold
examples of two tasks, and task lengths vary within a stream.

## What a checkpoint looks like

`save(path)` writes one file with `torch.save`. It is a dict whose `"network"`
entry is `network.state_dict()`; put everything else your learner needs under
other keys. The file must load with `torch.load(path, weights_only=True)`, so
store tensors, numbers, strings, lists, and dicts only. The learner is saved
often and at regular intervals. A learner restored from its file must continue
exactly as the one that wrote it, so save the state of any random-number
generator you draw from.

## Reference results

`references.json` gives four numbers per stream, on the same measurements
`run_stream.py` prints:

- `plasticity_floor` and `retention_floor`: plain Adam run over the stream,
  with the better of the step sizes 0.0001 and 0.001;
- `plasticity_ceiling`: the same learner with its network and optimizer
  initialised afresh at the start of every task, which no learner can do
  itself because the stream does not say where tasks start;
- `retention_ceiling`: a network trained jointly on all tasks seen so far.

## Build your own streams

```python
from plasticity_retention_runtime import (
    StreamConfig,
    build_stream,
    load_dataset,
    run_stream,
)

dataset = load_dataset("/opt/plasticity_retention/datasets/cifar10.npz")
config = StreamConfig(
    name="my-stream",
    dataset="cifar10",
    kind="label_reassignment",
    n_tasks=200,
    classes_per_task=2,
    n_outputs=2,
    images_per_task=1200,
    examples_per_task=12000,
    batch_size=100,
    family="cnn",
    conv_channels=(16, 16),
    conv_kernel=5,
    hidden_sizes=(100, 100),
    seed=1,
)
stream = build_stream(config, dataset)
```

`kind` is `"input_permutation"`, `"class_incremental"`, `"label_reassignment"`,
or `"random_label"`. `images_per_task` limits the distinct images a task draws
from, so `examples_per_task` above it means several passes. `class_pattern`
gives the number of new classes in successive class-incremental tasks, in a
cycle.
`load_dataset` accepts any `.npz` in the layout above, so you can resize or
recombine the supplied datasets to cover other input sizes.

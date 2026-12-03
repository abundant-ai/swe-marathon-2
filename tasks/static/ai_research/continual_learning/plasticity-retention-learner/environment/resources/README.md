# Stream resources

Everything here is read-only. Your learner goes in `/app/plasticity_retention_learner`
and your experiments in `/app/experiments`.

| Path | Contents |
| --- | --- |
| `plasticity_retention_runtime` (installed package) | `StreamSpec`, `build_network`, stream construction, and `run_stream`. |
| `sgd_learner.py` | A plain SGD learner that follows the contract. It forgets earlier tasks and loses plasticity on long streams. |
| `streams.json` | Definitions of the example streams. |
| `datasets/` | `mnist.npz` and `cifar10.npz`: `train_x`, `train_y`, `test_x`, `test_y`, images as uint8 `(N, C, H, W)`. |
| `references.json` | For each example stream, what plain SGD reaches and what separately trained networks reach. |
| `run_stream.py` | Runs a learner on a named stream and prints the measurements. |

## Run a stream

```bash
python /opt/plasticity_retention/run_stream.py mnist-permuted-short --learner sgd_learner
python /opt/plasticity_retention/run_stream.py mnist-permuted-short
python /opt/plasticity_retention/run_stream.py mnist-permuted-short --reload-every-saves 5
```

The first command runs the supplied SGD learner (add `/opt/plasticity_retention`
to `PYTHONPATH`). The second runs your `plasticity_retention_learner` package.
The third also discards the learner after every fifth save and restores it
from its file, which is how a paused stream continues.

The output reports:

- `current_task_accuracy`: held-out accuracy on a task, read from the last
  save before that task ended;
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

- `plasticity_floor` and `retention_floor`: plain SGD run over the stream;
- `plasticity_ceiling`: a freshly initialised network trained on one task alone;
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
    examples_per_task=2000,
    batch_size=32,
    family="cnn",
    conv_channels=(32, 64),
    hidden_sizes=(128,),
    seed=1,
)
stream = build_stream(config, dataset)
```

`kind` is `"input_permutation"`, `"class_incremental"`, or `"label_reassignment"`.
`load_dataset` accepts any `.npz` in the layout above, so you can resize or
recombine the supplied datasets to cover other input sizes.

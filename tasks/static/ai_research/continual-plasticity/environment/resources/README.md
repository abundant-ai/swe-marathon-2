# incremental_cifar

A training harness for the class-incremental CIFAR-100 experiment of Dohare et
al., "Loss of plasticity in deep continual learning" (Nature, 2024). The harness
owns the data, the schedule and every accuracy measurement. A learner owns how
the network's parameters change.

## The problem

A run starts with 5 classes and adds 5 more every 3 epochs until all 100 are
present, 60 epochs in all. Each increment trains on the images of every class
seen so far. The paper trains 200 epochs per increment; this harness uses 3
and changes nothing else. The constants live in
`incremental_cifar.spec.TASK_SPEC`, and `PAPER_SPEC` holds the paper's length.

| Quantity | Value |
| --- | --- |
| Increments | 20, of 3 epochs each (200 in the paper) |
| Images per class | 450 training, 50 validation |
| Mini-batch | 90 images, reshuffled every epoch |
| Augmentation | flip (p = 0.5), 32×32 crop after 4-pixel reflect padding, rotation of 0–15° with nearest-pixel sampling |
| Network | `incremental_cifar.resnet.ResNet18(100)` |

A seed fixes the class order, the network's initial weights and the training
stream. Two learners run with the same seed receive identical mini-batches, on
any machine. Trained weights are not bit-for-bit reproducible on a GPU.

## Two processes

`incremental_cifar.session` holds the images and runs the schedule. It starts
the learner in a separate process, `incremental_cifar.worker`, which holds the
network. The learner process receives the initial weights, the classes of each
increment and one augmented mini-batch at a time. At the end of each increment
it hands back the network's state dict, and the session measures accuracy by
loading that state dict into a newly built network in evaluation mode.

Only the state dict leaves the learner process. The newly built network is the
unmodified `ResNet18(100)`, so the state dict must have exactly its keys,
shapes and dtypes, with finite values and non-negative running variances.
Attributes set on the network object do not reach it. A state dict with other
entries fails with "state dict entries do not match the network".

## Writing a learner

A learner implements `incremental_cifar.learner.Learner`. The calls arrive in
this order:

1. `setup(net, context)` once. `net` is the run's network with its initial
   weights. `context` carries the problem constants, a seed for the learner's
   own random draws, the device and `validate()`.
2. `begin_increment(increment)` when classes arrive. `increment.class_ids` lists
   the output index of every class seen so far in arrival order, and
   `increment.new_class_ids` the ones that just arrived.
3. For each epoch: `begin_epoch(epoch)`, one `train_step(images, labels)` per
   mini-batch, then `end_epoch(epoch)`. `epoch` counts from 0 within the
   increment. `images` are augmented and normalised. A label `j` refers to
   output `increment.class_ids[j]`, so the plain pass gives
   `net(images)[:, increment.class_ids]` as the logits for those labels.
4. `end_increment()`. The network's `state_dict()` after this call is the
   result of the increment. It must load into an unmodified `ResNet18(100)`.

`context.validate()` returns the accuracy the network's current state dict gives
on the validation images of the classes seen so far, loaded the same way as an
increment's result. It is available from the first `begin_increment`. Each
call copies the state dict to the session, so it
takes time; the supplied learners call it once per epoch.

The learner process does not have to share the user, the working directory or
the environment variables of the command that started the run:
`incremental_cifar.session.LearnerProcess` lets a caller set all three. A
learner that takes its configuration from its own source and keeps its state in
memory behaves the same everywhere. What the learner prints to standard output
is sent to standard error.

`net(images, features)` with a list appends the 17 hidden features of the pass
to it, so per-unit statistics need no hooks. See
`incremental_cifar.resnet.ResNet18.forward`.

## Supplied learning systems

`incremental_cifar.baselines` has a factory for each system, with the paper's
hyperparameters. They were chosen for 200-epoch increments and are used here
unchanged, so they are not tuned for 3 epochs. A full run here is 15,750
steps. Continual backpropagation protects a unit for its first 1,000 steps,
which is more than the first four increments together (750 steps).

| Factory | System |
| --- | --- |
| `base` | SGD with momentum 0.9, weight decay 5e-4, step size 0.1 cut by 5× at 30%, 60% and 80% of an increment (see below), early stopping on validation accuracy |
| `retrained` | `base`, with every layer reinitialised at every increment |
| `head_resetting` | `base`, with the output layer reinitialised at every increment |
| `shrink_and_perturb` | `base`, plus Gaussian noise of standard deviation 1e-5 on every parameter after each step |
| `continual_backprop` | `base`, plus unit replacement with rate 1e-5 and maturity threshold 1,000 |

The step size is constant within an epoch and restarts at 0.1 with every
increment. A cut at fraction `f` of an increment of `E` epochs takes effect at
the first epoch that starts at or after `f × E`, which is epoch `ceil(f × E)`
counting from 0. A cut that falls at epoch `E` or later is not reached.

| Epochs per increment | Epochs of the cuts | Step size per epoch |
| --- | --- | --- |
| 3 (this task) | 1 and 2; the 80% cut is not reached | 0.1, 0.02, 0.004 |
| 200 (the paper) | 60, 120 and 160 | 0.1, then 0.02, 0.004, 0.0008 |

The code is `incremental_cifar.baselines.sgd.step_size_at`.

## Commands

Run a learner for one seed. `--learner` takes `module:factory`; `--path` adds a
directory to import it from.

```bash
python -m incremental_cifar run --learner incremental_cifar.baselines:base --seed 0 --output base-seed0.json
python -m incremental_cifar run --learner learner:make_learner --path /app --seed 0 --output mine-seed0.json
```

The command prints one line per increment and the total of their `seconds` at
the end. The result file is rewritten after every increment, so an interrupted
run keeps the increments it finished. Runs do not resume. In the result file
`index` counts increments from 0, so the ninth increment, the first with 45
classes, has `index` 8.

| Option | Effect |
| --- | --- |
| `--increments N` | Stop after N increments. |
| `--epochs-per-increment N` | Run another increment length; the default is 3, and 200 is the paper's. The step-size drops of the supplied systems move with it. Numbers from another length are not comparable with full-length runs. |
| `--data DIR` | Read CIFAR-100 from another directory. |
| `--device cuda:1` | Select the GPU for the learner and for measurement. |
| `--no-test` | Leave the test split unread and report validation accuracy only. |
| `--save-weights DIR` | Write each increment's state dict to `DIR/incrementNN.npz`, about 45 MB each. |
| `--time-limit SECONDS` | Stop the run with exit status 1 once this much wall time has passed since the learner process was started. The result file keeps the increments that finished. |

`--time-limit` counts everything from the start of the learner process:
importing the learner, `setup`, moving each increment's images to the device,
and measuring accuracy after each increment. The `seconds` of an increment
count only the time from announcing it to receiving its final state dict, so
their sum is smaller than the wall time the limit sees. To rehearse a time
budget stated as a sum of `seconds`, give the limit some room and read the
total the command prints.

A run's time depends on the GPU and on what else the machine is doing. The
`seconds` in the reference runs are those of the machine that produced them. To
compare your learner's time with `base`, run `base` on this machine, alone on
its GPU.

Compare runs with reference runs of the same seeds:

```bash
python -m incremental_cifar summarize --runs mine/seed*.json --references retrained/seed*.json --output summary.json
```

The summary gives, per increment, test accuracy in percent and test accuracy
minus the reference's in percentage points, for each seed and averaged over
seeds. Runs and references must cover the same increments, and every run needs
a reference of its seed.

| Field | Meaning |
| --- | --- |
| `test_accuracy_by_seed`, `test_accuracy_per_increment` | Test accuracy in percent: per seed and increment, and averaged over seeds. |
| `mean_test_accuracy` | The mean of `test_accuracy_per_increment` over every increment in the files. |
| `late_mean_test_accuracy` | The same mean over the late window only: increments with `index` 8 to 19 in a full-length run, which are increments 9 to 20. `null` when the runs stop before the window. |
| `late_first_index` | The first `index` of the late window. |
| `relative_accuracy_by_seed`, `relative_accuracy_per_increment` | Test accuracy minus the reference's, in percentage points. |
| `mean_relative_accuracy` | The mean of `relative_accuracy_per_increment` over every increment in the files. |

`--late-start INDEX` sets the first increment index of the late window; the
default is 8. To get `late_mean_test_accuracy` for a supplied system, pass its
reference runs as `--runs`.

## Data and reference runs

`/opt/data/cifar-100-python` holds the training set and 50 test images per
class. `reference_runs/<system>/seed<N>.json` holds full-length runs (20 increments of 3 epochs) of the
supplied systems for seeds 0 to 4, in the format `run` writes, measured on
those test images.

## Attribution

The network and continual backpropagation are adapted from the authors' code,
https://github.com/shibhansh/loss-of-plasticity (MIT License, copyright 2024
Shibhansh Dohare).

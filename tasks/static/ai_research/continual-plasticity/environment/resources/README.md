# incremental_cifar

A training harness for the class-incremental CIFAR-100 experiment of Dohare et
al., "Loss of plasticity in deep continual learning" (Nature, 2024). The harness
owns the network, the data and the schedule. A learner owns how the network's
parameters change.

## The problem

A run starts with 5 classes and adds 5 more every 200 epochs until all 100 are
present. Each increment trains on the images of every class seen so far. The
constants live in `incremental_cifar.spec.PAPER_SPEC`.

| Quantity | Value |
| --- | --- |
| Increments | 20, of 200 epochs each |
| Images per class | 450 training, 50 validation, 100 test |
| Mini-batch | 90 images, reshuffled every epoch |
| Augmentation | flip (p = 0.5), 32×32 crop after 4-pixel reflect padding, rotation of 0–15° |
| Network | `incremental_cifar.resnet.build_resnet18(100)` |

A seed fixes the class order, the network's initial weights and the data stream.
The data stream has its own random generator, so two learners run with the same
seed receive identical mini-batches.

## Writing a learner

A learner implements `incremental_cifar.learner.Learner`. The training loop calls:

1. `setup(net, context)` once. `net` is the network used for every prediction.
   `context` carries the problem constants, the seed, the device and
   `validate()`, which returns the network's current accuracy on the validation
   images of the classes seen so far.
2. `begin_increment(increment)` when classes arrive. `increment.class_ids` lists
   the output index of every class seen so far in arrival order, and
   `increment.new_class_ids` the ones that just arrived.
3. For each epoch: `begin_epoch(epoch)`, one `train_step(images, labels)` per
   mini-batch, then `end_epoch(epoch)`. `images` are augmented and normalised.
   A label `j` refers to output `increment.class_ids[j]`, so the logits to train
   on are `net(images)[:, increment.class_ids]`.
4. `end_increment()`. Accuracy for the increment is measured on the network as
   this call leaves it.

`net(images, features)` with a list appends the 17 hidden features of the pass
to it. See `incremental_cifar.resnet.ResNet18.forward`.

## The paper's learning systems

`incremental_cifar.baselines` has a factory for each system in the paper, with
the paper's hyperparameters.

| Factory | System |
| --- | --- |
| `base` | SGD with momentum 0.9, weight decay 5e-4, step size 0.1 cut by 5× at epochs 60, 120 and 160, early stopping on validation accuracy |
| `retrained` | `base`, with the whole network reinitialised at every increment |
| `head_resetting` | `base`, with the output layer reinitialised at every increment |
| `shrink_and_perturb` | `base`, plus Gaussian noise of standard deviation 1e-5 on every parameter after each step |
| `continual_backprop` | `base`, plus unit replacement with rate 1e-5 and maturity threshold 1,000 |

## Commands

Run a learner for one seed. `--learner` takes `module:factory`.

```bash
python -m incremental_cifar run --learner incremental_cifar.baselines:base --seed 0 --output base-seed0.json
```

`--increments N` stops after N increments. `--epochs-per-increment N` runs a
shorter problem for quick experiments; its numbers are not comparable with
full-length runs. `--device cuda:1` selects a GPU.

Compare runs with reference runs of the same seeds:

```bash
python -m incremental_cifar summarize --runs mine/seed*.json --references retrained/seed*.json --output summary.json
```

The summary gives, per increment, test accuracy minus the reference's in
percentage points, for each seed and averaged over seeds.

## Reference runs

`reference_runs/<system>/seed<N>.json` holds full-length runs of the five
systems for seeds 0 to 4, in the format `run` writes.

## Attribution

The network and continual backpropagation are adapted from the authors' code,
https://github.com/shibhansh/loss-of-plasticity (MIT License, copyright 2024
Shibhansh Dohare).

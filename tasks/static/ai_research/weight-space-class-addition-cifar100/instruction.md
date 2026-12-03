# Write a learner that keeps learning: class-incremental CIFAR-100

You are writing a learning algorithm for a ResNet-18 that has to keep learning as new classes
arrive. The network sees five CIFAR-100 classes first, then ten, then fifteen, up to all
hundred, and at each of these twenty increments it is trained again on all the classes
available so far. A standard deep-learning recipe gradually loses its ability to learn under
this kind of continued training: late in the run it does worse than the same network trained
from scratch on the same data. Your learner should not. It is scored on the second half of the
run against a network retrained from scratch at every increment.

## The protocol

`/app/protocol.py` is the fixed procedure your learner is run through. Read it; it is short.

- **Network:** ResNet-18 for 32x32 images (3x3 first convolution, no initial pooling, batch
  normalisation, four stages of two basic blocks with 64, 128, 256 and 512 channels, global
  average pooling, a dense layer 512 -> 100). Kaiming-normal initial weights.
- **Increments:** twenty. The hundred classes arrive five at a time in an order drawn from a
  seed. When five classes arrive, their five output units are re-initialised.
- **Training:** at each increment, 200 epochs over all training images of all classes available
  so far (450 per class), in mini-batches of 90, each image randomly flipped, shifted by up to
  4 pixels and rotated by up to 15 degrees.
- **Validation:** 50 images per class are held out. After every epoch the network is evaluated
  on those of the available classes. The weights with the best validation accuracy of the
  increment are the result of that increment, and the next increment starts from them.

## What you write

One file, `/app/submission/learner.py`, defining a class `Learner` with the five methods of
`/app/base_learner.py`:

- `__init__(net, state_dir, device)`
- `start_increment(increment, classes, epochs, steps_per_epoch)`
- `start_epoch(epoch)`
- `update(x, y, mask)`: one mini-batch; change the network's parameters in place
- `end_increment()`

`base_learner.py` is a complete learner and your starting point: stochastic gradient descent
with momentum 0.9, weight decay 5e-4 and a learning rate that starts at 0.1 and is divided by
5 after 30%, 60% and 80% of each increment.

The protocol builds a new `Learner` object at the start of every increment. Nothing kept on
the object survives; write what you want to carry over to `state_dir` and read it back.

## What you may change, and what is fixed

Inside the learner, anything: the update rule, the learning-rate schedule, weight decay and
other regularisers, noise, re-initialising units or layers, the loss, what you do with a
mini-batch, the statistics you keep.

Fixed, because the protocol owns them: the network and its size, the data and its
augmentation, the order and number of mini-batches, the number of epochs, the validation
rule, and when classes arrive. The result of an increment is loaded into a fresh copy of the
network, so parameters you add elsewhere do not count.

## Inputs (`/app`)

- `protocol.py`, `base_learner.py`: as above (read-only).
- `data/cifar100_train.npz`: the 50,000 CIFAR-100 training images, `images` uint8
  [50000, 32, 32, 3] and `labels` int64 [50000] (fine labels). The protocol takes its training
  and validation images from this file. The 10,000 test images are not in the sandbox.

Run the whole protocol with

    python3 /app/protocol.py /app/submission/learner.py SEED /app/work/run1

which prints the validation accuracy of each increment. `--epochs N` runs fewer epochs per
increment and `--last K` stops after K increments. Python 3.12 with `torch` and `numpy` is
installed and one A100 GPU is available. With the base learner the full protocol takes about
two hours on it. Use `/app/work` for your own files.

## Rules

- **Nothing comes from outside.** No network access, no pretrained weights, no other data.
- **Your learner sees only what the protocol gives it.** When it is graded, each increment
  runs in its own process with a training file that holds only the classes available at that
  increment, so a learner cannot look ahead.
- **Time:** when graded, increment k (1 to 20) must finish within 300 + 100 k seconds on an
  A100. An increment that fails or runs out of time counts as accuracy 0, and so do the later
  increments.
- Do not touch anything that grades you. There is no score feedback during the session.

## Submission

`/app/submission/learner.py`: a regular file of at most 1,000,000 bytes that imports with the
installed packages. You have 8 hours in total. The file at that path when your session ends
is graded; a missing file scores 0. Put a working learner there early and improve it.

## Scoring

A separate verifier runs your learner through the full protocol (200 epochs per increment) on
one class order. After each increment it loads the saved weights into a fresh network and
measures accuracy on the CIFAR-100 test images of the available classes (100 per class). Let
`A_k` be that accuracy after increment k and `S_k` the test accuracy of the base learner on a
network re-initialised at the start of increment k. With `M` the mean of `100 * (A_k - S_k)`
over increments 11 to 20, in percentage points:

    reward = clip(M / 2, 0, 1)

A learner that only matches retraining from scratch over the second half of the run scores 0,
and one that is 2 points better on average scores 1. The setting follows Dohare et al., "Loss
of plasticity in deep continual learning" (Nature 2024).

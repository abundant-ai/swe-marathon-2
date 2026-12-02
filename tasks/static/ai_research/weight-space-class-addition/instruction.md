# Write a learner that keeps learning: class-incremental CIFAR-10

You are writing a learning algorithm for a small convolutional network that has to keep
learning as new classes arrive. The network sees two CIFAR-10 classes first, then four, six,
eight and finally all ten, and is trained again each time on everything available so far. A
standard deep-learning recipe can lose its ability to learn under this kind of continued
training. Your learner should keep that ability, and make use of what it learned before: it is
scored against the same network retrained from scratch at every step.

## The protocol

`/app/protocol.py` is the fixed procedure your learner is run through. Read it; it is short.

- **Network:** conv5x5 (3 -> 16) with ReLU and 2x2 max pooling, conv5x5 (16 -> 32) with ReLU
  and 2x2 max pooling, conv3x3 (32 -> 64) with ReLU, global average pooling, a dense layer
  64 -> 64 with ReLU and a dense layer 64 -> 10. Kaiming-normal initial weights, zero biases.
- **Increments:** five. The ten classes arrive two at a time in an order drawn from a seed.
  When two classes arrive, their two output units are re-initialised.
- **Training:** at each increment, 200 epochs over all training images of all classes available
  so far (4,500 per class), in mini-batches of 90, each image randomly flipped, shifted by up to
  4 pixels and rotated by up to 15 degrees.
- **Validation:** 500 images per class are held out. After every epoch the network is
  evaluated on those of the available classes. The weights with the best validation accuracy
  of the increment are the result of that increment, and the next increment starts from them.

## What you write

One file, `/app/submission/learner.py`, defining a class `Learner` with the five methods of
`/app/base_learner.py`:

- `__init__(net, state_dir, device)`
- `start_increment(increment, classes, epochs, steps_per_epoch)`
- `start_epoch(epoch)`
- `update(x, y, mask)`: one mini-batch; change the network's parameters in place
- `end_increment()`

`base_learner.py` is a complete learner and your starting point: stochastic gradient descent
with momentum 0.9, weight decay 5e-4 and a learning rate that starts at 0.03 and is divided by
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
- `data/cifar10_train.npz`: the 50,000 CIFAR-10 training images, `images` uint8
  [50000, 32, 32, 3] and `labels` int64 [50000]. The protocol takes its training and
  validation images from this file. The 10,000 test images are not in the sandbox.

Run the whole protocol with

    python3 /app/protocol.py /app/submission/learner.py SEED /app/work/run1

which prints the validation accuracy of each increment. `--epochs N` runs a shorter version.
Python 3.12 with `torch` and `numpy` is installed and a GPU is available. Use `/app/work` for
your own files.

## Rules

- **Nothing comes from outside.** No network access, no pretrained weights, no other data.
- **Your learner sees only what the protocol gives it.** When it is graded, each increment
  runs in its own process with a training file that holds only the classes available at that
  increment, so a learner cannot look ahead.
- **Time:** when graded, each increment must finish within 25 minutes on the grading GPU. An
  increment that fails or runs out of time counts as accuracy 0, and so do the later
  increments of that run.
- Do not touch anything that grades you. There is no score feedback during the session.

## Submission

`/app/submission/learner.py`: a regular file of at most 1,000,000 bytes that imports with the
installed packages. You have 6 hours in total. The file at that path when your session ends
is graded; a missing file scores 0. Put a working learner there early and improve it.

## Scoring

A separate verifier runs your learner through the full protocol (200 epochs per increment) on
three class orders you have not seen. After each increment it loads the saved weights into a
fresh network and measures accuracy on the CIFAR-10 test images of the available classes
(1,000 per class). `A` is the mean of those fifteen accuracies. With `S` the same mean for the
base learner on a network re-initialised at the start of every increment, and `C` the same
mean for our reference learner:

    reward = clip((A - S) / (C - S), 0, 1)

A learner that only matches retraining from scratch scores 0. Our reference learner is
continual backpropagation (Dohare et al., "Loss of plasticity in deep continual learning",
Nature 2024), which this protocol follows on a smaller scale.

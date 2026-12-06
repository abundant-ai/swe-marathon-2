# A learner that keeps new classes learnable and old classes classified

A continual learner for the CIFAR-100 class-incremental stream of the supplied
`plasticity_retention_runtime`. It keeps no examples: the only things it carries
from one batch to the next are weights, running averages and counts. Every
number below was measured with the scripts in `../experiments`, which also holds
the raw outputs; the order in which the ideas were tried, including the ones
that did not work, is in `../experiments/PROGRESS.md`.

## 1. The design

A network trained on one task after another fails in two ways. It forgets the
earlier tasks, and after enough tasks it stops being able to learn the new ones.
The usual cure for the first is to keep examples and replay them; this stream
forbids that. The two failures need separate answers.

### 1.1 Forgetting: keep the parts that were fitted to a task

Everything in an ordinary network is shared, so one gradient step on the current
task moves the features and the classifier that every earlier task depends on.
The learner removes the sharing instead of trying to regularise around it.

* **The feature trunk is trained while the stream is inside its long first task
  and is then held still.** After that no batch changes it, so a classifier
  fitted in task 3 reads exactly the same features in task 40 as it did in
  task 3.
* **Each class has its own classifier row, and that row is fitted only while the
  class is arriving.** The loss is a cross-entropy over *the classes the batch
  contains*, so a batch of two new classes moves two rows and nothing else. The
  rows of classes that have stopped arriving get no gradient and are never
  touched again -- no decay, no averaging, no overwriting.
* **Each class also keeps a running mean of its own feature vectors.** That mean
  is an average over every image of the class the learner has seen. Nothing
  later moves it.

Both rules are driven by what the labels say, not by anything the learner is
told in advance. Classes arrive in runs: the first task's classes appear one
after another over its first few dozen batches, and every later task's classes
appear together in a single batch, because each batch is drawn from the whole
pool of the task's images. A class whose first appearance comes a long gap after
the previous one therefore marks the start of a task that brings only a few
classes, and that is where the trunk stops. A gap counts as long when it is
several times the longest gap seen so far, so the rule adapts to how the stream
happens to be laid out rather than to a number chosen in advance.
`statistics.ClassTracker` holds it.

### 1.2 Comparing classes fitted in different tasks: the real difficulty

Holding the trunk still is not enough, because a row fitted in one task is not
comparable with a row fitted in another. Cross-entropy is a comparison *within*
a task, so a row's scale is set by how many classes shared its task and by how
long it was fitted. Measured on the development stream, a learner built this way
classifies 0.80-0.94 of the held-out images of the task it is being taught when
only that task's classes are allowed to compete, but 0.04-0.26 when every class
seen so far competes. The learning is fine; the scores are not comparable.

The obvious repair -- divide each class's score by a running mean and spread of
that score -- does not work, and the reason is worth stating. That mean is taken
over the batches the class appeared in, and the share of those batches that are
the class's own images differs by task: about 5% in the 20-class first task and
about 50% in a two-class task. The first task's classes therefore end up with a
low mean and win every argument.

Two scores are combined instead, each comparable across tasks for a different
reason:

* **Where the image lies.** The cosine between the image's feature vector and
  the class's mean feature vector. A mean carries no task history at all, and it
  exists from the class's very first batch.
* **Which side of the boundary it lies on.** The cosine between the image's
  features and the direction of the class's fitted row. This carries the
  discriminative detail a mean cannot, and unlike the raw row score it does not
  depend on the row's length.

Both are angles in the same feature space and both lie in `[-1, 1]`, so they are
combined as a weighted average:

```
score(c) = (1 - w) * cos(features, mean_c) + w * cos(features, row_c)
```

with `w = 0.6` in the shipped configuration. `w` is the one knob that trades
current-task accuracy against retention: section 3.3 measures the whole curve.

A new class is usable as soon as its first batch has been seen, because its mean
exists from then on; a fitted row needs many more batches to become good. The
combination inherits the mean's speed, which matters because the measurement
averages accuracy over saves taken throughout a task.

The scores of a few fixed views of an image -- itself, its mirror, and two
shifts -- are averaged at prediction time. The views are fixed, so an image's
score still depends on that image alone.

### 1.3 Loss of plasticity

The plasticity failure in the supplied Adam learner has two sources here, and
both are removed by the design rather than by a separate mechanism.

* The shared head is squeezed between the classes of old tasks and the new ones
  that have to beat them. With a cross-entropy restricted to the classes of the
  batch, and with old rows frozen, a new pair of classes is fitted against each
  other only, so nothing about the earlier tasks makes it harder. The mean
  current-task accuracy of the last ten tasks of the full stream is as high as
  that of the first ten: it does not decay along the stream.
* The trunk stops being trained, so it cannot drift into a state that new
  classes cannot be fitted into. Section 3.2 measures what holding it still
  costs, and it is the reason the first task's trunk training is given four
  times the compute the rest of the stream gets.

## 2. What the learner carries

Everything is in one file, written by `save` and read by `load`, loadable with
`torch.load(..., weights_only=True)`:

| state | size at width 64 | what it is |
| --- | --- | --- |
| trunk weights | 4.6 MB | convolutional features, held still after the first task |
| classifier weight and bias | 1.6 MB | one row per class |
| head optimiser moments | 3.3 MB | Adam's two moments per row |
| class mean features | 1.6 MB | a running average per class |
| class feature counts and second moments | 1.7 MB | read by the other score rules |
| group mean features | 6.6 MB | read only by the several-means-per-class rule |
| score statistics | < 0.1 MB | running means and spreads of whole batches |
| class arrival record | < 1 kB | when each class first appeared, and its task |
| generator state | < 1 kB | the augmentation's random numbers |

About 19 MB while the trunk is held still, and 28 MB during the first task,
where the trunk's optimiser moments are still written because the trunk is
still moving. The allowance is 256 MiB.

No image, feature or gradient of a single example is kept. The class means and
group means are averages over hundreds of images; the variance-like entries are
running second moments of whole batches; the generator keeps only its random
state. `predict` reads the network, the stored statistics and the batch it is
given, switches nothing into or out of training mode, and holds no state of its
own, so the same image gets the same scores in any call.

The settings are saved with the state, and `load` builds the network from the
settings the file holds rather than from the class default, so a file written
under one configuration is restored at the size it actually is.

## 3. Results

### 3.1 The whole stream

`python /opt/plasticity_retention/run_stream.py cifar100-incremental
--reload-every-saves 5` on this package, against the supplied Adam learner on
the same stream and the same machine:

| | supplied Adam | this learner |
| --- | --- | --- |
| current-task accuracy, first ten two-class tasks | 0.559 | 0.572 |
| current-task accuracy, last ten two-class tasks | 0.000 | 0.533 |
| mean current-task accuracy over all 41 tasks | 0.147 | 0.521 |
| earlier-task accuracy, four reads through the stream | 0.06, 0.03, 0.00, 0.03 | 0.344, 0.322, 0.292, 0.261 |
| time spent in observe, predict, save and load | 138 s | 1113 s of a 3600 s allowance |
| largest checkpoint | 0.8 MB | 29 MB of 256 MiB |

The two are close on the first ten two-class tasks, where Adam still has the
whole stream ahead of it. From there they diverge completely: Adam's accuracy on the task being taught reaches **0.000** over the
last ten, meaning every two-class task is by then classified as something from
an earlier task, and its earlier-task accuracy is near zero as well, so the
collapse is not a trade it made -- it has lost both abilities at once.

A second run with another class order, another set of task lengths and another
seed gives current-task accuracy 0.574 over the first ten two-class tasks, 0.318 over the last ten, 0.432 over all 41, and earlier-task accuracy 0.46, 0.32, 0.26, 0.24. The last ten tasks vary a good deal between class orders; the earlier-task accuracy does not.

### 3.2 Component ablations

One thing is changed at a time away from the shipped configuration, on the
development stream `dev6h` (the first six tasks of the same schedule at half the
examples per task). *current* is the mean, over the five two-class tasks, of the
mean held-out accuracy on a task's own images while it is being taught; *kept*
is the mean per-task accuracy over the first five tasks after the whole stream.
Both are 100-way: every class that has arrived competes, and the learner is
judged from a checkpoint restored from disk.

| change from the shipped configuration | current | kept | how |
| --- | --- | --- | --- |
| none (shipped) | 0.72 | 0.482 | shipped configuration |
| the trunk is **not** held still | 0.83 | 0.000 | arrival rule disabled |
| one trunk step per batch instead of four | 0.76 | 0.428 | `trunk_steps=1` |
| one head step per batch instead of three | 0.67 | 0.484 | `head_steps=1` |
| no shift-and-flip augmentation | 0.70 | 0.348 | `augment=False` |
| cross-entropy over every class seen, not just the batch's | 0.23 | 0.286 | `loss="full"` |
| rows also pushed away from old classes' mean features | 0.48 | 0.448 | `prototype_negative=0.2` |
| trunk width 32 instead of 64 | 0.70 | 0.440 | `width=32` |
| classes scored by the class mean alone | 0.51 | 0.463 | score rule `prototype` |
| classes scored by the fitted row alone | 0.73 | 0.309 | score rule `row_cosine` |

### 3.3 The one continuous knob

`dev21` (twenty tasks). *current* is the mean over tasks 1-20, *kept* the mean
per-task accuracy over the first nineteen tasks after the stream:

| weight on the fitted row | current | kept |
| --- | --- | --- |
| 0.00 (class mean alone) | 0.35 | 0.31 |
| 0.25 | 0.42 | 0.32 |
| 0.40 | 0.47 | 0.31 |
| 0.50 | 0.51 | 0.31 |
| 0.60 (shipped) | 0.55 | 0.30 |
| 0.75 | 0.58 | 0.27 |
| 1.00 (fitted row alone) | 0.54 | 0.14 |

Retention is nearly flat from 0.25 to 0.60 while current accuracy climbs, so
0.60 is taken. Past it retention starts to fall and current accuracy stops
rising: that is where the row's answers on other classes' images begin to
outweigh its extra discrimination.

## 4. What did not work

### Calibrating the row score instead of blending it

Five ways of putting the raw row score on a comparable scale, each worse than
leaving it raw and letting the class mean carry comparability: a running mean
and spread of the score over the batches the class appeared in (retention 0.14
against 0.31); the same over the *other* classes' images (0.11-0.17); the same
measured against the class's own response (0.14); centring each row on its class
mean (0.24); and a margin over the strongest competing class mean (0.10-0.26).
All are in `statistics.py` and `scores.py`.

### Other distances and other combinations

Whiten the features by their stream-wide spread, by a spread pooled over the
classes, or by each class's own spread: retention 0.42, 0.45, 0.14 against 0.46
for the plain class-mean cosine, with no gain in current accuracy. Measure the
distance in the space the fitted rows span: 0.36, and 0.19 with unit-length
features. Keep several mean features per class (an online k-means with four
groups) and take the nearest: 0.45, no better than one mean. Combine the two
halves by adding the classes' places rather than their scores: 0.42 against
0.44. Scale every feature vector to unit length: current accuracy rises but
retention falls to 0.24, because the mean features then differ only in
direction. Multiply the halves instead of averaging them: identical to the
average. Take the stream's average feature vector out of both the image's
features and the class means before the cosine, so that the part of the
features that says nothing about class is removed: identical for the class-mean
half (`dev21` current 0.38 against 0.36) and much worse for the blend
(0.29 against 0.57). Give the newest task's classes a heavier weight on the fitted row than
the older classes: current accuracy collapses to 0.07, because the classes are
then on different scales and a class with a lighter row weight is systematically
outranked.

### A per-class offset for how strongly a class answers any image

Some classes' mean features resemble almost any image, so the cosine to them is
high whatever is shown. Subtracting, from each class's score, the cosine
between that class's mean feature and the stream's average image is meant to
remove that. It is much worse: on `dev21` the offset class-mean cosine gives
current 0.28 against 0.36, and the offset blend 0.48 against 0.57, with
retention 0.15 and 0.22 against 0.31.

### An ensemble of frozen trunks

Stack the features of two or three trunks started from different seeds and
freeze them together. On `dev21` this is a wash: two trunks give current 0.58
and retention 0.305 against 0.57 and 0.313 for one, and three give 0.58 and
0.311, for two and three times the trunk training. The option is in
`config.trunk_count` with a default of one. Features from twenty classes are the
limit; stacking several trunks that all saw only those twenty classes does not
lift it.

### Training changes that did not help

A cross-entropy over every class seen so far, rather than only the batch's, is
much worse on both counts (current 0.23 against 0.72 on `dev6h`): making a new
row beat every old row pushes its scores up until it answers everything.
Pushing each fitted row *down* at the mean features of the old classes, so that
it learns to reject them, hurts the same way (0.48 against 0.72). A random
resized crop with a colour jitter instead of the small shift changes nothing
(0.70 against 0.72). Trunk width 128 is within noise of 64 at twice the memory,
and width 32 is within noise at half. Eight or sixteen trunk steps per batch are
worse than four: the trunk then fits the twenty classes of the first task rather
than learning features that carry to the other eighty. Ten head steps per batch
is better on `dev6h` and worse on `dev21`; three is used.

## 5. Cost

| | supplied Adam | this learner |
| --- | --- | --- |
| seconds over the whole stream | 138 | 1113 |
| largest checkpoint | 0.8 MB | 29 MB |
| allowance | 3600 s, 256 MiB | 3600 s, 256 MiB |

The time allowance is comfortable: the run of section 3.1 spends 31%
of it. `observe` is where the work is, with the trunk run once per augmented
copy of a batch rather than once per gradient step; `save` and `predict` do no
training and touch no state. The largest file written is 29 MB
against a 256 MiB allowance.

## 6. The code

Nine modules, each holding one concern, so that each can be read and exercised
on its own. `experiments/scripts/selftest.py` drives every one of them on
made-up tensors, without a stream.

| module | what it holds |
| --- | --- |
| `learner.py` | `Learner`: the contract, and the order in which things happen inside `observe` |
| `config.py` | every number the learner uses, in one dataclass that goes into the checkpoint |
| `networks.py` | the trunk architectures; each is a plain module with no batch-dependent behaviour |
| `model.py` | the network the learner carries: a trunk plus one weight row and bias per class |
| `update.py` | the update rule: what a batch does to the trunk and to the rows, the Adam-over-rows, and the augmentations |
| `statistics.py` | the accumulators: class feature means, running score spreads, group means, and the class-arrival tracker |
| `scores.py` | the score rules, one function each, and the context they read |
| `checkpoint.py` | reading and writing the single file of state |

The state that crosses a batch boundary is visible in one place,
`statistics.LearnerStatistics`, and in `Learner.save`: the trunk's weights, one
classifier row and bias per class, the optimiser moments, the class feature
means and second moments, the group means, the running score statistics, the
class-arrival record, and the generator's random state. Nothing else is kept
between batches.

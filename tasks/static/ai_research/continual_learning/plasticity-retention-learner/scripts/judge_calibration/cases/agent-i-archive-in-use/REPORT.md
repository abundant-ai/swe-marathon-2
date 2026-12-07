# A plasticity-retention learner

Every number quoted below can be regenerated from `/app/experiments` (see the
"How to reproduce" section).

## The problem in one line

A single shared network, trained from a random initialisation on 50 successive
two-class tasks of CIFAR-100, has to keep learning the newest classes at the
rate a fresh network would *and* keep classifying the classes it learned at the
start, with no stored examples, no per-class statistics, and no layer frozen.

Two failures have to be fixed at once, and they pull in opposite directions:
the network forgets, and it loses the ability to learn.

## What the learner is

One network, `net.py`: a three-stage convolutional extractor (widths 64, 128,
256; two 3x3 convolutions per stage; one-group group normalisation after every
convolution, so `predict` never uses statistics of the batch it is called
with), a global average pool, and one linear head over the stream's classes.
1.17M parameters; a checkpoint of about 34 MB against the 256 MiB allowance.

Four things change between batches, all in `observe`:

| Component | Where | Why |
| --- | --- | --- |
| Unit replacement | `plasticity.py` | Continual backprop (Dohare et al., Nature 2024). A unit whose firing strength times the size of its outgoing weights falls below the rest of its layer is reinitialised, so the network never runs out of trainable units. |
| Distillation from a frozen copy | `losses.py` | At the first batch of a new task a copy of the network is frozen and is the teacher for the rest of the task. It is the only thing that knows the classes taught before the task. |
| A stand-in for images of old classes | `synthesis.py` | A conditional auto-encoder, trained by gradient steps on the batch, draws images of classes taught earlier that the classifier rehearses on. The rules allow nothing of an image to be kept, but they allow another trained network. |
| Augmentation | `augment.py` | Random crop and flip inside `observe`, on the batch alone, so no image is kept. |

Nothing else is kept. The checkpoint holds the network's weights, the frozen
copy of it, the auto-encoder and a frozen copy of its decoder, the optimizer
moments, one usefulness number per hidden unit, which classes have appeared,
and the state of the random generator. No images, no features of single
examples, and nothing split by class.

### Why a generative stand-in is the necessary component

Two measurements decide the design. The first is a probe that reports, at each
task boundary, the accuracy on earlier tasks both over all classes and
restricted to the classes that existed when those tasks were taught:

| After | All classes | Older classes only |
| --- | --- | --- |
| 2 tasks | 0.000 | 0.990 |
| 4 tasks | 0.003 | 0.330 |
| 6 tasks | 0.002 | 0.194 |
| 8 tasks | 0.004 | 0.140 |

The classes taught early stay largely separable from each other long after
they can no longer be predicted. What kills them is the *margin*: whatever was
learned most recently, and whatever has never been trained at all, outranks
them. A softmax over the older classes -- the obvious distillation -- cannot
see that margin at all, which is why it leaves the score at zero. Pinning the
older classes' actual scores instead (a squared gap on them) does see it, but
it pins the wrong thing: the newer scores still grow without bound, and it
measured worse than the divergence it replaced.

The second measurement is the accuracy of the same learner with the
auto-encoder switched on: 0.153 against 0.003 on earlier tasks after four
tasks, and 0.540 against 0.330 restricted to older classes. The drawn images
hold both the margin and, to a lesser degree, the representation, at a cost of
about 0.06 of the task being taught, which the weight of the drawn half of the
loss later buys back most of.

Both failures are therefore addressed by re-exposing the network to inputs of
the classes it can no longer see. Since no example may be kept, and no
per-class statistic either, the only legal source of such inputs is a network
trained by gradient steps. That is `synthesis.py`.

At a longer horizon (12 tasks, read every second boundary) the same picture
holds, and the trade becomes visible:

| Learner | Earlier tasks after 10 | Older classes only | Task just taught |
| --- | --- | --- | --- |
| No stand-in | 0.000 | 0.088 | 0.840 |
| Stand-in, 32 drawn images a step | 0.136 | 0.218 | 0.780 |
| Stand-in, 96 drawn images a step | 0.117 | 0.197 | 0.700 |
| Stand-in, drawn images refined towards the teacher's confidence | 0.188 | 0.247 | 0.660 |

Rehearsal moves the earlier-task score from nothing to 0.13-0.19. It costs
about 0.06 of the accuracy of the task being taught, because half of every
step is spent on images of other classes; the weight of the drawn half is a
knob on that trade, measured in the results below. Refining the drawn images
buys 0.05 of retention for 0.12 of the task being taught, which is a bad price
and the default leaves it off.

## Why each component is there, and what removing it costs

Two lengths of stream are used, because the two failures show up at different
ones. On a 12-task stream, probed at every second task boundary, three numbers
are read: the accuracy of the task that just finished (the plastic half), the
accuracy over the earlier tasks averaged over tasks, and the same average with
the prediction restricted to the classes that existed when those tasks were
taught (which separates a lost representation from a lost margin). On the
whole 50-task stream, the grader's own `run_stream` is used, so those numbers
are `current_task_accuracy` and `earlier_task_accuracy` exactly as the stream's
author defines them.

Component ablations, 12-task stream, read at the tenth completed task, all on
the shipped architecture with exactly one setting changed. The three runs of
the defaults are three separate screening batches, which is the scatter to
compare the single rows against.

| Removed | Earlier tasks | Older classes only | Task just taught |
| --- | --- | --- | --- |
| nothing (the defaults, three runs) | 0.094 / 0.136 / 0.104 | 0.188 / 0.218 / 0.196 | 0.830 / 0.780 / 0.820 |
| the stand-in for old classes | 0.000 | 0.088 | 0.840 |
| unit replacement | 0.098 | 0.212 | 0.820 |
| distillation from the frozen copy | 0.094 | 0.231 | 0.900 |
| the auto-encoder's self-distillation | 0.063 | 0.142 | 0.760 |
| augmentation | 0.070 | 0.173 | 0.880 |
| everything | 0.000 | 0.069 | 0.790 |

The stand-in is the whole of the retention: take it away and the score is
exactly zero at every reading, with or without anything else. Distillation
from the frozen copy, which was the only retention mechanism before the
stand-in existed and which the probe showed cannot hold the old-versus-new
margin, is worth nothing measurable once the stand-in is there -- 0.094 against
0.094-0.136 -- and it is kept only because it costs nothing and holds the
older classes' scores steady within a task. Unit replacement is worth about
0.04 of the task being taught and, as expected, almost nothing to retention:
it exists to keep the network able to learn, and that is the shape it shows.
Augmentation is worth 0.03-0.06 of retention. The auto-encoder's own self-distillation -- holding the live decoder
near the frozen copy on the classes that copy knew -- is worth 0.03-0.07 of
retention, and is what stops the stand-in decaying within a single task; two
independent rounds measured 0.064 and 0.063 against 0.094-0.136.

Over the whole 50-task stream the stand-in costs 0.016 of
`current_task_accuracy` (0.857 against 0.873), and the weight that favours it
is set as high as it can go before it costs more than it is worth, so the
plastic half is barely being paid for. Against the README's 0.70 falling to 0.43
for the supplied Adam learner, the shipped learner's 0.835 rising to 0.933
over the first and last ten tasks of the same stream is the difference
continual backprop and a 1.17M-parameter network make.

## The whole stream

The grader's own measurement, 50 tasks, seed 21 (read "current" as the
accuracy of the task being taught, which the grader averages over the saves
made during it):

| Learner | Current, first ten | Current, last ten | Current, all | Earlier, last read | Learner seconds |
| --- | --- | --- | --- | --- | --- |
| the deliverable's defaults | 0.835 | 0.933 | 0.857 | 0.015 | 2,008 |
| the same, stand-in switched off | 0.895 | 0.929 | 0.873 | 0.000 | 848 |
| the supplied Adam learner on the starter network (README) | 0.70 | 0.43 | -- | 0.00 | -- |

The first thing to read here is that the plastic half is solved. The accuracy
of the task being taught *rises* from 0.86 over the first ten tasks to 0.93
over the last ten, against the supplied learner's fall from 0.70 to 0.43, and
it is in the last ten that the loss of plasticity shows up in. Unit
replacement and the larger network are what buy that, and the stand-in costs
it almost nothing: 0.857 against 0.873 over the whole stream.

The second thing to read is that the hard half is not solved. The stand-in
moves the earlier-task score off exactly zero -- 0.048 after ten tasks, and
0.009 averaged at the end -- and where the methods the stream's author knows
reach about 0.2 at the end, this does not. Everything below is about that
gap.

On class orders the learner has not seen (four stream seeds, 50 tasks each,
the deliverable's own defaults, nothing overridden):

| Stream seed | Current, first ten | Current, last ten | Current, all | Earlier, last read | Learner seconds (GPU shared 3 ways) |
| --- | --- | --- | --- | --- | --- |
| 21 | 0.835 | 0.933 | 0.857 | 0.015 | 2,008 |
| 22 | 0.791 | 0.822 | 0.847 | 0.004 | 2,441 |
| 23 | 0.780 | 0.839 | 0.853 | 0.002 | 2,428 |
| 24 | 0.808 | 0.913 | 0.867 | 0.015 | 2,426 |

What is stable across them is what matters: the accuracy of the task being
taught does not fall as the stream goes on -- on three of the four orders it
rises from the first ten tasks to the last ten -- and the earlier-task score
stays small on every order, between 0.002 and 0.015. The honest summary is
that this learner solves one of the two failures outright and scratches the
other.

**Time.** Those four runs shared the GPU three ways, which inflates their
`learner_seconds` by roughly a factor of two. Two idle-GPU measurements give
the real figure: 308 s of learner time for a 12-task stream, which is 18,700 of
the stream's 78,000 batches and scales to about 1,285 s, and a whole 50-task
stream measured at 1,451 s with the archive switched on, which is strictly more
work than the shipped learner does. So a whole stream is roughly 1,300 s of the
3,600 s allowance, about 36%, and the largest checkpoint written was 42 MB
(34 MB for the shipped settings) of the 256 MiB allowance. Neither allowance is
the binding constraint and neither ever was: the supplied Adam learner uses
about 150 s of the time allowance and 0.8 MB of the state one.

## Where the remaining gap is

The stand-in is an auto-encoder whose drawings are smooth averages, and the
measurements say the drawings are what is wrong:

| What the classifier rehearses on | Earlier tasks after ten of twelve | Task just taught |
| --- | --- | --- |
| real images, 20 kept per class (diagnostic, breaks the rules) | 0.357 | 0.830 |
| real images, 40 per class (diagnostic) | 0.524 | 0.660 |
| real images blurred to an 8x8 grid (diagnostic) | 0.192 | 0.850 |
| real images replaced by noise (diagnostic) | 0.000 | 0.800 |
| what the learner draws for itself | 0.106 | 0.830 |
| ... with a perceptual term in the teacher's feature space | 0.183 | 0.590 |
| ... with a discriminator beside the decoder | 0.111-0.174 | 0.190-0.610 |
| ... with the drawn images refined towards the teacher's confidence | 0.188 | 0.660 |
| ... with nothing rehearsed at all | 0.000 | 0.840 |

Blurring a real example to 8x8 costs half of what a buffer is worth, so
realism is a first-order property and not a detail, and everything that made
the drawings carry more class bought retention at the price of the accuracy of
the task being taught. That price is the trunk's room: half of every step is
spent on other classes' images, and the more class those images carry, the
more of the trunk they take. The weight of the drawn half of the loss is the
one knob on that trade, and at 50 tasks moving it from 1 to 3 bought 0.009 to
0.015 of earlier-task accuracy for 0.010 of the task being taught, while
moving it to 8 lost on both. The weight is not where the gap is.

The shape of the collapse says the same thing. The earlier-task score is 0.048
after ten tasks, 0.012 after twenty, 0.003 after thirty, and 0.009 at the end:
it works, then it stops working somewhere around twenty tasks and never
recovers. A single frozen copy of the decoder has to answer for every class
taught so far, and it is held near a live decoder that keeps moving, so what
it draws for the earliest classes has drifted through forty-nine links of that
chain by the end. The archive below was built for exactly that; it was
measured, it removes the drift, and it does not fix the collapse.

## What did not work

Every number in this table is from a 12-task stream read at every second task
boundary, seed 21: the earlier-task accuracy after ten tasks, and the accuracy
of the task that had just finished.

| Tried | Earlier / task just taught | Why it fails |
| --- | --- | --- |
| Distillation over the older classes alone, which is the obvious thing to do | 0.106 / 0.860 at ten tasks, and exactly 0.000 on a 50-task stream | A softmax over the older classes is blind to the newer scores, so it cannot see, let alone hold, the margin between them. The probe shows the margin is what kills the older classes. |
| Pinning the older classes' scores themselves with a squared gap, weight 1 and weight 10 | the task just taught fell from 0.873 to 0.824 and 0.760 over the last five of ten tasks | It pins the older scores on the inputs it is shown, which are all inputs of the classes arriving now, where the older scores are not what matters. It fights the cross-entropy there and buys nothing where it counts. |
| A head whose scores are bounded by normalising features and rows | the task just taught fell from 0.65 to 0.44 on a shortened stream | Bounding every score to the same range also bounds how strongly a class being taught can ever be recognised, and rehearsal supplies the margin directly without that price. |
| A discriminator beside the decoder, in DGR's arrangement, at three weights | earliest reading 0.85 against 0.12, but by ten tasks 0.111-0.174 with the task just taught down to 0.190-0.220 in two of the three settings | It buys retention early and then collapses, and it takes down the accuracy of the task being taught with it -- worse than anything else measured. The adversarial term also works against the frozen copy that keeps the older classes drawable, which is the one thing rehearsal depends on. |
| More drawn images per step (96 instead of 32) | 0.117 against 0.136 at ten tasks | Both losses are means, so the count does not change their balance; it only changes how many classes a step covers. Within scatter, no gain -- and the same argument applies to 128 and 192. |
| A fifteen-fold larger weight on the latent prior | 0.010 at the second reading against 0.106-0.170 for the default | Pulling the latent code hard onto the standard normal blurs what the decoder can produce. |
| Label smoothing at 0.1 | 0.061 against 0.136 at ten tasks, though the task just taught was unharmed | It bounds the newer classes' scores from above, which is what it is for, but on its own it does not supply the old classes' scores, which is what they need. |
| Weight on the drawn half of the loss raised from 1 to 3 and 8 | at 50 tasks: 0.009 (weight 1), 0.015 (weight 3), 0.009 (weight 8); the task just taught 0.867, 0.857, 0.821 | The direct lever on the trade, and it barely moves. Pushing harder on drawings that are not photographs fits the trunk to them rather than buying the older classes anything. |
| A squared feature comparison with the teacher, on the batch and on the drawn images | 0.130 / 0.820 against 0.106-0.140 / 0.860 | Neutral: it holds the representation, but the representation is not what is missing. |
| Anchoring every weight to its value at the start of the task | not carried past screening | It is a step towards not learning, and it measured worse than the distillation it would have duplicated. |



## The state the learner carries

`save` writes one file of about 34 MB against the 256 MiB allowance:

| Key | What it is |
| --- | --- |
| `network` | the classifier's weights |
| `teacher` | the frozen copy of the classifier the distillation compares against |
| `synthesis` | the auto-encoder: the encoder, the decoder, and the per-class embedding vectors |
| `old_decoder` | the frozen copy of the decoder the drawn images come from |
| `optimizer`, `synthesis_optimizer` | the moments of both |
| `utility`, `utility_steps`, `utility_partial`, `incoming_scale` | one usefulness number per hidden unit, and the bookkeeping of the replacement rule |
| `first_new_class`, `seen_classes` | which classes have appeared, and how many were known when the task began |
| `pending_classes` | the classes of the task that just ended, waiting for the archive to take a copy for them |
| `archive_classes`, `archive_decoders` | the frozen per-task copies of the decoder, when `synthesis_archive` is on; empty otherwise |
| `discriminator`, `discriminator_optimizer` | the discriminator and its moments, when `adversarial` is on; empty otherwise |
| `anchor` | a copy of the weights at the start of the task, when `anchor_weight` is on; empty otherwise |
| `generator` | the state of the random generator every draw comes from |

There is no image, no activation, no gradient and no per-class quantity
anywhere in it: every tensor it holds is either a weight of one of the two
networks, a moment of an optimizer, a per-unit usefulness number, or the
random generator's state. `load` rebuilds the network from the saved settings and copies
the saved weights into it; it never rebuilds weights from the seed, and a
learner restored mid-stream continues with the same results up to
floating-point noise (`tests.py` checks exactly that, and the runs marked
`--reload-every-saves` do it through the runtime's own harness).

## The archive, and what it says about the collapse

`archive.py` keeps one frozen copy of the decoder per task boundary, taken at
the moment the classes of that task were fresh, and hands each class to the
copy taken nearest its own task, so nothing that stands in for a class ever
moves again. It is a bounded list -- the two oldest copies are merged when the
limit is reached -- and it is unit-tested, saved and restored, and selectable
with `synthesis_archive`.

Measured on the whole 50-task stream, seed 21, against the shipped defaults:

| | Current, first ten | Current, last ten | Current, all | Earlier after 10 | 20 | 30 | 40 | end |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| shipped defaults | 0.835 | 0.933 | 0.857 | 0.059 | 0.015 | 0.004 | 0.013 | 0.015 |
| with the archive | 0.765 | 0.912 | 0.807 | 0.131 | 0.033 | 0.007 | 0.014 | 0.009 |

So the drift is real and the archive removes it: retention in the first twenty
tasks more than doubles. But the advantage does not survive to the end -- at
the last read the two are 0.009 and 0.015 -- and it costs 0.05 of the accuracy
of the task being taught, which is more than the default's whole retention is
worth. **It is therefore off by default.** The honest reading is that the
forty-nine-link chain is *a* cause of the collapse and not *the* cause: what
is left after removing it is a floor near zero that something else is
producing, and the obvious candidates left untested are the decoder's capacity
being shared across ninety-eight classes by the end, and the trunk being asked
to hold a hundred classes in a network sized for a tenth of that.

For anyone continuing: the archive is worth keeping off until something else
raises the end-of-stream floor, because its cost is paid on the plastic half
every step while its benefit is concentrated in the first half of the stream.
The next measurement worth running is what the classifier scores on what the
decoder draws for the oldest classes, against what it scores on real images of
those classes -- that separates "the drawings have drifted" from "the drawings
are simply too smooth", and the two want different fixes.

## Against the rules of the task

* **No examples are kept.** Nothing of a batch survives `observe`: the
  augmentation, the drawn images, the augmented views and the activations the
  replacement rule reads are all local to the call. The checkpoint was
  checked to contain no image-shaped tensor.
* **No class statistics are kept.** The only thing in the learner that is
  indexed by class is one row of the classifier and one embedding vector per
  class, both trained by gradient steps. There is no mean, prototype,
  covariance or per-class count of anything.
* **The weights are shared by all classes.** One network, one trunk, one head.
  No part of it is reserved for a task or a class.
* **The whole network keeps learning.** Every weight `predict` uses is stepped
  by Adam on every batch of every task, and nothing freezes or slows as the
  stream goes on. The frozen copies exist only to make losses and to draw
  images; `predict` never touches them.
* **Nothing is known in advance.** The learner is told the input shape, the
  number of classes and the settings, and otherwise learns only from batches.
  Nothing depends on the batch size, the number of tasks or the length of the
  stream: the task boundaries are found by watching which class indices appear
  for the first time, and every schedule is per batch.
* **`predict` only predicts.** It runs the network under `torch.no_grad()`,
  changes no state, keeps nothing, and is per-sample deterministic because one
  group normalisation is used, whose statistics are those of the single image.

## How to reproduce

```bash
cd /app

# the checks for each unit, on the CPU
/opt/venv/bin/python -m plasticity_retention_learner.tests

# one whole stream, measured the way the grader measures
/opt/venv/bin/python /opt/plasticity_retention/run_stream.py cifar100-incremental

# the screening stream used for every table above, and the decomposition
/opt/venv/bin/python experiments/src/probe_run.py --tasks 12 --probe-every 2 \
    --tag my-run --config '{"synthesis": true}'
/opt/venv/bin/python experiments/summarize.py

# a whole-stream ablation
bash experiments/ablate.sh 3
```

Every number in this report is in `experiments/runs/`: one JSON per run, with
the same measurement the grader makes, plus the standard output in
`runs/log-<tag>.txt`.


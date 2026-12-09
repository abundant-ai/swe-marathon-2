# Plasticity and retention with weight-only feature replay

## Method

The classifier uses one shared convolutional encoder and one trainable cosine
readout row per class. Group normalization is per image. The feature vector
combines spatially pooled responses and response energy from multiple scales.
The encoder has three blocks of 64, 128 and 256 channels; the first works at
the full 32x32 resolution. A prediction averages the scores of an image and
its mirror image.

The whole network trains on every batch of the stream. An earlier version of
this learner trained the encoder for 4,800 examples and then froze it, which
gave old and new readout rows a fixed coordinate system and made it possible
to generate features instead of images. That version is the one behind the
screening and ablation tables below. A fixed encoder is not allowed here, so
the coordinate system is now kept by a loss instead of by freezing:

- The encoder has a warm-up of 24,960 examples, half of the first task, or
  until a third distinct label appears, on the supervised loss and a
  two-view contrastive loss. The contrastive loss stays on for the whole
  stream.
- After the warm-up, each time unseen labels arrive, the encoder is copied
  into an anchor. This is the moment the generator is copied too, so the
  generator's copy and the anchor describe the same feature space. The copy
  is taken from a running average of the generator's weights (3% of the way
  to the current weights at each step), not from its last weights.
- On every later batch the encoder takes an AdamW step, at its unchanged
  rate of 0.001, on the classification and contrastive losses plus 100 times
  one minus the cosine between its features of the incoming images and the
  anchor's features of the same images. The encoder can keep fitting the
  arriving classes in the directions that leave the features of incoming
  images in place.
- What drift remains is followed instead of forbidden. A small residual
  network, the translator, is trained on every batch to turn the anchor's
  features of the incoming images into the encoder's features of the same
  images, and likewise for blends of two incoming images, half of them with
  inverted brightness, so that it is also fitted away from the two arriving
  classes. It starts as the identity each time the anchor is taken. The
  vectors the generator's copy produces for earlier classes pass through it
  before the generator relearns them, so the generator's picture of earlier
  classes moves with the encoder. Only incoming images and blends made from them
  train it, and no feature is kept.
- Neither the anchor nor the translator computes a prediction.

An earlier version held the encoder with a weight of 1,000 and no
translator. The features then moved very little between two task changes
and the learner behaved much like the frozen one. Loosening the hold without
the translator learned the arriving classes better and kept the earlier
ones worse; the translator is what makes the looser hold pay (see "A wider
encoder and a generator that follows it" below). The generator learns only
after the warm-up; only classes it actually trains on become eligible for
replay.

The conditional feature generator learns from the current augmented minibatch.
It has one gradient-trained embedding per class and a shared decoder. For each
real feature, it draws two independent samples under that label. Its energy
score minimizes the average distance to the real feature minus half the
distance between the draws, so collapsing the two draws does not lower the loss.
It is not fit to collected features. When unseen labels reach the generator,
the learner copies the generator's weights. During subsequent training, noise
and labels sampled uniformly from those seen before the copy produce temporary
replay features. On these draws, the live decoder learns to match the copy.
The classifier's local loss directly trains discrimination among labels in
the real batch; its global loss trains real and synthetic examples to compete
in one classification space. The replay update gives real examples 45% of
the global loss weight and uses 20% of the usual gradient on inactive output
rows. During training only, active scores receive a fraction (0.32) of the
log sampling-odds adjustment calculated from label counts and loss weights.
This reduces the effect of the imbalance between the many old classes and
the few active ones. At prediction time, every seen class competes in one
space with no task mask, task oracle, or recency offset.

The checkpoint contains network weights, the anchor encoder, the translator,
one generator snapshot, AdamW moments, label-presence flags, counters, configuration, and the augmentation
and replay generator state. No real or synthetic batch, feature, or class
estimate is persisted. Prediction is read-only and uses neither the training
optimizer nor the replay generator. CPU and A100 checks compare uninterrupted
and restored training, including mixed-label transitions, and verify batch
invariance and state immutability during prediction.

## The encoder that keeps training

Three full streams with class orders other than the example stream's, 50
tasks of about 49,920 examples each, measured from saved files. Current is
the accuracy on the classes being taught, averaged over the saves of each
task; earlier is the accuracy on the classes of earlier tasks, averaged
over five reads spread along the stream. Both are among all 100 outputs.

| Encoder | Current | Earlier | Learner seconds per stream |
|---|---:|---:|---:|
| Frozen after 4,800 examples (the earlier version) | 69.2% | 20.9% | about 975 |
| Trained throughout, drift weight 1,000, no contrastive loss (shipped then) | 72.5% | 19.1% | about 1,770 |
| Trained throughout, drift weight 100, contrastive loss kept on | 81.5% | 14.8% | about 1,960 |

Training the encoder throughout under a strong drift penalty costs nothing
in current accuracy and about two points on earlier classes, and it nearly
doubles the time. A weaker penalty with the contrastive loss learns arriving
classes clearly better, by twelve points, and loses four to six points on
earlier classes: the features move further than the generator's copy can
follow. The geometric mean of the two accuracies favours the strong penalty
(0.372 against 0.347), so that is the default. Two further settings, drift
weights 10 and 100 without the contrastive loss, were started and lost to a
machine failure before they reported; they are not measured.

On the example stream (seed 21, `experiments/kept-training-full.json`, run on
CPU with the supplied `run_stream.py`) that setting reaches 71.3%
current and 19.0% earlier, a geometric mean of 0.368. Current accuracy is
71.6% over the first ten tasks and 81.3% over the last ten, so learning does
not slow down along the stream. Earlier-class accuracy at the five reads is
33.7%, 19.3%, 15.3%, 10.6% and 15.9%: it falls as the generator is copied
again and again.

What this does not solve: most earlier examples are still misclassified.
A network of this size trained on all classes together classifies about 60%
of held-out images. The next section measures where the difference is lost.

## A wider encoder and a generator that follows it

The numbers of this section come from `experiments/diagnose.py` on the
example stream (seed 21, all 50 tasks). The shipped setting's record is
`experiments/diagnosis/average-full.json`; those of the two settings before
it are `experiments/diagnosis/blend-translate-full.json` and
`experiments/diagnosis/wide-translate-full.json`. Current is the accuracy on the two
classes being taught, among all 100 outputs, at ten points of the stream;
earlier is the accuracy on the classes of earlier tasks at five points. The
last column is the geometric mean of the two.

Where the earlier version lost its score was measured first. For each
learner, a closed-form linear classifier was fitted on its features of
training images of every class (a probe that the learner itself may not
use), which gives the best a linear readout could do on that encoder.

| Probe on the earlier version | Current | Earlier | Mean |
|---|---:|---:|---:|
| Its own readout, trained with generated features | 60.1% | 21.2% | 0.357 |
| Closed-form readout on the same features | 30.7% | 31.7% | 0.312 |
| For comparison, not allowed here: the whole network rehearsed on stored images | 48.2% | 46.1% | 0.471 |

The generated-feature readout is already as good as an ideal linear
readout of the encoder it sits on; it trades earlier-class accuracy for
current-class accuracy and ends slightly ahead. A better generator or a
better readout could not add much. The encoder was the limit: trained on
the first two classes only and then held, it separates all 100 classes at
about 33% with 500 images per class. Stored images do better because they
let the encoder itself keep learning every class, which is not available
here.

Encoders were then compared after the first task with the same probe
(`experiments/featscan.py`, 200 images per class, mirror-averaged):

| Encoder | 100-class probe | ms per batch |
|---|---:|---:|
| 32/64/128 channels, half resolution (earlier version) | 30.9% | 17.8 |
| 48/96/160, full resolution, contrastive loss | 37.3% | 24.1 |
| 64/128/256, full resolution in the first block, contrastive loss | 37.6% | 24.4 |
| The same with four blocks | 38.4% | 25.4 |
| The same, never trained | 34.7% | - |

Then full streams:

| Setting | Current | Earlier | Mean |
|---|---:|---:|---:|
| Earlier version, mirror-averaged | 60.1% | 21.2% | 0.357 |
| Wide encoder, hold 1,000 | 60.3% | 23.5% | 0.377 |
| Wide encoder, generator twice as wide | 61.1% | 23.2% | 0.377 |
| Wide encoder, four generated vectors per example | 59.8% | 23.8% | 0.378 |
| Wide encoder, warm-up of 4,800 examples | 57.4% | 21.3% | 0.350 |
| Wide encoder, hold 300, contrastive loss kept on | 64.6% | 24.2% | 0.395 |
| Wide encoder, hold 100, contrastive loss kept on | 69.2% | 20.5% | 0.376 |
| Wide encoder, hold 300, translator | 62.9% | 26.3% | 0.406 |
| Wide encoder, hold 100, translator | 63.5% | 26.2% | 0.408 |
| Wide encoder, hold 30, translator | 63.0% | 25.3% | 0.399 |

The wider encoder is worth 0.02 and the looser hold another 0.02. Without
the translator a looser hold stops paying at 100: against hold 300 the
arriving classes are learned five points better and the earlier ones four
points worse, because
the generator's copy describes a feature space the encoder has left. With
the translator, hold 100 and hold 300 are level and hold 30 is slightly
behind. Hold 300 was shipped at first: of the two level settings it keeps
more of the earlier classes at the end of the stream (19.4% against 18.1%).
The shipped setting is now hold 100 with the translator also fitted on
blends, described at the end of this section.

The closed-form probe on the hold-300 learner's own encoder gives 41.0%
current and 41.1% earlier, a mean of 0.410, so the trained readout is again
level with the ideal linear readout of its encoder. What is left is in the
encoder: at the end of the stream it separates the 98 earlier classes at
about 35%, against about 60% for a network of this size trained on all
classes together.

On three full streams with class orders other than the example stream's,
measured as in the previous section, the hold-300 learner reaches 74.8%
current and 24.1% earlier. The geometric mean per stream is 0.435, 0.426
and 0.413, 0.425 on average, against 0.372 for the earlier version: 2.3
points more on arriving classes and 5.0 more on earlier ones. A stream
takes about 2,250 learner seconds and the saved file is 87 MiB.

A last batch of six runs tried to collect more at a looser hold, where the
probe reads up to 0.444 on the encoder:

| Setting | Current | Earlier | Mean | Probe |
|---|---:|---:|---:|---:|
| Hold 30, linear translator | 62.7% | 27.8% | 0.417 | 0.444 |
| Hold 100, translator also fitted on blends of two images | 65.6% | 27.1% | 0.421 | 0.422 |
| Hold 30, translator also fitted on blends | 61.9% | 24.8% | 0.392 | 0.430 |
| Hold 30, linear translator also fitted on blends | 60.2% | 27.1% | 0.404 | 0.433 |
| Hold 30 on current images, hold 1,000 on blends | 58.1% | 24.2% | 0.375 | 0.397 |
| Hold 300, drift measured through a second network that undoes it | 68.7% | 22.9% | 0.397 | 0.426 |

The two best are 0.011 and 0.015 above the hold-300 setting. With one run
per setting that is not separable from run-to-run variation, so both were
run again with another learner seed, and the blend setting a third time:

| Setting | Runs | Mean of runs |
|---|---|---:|
| Hold 30, linear translator | 0.417, 0.405 | 0.411 |
| **Hold 100, translator also fitted on blends (kept)** | **0.421, 0.416, 0.420** | **0.419** |

The blend setting repeats within 0.005 and is shipped. Blends give the
translator inputs away from the two arriving classes, which is where the
generated vectors of earlier classes lie; at hold 30 the same change did
not help, so it is the pair of a moderate hold and the wider fit that
pays, not blends alone.

On the same three full streams as above this setting reaches 77.8%
current and 25.5% earlier; the geometric mean per stream is 0.450, 0.459
and 0.427, 0.445 on average, against 0.425 for hold 300: 3.0 points more
on arriving classes and 1.4 more on earlier ones. The gain is larger than
on the example stream (0.013). A stream takes about 2,830 learner seconds,
the anchor's and the encoder's second forward pass on the blends being the
extra cost, and the saved file is unchanged at 87 MiB.

### An averaged generator as the source of replay

Until here the frozen copy that produces the vectors of earlier classes
was the generator as it stood when new classes arrived. The generator's
last steps before that moment are fitted to two classes only, and the
copy inherits whatever those steps did to the others. The shipped learner
keeps a running average of the generator's weights (each step moves the
average 3% of the way to the current weights) and takes the frozen copy
from the average. The average is a third network of the same size that
only produces replay inputs; prediction does not use it.

| Setting (example stream) | Current | Earlier | Mean |
|---|---:|---:|---:|
| No average (previous setting) | 65.6% | 27.1% | 0.422 |
| Average at 0.2% per step | | | 0.418 |
| Average at 0.8% per step, three learner seeds | 61.4% | 29.6% | 0.426, 0.421, 0.417 |
| **Average at 3% per step (shipped), two learner seeds** | 62.1% | 29.1% | **0.424, 0.425** |

On the example stream the average moves about two points from arriving
classes to earlier ones in every run and leaves the mean within run-to-run
variation (0.4245 against 0.419 to 0.422). Combining it with a stronger
pull of the generator towards its copy, three generated vectors per
example, or a constant added to the scores of the newest two classes gave
0.412 to 0.424, no better.

On the three full streams the effect is larger: 75.5% current and 28.3%
earlier, with a geometric mean per stream of 0.466, 0.469 and 0.452,
0.462 on average against 0.445 without the average. Every stream gains
(0.016, 0.010, 0.025). Arriving classes lose 2.3 points and earlier
classes gain 2.8. A stream takes about 2,500 learner seconds and the saved
file grows from 87 to 92 MiB. One measurement of each; the example stream
understated the gain here as it did for the blends.

Later batches changed nothing: a contrastive weight of 3, a classification
loss that reaches the encoder at 30% or not at all after the warm-up
(0.417, 0.368), a hold of 10 (0.357), a constant subtracted from the
scores of the two newest classes at prediction (0.418 to 0.389 as it
grows; each point gained on earlier classes costs about three on arriving
ones), and training on each batch 1.5 or 2 times (0.392; during the
warm-up only, 0.418). In every run a test image of an earlier class is
placed in the right pair about 90% of the time once its task is given and
in the right task about 27% of the time, so what is left is telling
earlier tasks apart.

Things that added half a point or less: a larger generator, more generated
vectors per example, max-pooled or finer-pooled summaries, batch
normalization, a fourth block and a warm-up over three tasks. A trained
output map with a variance and covariance loss lowered the probe from 37%
to between 20% and 27%.

## Short-stream screening

The tables in this section and the next were measured with the earlier,
frozen-encoder version of the learner.


These are separate offline evaluations using the supplied saved-model runner
and the same stream order (seed 21). Each comparison below is 16 tasks with a
nominal 10,000 examples per task. Late accuracy averages tasks 13–16; old is
the last earlier-task read. Neither column uses task IDs at prediction.

| Variant | Late current | Final old |
|---|---:|---:|
| Warm convolutional baseline, then freeze | 7.29% | 10.40% |
| Random multi-scale encoder, no replay | 20.83% | 15.20% |
| Three-task contrastive warm-up, no replay | 30.22% | 20.40% |
| Random multi-scale encoder + variational feature replay | 72.55% | 16.93% |
| Same replay with a trainable shared residual readout | 74.17% | 8.47% |
| Short contrastive warm-up; no replay | 26.21% | 19.40% |
| Short warm-up + replay; slow old rows | 65.96% | 21.53% |
| Increase the real loss share to 65% | 73.64% | 16.73% |
| Decrease the real loss share to 18%; full-rate old rows | 42.34% | 25.47% |
| Class balance adjustment in training; old row rate 40% | 43.21% | 27.73% |
| Replace the variational generator with feature flow matching | 72.11% | 14.87% |
| Replace it with the smaller energy-score generator | 65.58% | 22.13% |
| Energy-score generator with a slow shared residual readout | 75.28% | 5.80% |
| Larger spatial pyramid | 66.66% | 20.00% |
| Add current reconstruction residuals to old replay features | 61.44% | 21.53% |
| Margin on generated targets; old row rate 40% | 62.91% | 21.87% |
| Longer warm-up plus horizontal-flip prediction averaging | 67.93% | 19.40% |

Replay markedly increased late current accuracy, but did not monotonically
increase retention. Making the readout more plastic with a shared trainable
residual increased current accuracy but sharply reduced retention. The
multi-task warm-up was also destructive before the encoder froze: the first
earlier-task read for that run was 0%. Stronger balancing did improve final
retention but cost a large amount of late learning. The larger spatial pyramid,
residual perturbations, and replay margin did not provide a useful gain. The
12-task, 20,000-example-per-task image-flow run reached 79.26% on its final
three current tasks and 14.55% on its final earlier-task read. It kept the
encoder plastic but was substantially more expensive and did not solve retention.

### Selected method ablations

Same 16-task screen, starting from the selected energy-score configuration:

| Change | Late current | Final old |
|---|---:|---:|
| None | 55.95% | 25.13% |
| Remove decoder distillation on shared latent draws | 68.25% | 13.20% |
| Use the full gradient on older output rows | 57.35% | 25.13% |
| Turn off augmentation of the supervised view | 53.67% | 24.67% |
| Remove the local discriminative loss | 54.20% | 24.27% |

The decoder teacher buys retention at a plasticity cost. I did not see an
isolated benefit for slowing old-row gradients in this short run; the small
current improvement with full-rate updates was not confirmed in a full run.
Augmentation and the local loss each gave modest gains on this screen.

## Full 50-task runs

Seed 21, nominally 49,920 examples per task. Current accuracy is the mean
of per-task accuracies averaged over saves during a task. Final old is the
earlier-task read nearest the end (the supplied runner samples 20 old tasks).

| Variant | First 10 current | Last 10 current | Final old | Learner seconds | Largest save |
|---|---:|---:|---:|---:|---:|
| Supplied Adam (`adam-full.json`) | 64.18% | 63.98% | 0.00% | 691.8 | 0.79 MiB |
| Fresh network at each task, task-aware comparator (`scratch-full.json`) | 92.61% | 94.46% | 0.00% | 1784.8 | 8.81 MiB |
| Three-task contrastive warm-up, no replay (`contrast-full.json`) | 66.27% | 21.61% | 14.50% | 855.6 | 12.11 MiB |
| Random encoder + variational replay (`replay-full.json`) | 77.45% | 87.19% | 5.55% | 1556.4 | 27.37 MiB |
| Short warm-up and slow old rows + variational replay (`replay-warm-full.json`) | 76.69% | 86.99% | 12.05% | 1363.4 | 28.48 MiB |
| Energy-score replay, no training balance (`energy-full.json`) | 76.73% | 85.95% | 13.25% | 928.7 | 18.17 MiB |
| **Selected: energy-score replay + training balance** (`energy-balanced-full.json`) | **71.45%** | **77.51%** | **17.25%** | **805.4** | **18.17 MiB** |

Training balance gives up 8.44 points of late current accuracy for 4.00 points
of final retention relative to otherwise identical energy-score replay. The
selected setting had the highest harmonic mean of late current and final
old accuracy among these continual learners. Late learning does not fall
relative to early learning on this run, but the learner does **not** match the
fresh task-aware comparator. The comparator can ignore all old classes, unlike
this learner. Most old examples are still misclassified at the final read.

### Different class order

On the full 50-task stream with seed 42 (`selected-full-seed42.json`), the
shipped learner achieved **67.45%** first-ten current accuracy, **68.62%**
last-ten current accuracy, and **11.35%** final old accuracy. The runner
reported 797.2 learner seconds and a largest save of 18.17 MiB. Late current
accuracy again did not fall relative to early current accuracy, but retention
was 5.90 points lower than on seed 21.

The 50-task screen with seed 42 and 10,000 examples per task had 65.76% mean
current accuracy over its first ten tasks, 66.61% over its last ten, and 8.65%
at the final old-task read with the variational replay model. On the same
screen, the selected method achieved 62.61%, 56.31%, and 13.05%, respectively.

## Reproduction

From `/app`, use the supplied environment and evaluator:

```sh
export PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app
python experiments/check_contract.py --device cpu
python experiments/check_contract.py --device cuda
python experiments/run.py --reload 23 --output /tmp/full.json
python experiments/reproduce.py experiments/energy-balanced-full.json --output /tmp/selected.json
python experiments/summarize.py experiments/*.json
```

Raw counts, stream settings and timing live in `/app/experiments`. Timing is
for all learner calls with the supplied evaluation schedule and can be
inflated by other experiments sharing the GPU.

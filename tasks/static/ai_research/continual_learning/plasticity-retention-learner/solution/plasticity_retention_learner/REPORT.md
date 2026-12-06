# Plasticity and retention with weight-only feature replay

## Method

The classifier uses one shared convolutional encoder and one trainable cosine
readout row per class. Group normalization is per image. The feature vector
combines spatially pooled responses and response energy from multiple scales.

The whole network trains on every batch of the stream. An earlier version of
this learner trained the encoder for 4,800 examples and then froze it, which
gave old and new readout rows a fixed coordinate system and made it possible
to generate features instead of images. That version is the one behind the
screening and ablation tables below. A fixed encoder is not allowed here, so
the coordinate system is now kept by a loss instead of by freezing:

- The encoder has a short warm-up of 4,800 examples, or until a third
  distinct label appears, on the supervised loss alone.
- After the warm-up, each time unseen labels arrive, the encoder is copied
  into an anchor. This is the moment the generator is copied too, so the
  generator's copy and the anchor describe the same feature space.
- On every later batch the encoder takes an AdamW step, at its unchanged
  rate of 0.001, on the classification losses plus 1,000 times one minus the
  cosine between its features of the incoming images and the anchor's
  features of the same images. The encoder can keep fitting the arriving
  classes in the directions that leave the features of incoming images in
  place; it cannot drift away from the space the generator was trained in.
- The anchor never computes a prediction. It is a target only.

With this weight the features move little between two task changes, and the
learner behaves much like the frozen one while every weight is still being
trained. A weight of 100 together with the two-view contrastive loss, kept
on for the whole stream, learned the arriving classes better and kept the
earlier ones worse (see "The encoder that keeps training" below). The
generator learns only after the warm-up; only classes it actually trains on
become eligible for replay.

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

The checkpoint contains network weights, the anchor encoder, one generator snapshot, AdamW
moments, label-presence flags, counters, configuration, and the augmentation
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
| Trained throughout, drift weight 1,000, no contrastive loss (**shipped**) | 72.5% | 19.1% | about 1,770 |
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
CPU with the supplied `run_stream.py`) the shipped setting reaches 71.3%
current and 19.0% earlier, a geometric mean of 0.368. Current accuracy is
71.6% over the first ten tasks and 81.3% over the last ten, so learning does
not slow down along the stream. Earlier-class accuracy at the five reads is
33.7%, 19.3%, 15.3%, 10.6% and 15.9%: it falls as the generator is copied
again and again.

What this does not solve: most earlier examples are still misclassified.
The limit is the replay generator, not the encoder. A network of this size
trained on all classes together classifies about 60% of held-out images.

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

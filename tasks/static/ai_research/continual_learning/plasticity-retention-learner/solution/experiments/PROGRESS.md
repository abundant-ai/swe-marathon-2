# Experiment log (UTC)

## 2026-12-06

- Set up the supplied saved-model evaluator on the A100. Baseline hypothesis:
  freezing a shared encoder after an initial training period makes old output
  weights useful indefinitely; a local cosine loss prevents later optimization
  from depending on the number of old classes.
- 09:44: The first supervised encoder lost its old decision geometry before
  freezing and had little useful discrimination for later classes. A faster,
  per-image multi-scale encoder performed better even at random initialization.
  Adding a two-view contrastive warm-up improved the late-current and final-old
  reads over the random encoder on the 16-task screen.
- 09:46: Shared conditional feature replay substantially improved how new
  classes fare against old ones (72.55% vs 20.83% late current with the random
  encoder) but final retention moved much less (16.93% vs 15.20%). Promoted
  this measured replay version over the starter implementation.
- 09:47: A trainable shared residual after the encoder gave 74.17% late
  current at the cost of cutting final retention to 8.47%; did not promote.
- 09:48: CPU and CUDA checks of resumed training passed both before any
  observations and across mixed batches and the encoder freeze boundary.
- 09:53: A short contrastive burn-in followed by replay with a slow old-row
  gradient improved final old accuracy to 21.53% on the 16-task screen (late
  current 65.96%). More real loss boosted current at a retention cost.
- 09:57: Increasing replay weight improved old accuracy but substantially hurt
  current accuracy. Denser spatial pooling and perturbing replay with the
  reconstruction residual did not improve the joint result. Feature flow
  improved current over the warm-up variant, but old accuracy fell.
- 10:03: Pixel flow replay with a continuously trained encoder recovered 79.26%
  late current but only 14.55% final old on its 12-task screen; it was also
  substantially slower than feature replay. The smaller energy-score feature
  generator gave nearly the same short-stream scores as the variational one.
- 10:09: On a 50-task screen with a different class order and one-fifth the
  usual examples, the warm feature replay variant maintained late current
  accuracy (66.61% vs 65.76% early), but retained only 8.65% at the final read.
  Shrinking the learned shared residual and moving it slowly did not fix its
  effect on retention.
- 10:19: On the full stream, short warm-up and slow old-row gradients raised
  old accuracy from 5.55% to 12.05% with essentially unchanged late current
  accuracy. The task-aware fresh baseline still learned substantially faster.
- 10:22: Replacing the VAE with an energy-score decoder reduced the checkpoint
  to 18.17 MiB and improved final old accuracy to 13.25%, with late current
  accuracy of 85.95%.
- 10:29: Training-only class balance raised final old accuracy to 17.25% at
  77.51% late current. Selected this setting by harmonic mean of late current
  and final old, then started a full-duration second-order confirmation run.
- 10:38: Isolated the main updates in the selected method. Removing decoder
  distillation dropped final old from 25.13% to 13.20%. Removing augmentation
  or the local loss mildly hurt both metrics; letting older rows use the full
  gradient did not lower retention in this short run.
- 10:44: Confirmed the shipped default on a second complete class order:
  67.45% early and 68.62% late current, with 11.35% final old. Retention is
  sensitive to the stream order even when late learning remains steady.

## Second round: the encoder keeps training

- A fixed encoder is no longer acceptable: every weight that computes a
  prediction has to be trained on every task. Hypothesis: an encoder that
  keeps taking steps, held near a copy of itself taken when new classes
  arrive (the same moment the generator is copied), keeps the feature space
  the generator was trained in and loses little.
- Implemented as one minus cosine between the features of incoming images
  under the encoder and under the copy, weight `hold`. Resume from a saved
  file is exact on CPU, and no saved weight tensor stands still.
- Four settings on three full streams with new class orders: hold 1,000
  without the contrastive loss, 0.372 (current 72.5%, earlier 19.1%); hold
  100 with the contrastive loss kept on, 0.347 (current 81.5%, earlier
  14.8%); hold 100 and hold 10 without the contrastive loss were lost to a
  machine failure and are not measured.
- Conclusion: the strong penalty is shipped. The weaker penalty shows that a
  moving encoder learns new classes much better, and that the generator's
  copy does not follow it; closing that gap is the open problem.

## Third round: where the score is lost, and a generator that follows the encoder

- Question first: is the score lost in the generator, in the readout or in
  the encoder? `diagnose.py` now fits a closed-form linear classifier on the
  learner's features of training images of every class at each audit. It is
  a probe only; the learner may not keep such statistics.
- On the example stream the shipped learner reads 60.1% on the classes being
  taught and 21.2% on earlier ones (geometric mean 0.357). The closed-form
  readout on the same encoder reads 30.7% and 31.7% (0.312). The trained
  readout is already level with the best linear readout of its encoder, so
  neither a better generator nor a better readout can add much. The encoder
  is the limit.
- `featscan.py` compared encoders after the first task with the same probe.
  Full resolution in the first block matters most, then the contrastive
  loss, then width: 30.9% for the shipped 32/64/128 encoder, 37.6% for
  64/128/256 with the first block at full resolution. Averaging with the
  mirror image adds two to three points everywhere.
- Full streams with the wide encoder: 0.377 with hold 1,000; 0.395 with
  hold 300 and the contrastive loss kept on; 0.376 with hold 100, where the
  generator's copy no longer describes the space the encoder is in.
- Hypothesis: let the generator follow the encoder. A residual network, the
  translator, is trained on incoming images to turn the anchor's features
  into the encoder's, and carries the copy's generated vectors across before
  the generator relearns them. Measured: 0.406 at hold 300, 0.408 at hold
  100, 0.399 at hold 30. Without it hold 100 gave 0.376.
- Shipped: wide encoder, mirror-averaged prediction, contrastive loss kept
  on, hold 300, translator of width 512. At hold 300 the earlier classes are
  kept slightly better at the end of the stream than at hold 100.
- The closed-form probe on the shipped learner reads 0.410, again level
  with its trained readout. What remains is in the encoder: it separates
  the earlier classes at about 35% at the end of the stream.
- Not helpful: a wider generator, four generated vectors per example, a
  warm-up of 4,800 examples (0.350), a trained output map with a variance
  and covariance loss.
- A last batch at looser holds: a linear translator (0.417 at hold 30), a
  translator also fitted on blends of two current images (0.421 at hold
  100, 0.392 at hold 30), a firm hold on blends only (0.375) and a drift
  measured through a network that undoes it (0.397). The same change moves
  the mean up at one hold and down at another, so these are within
  run-to-run variation of the shipped 0.406. Kept the shipped setting.
- Shipped setting on three full streams with new class orders: 0.425
  (0.435, 0.426, 0.413; current 74.8%, earlier 24.1%), against 0.372 for
  the second round. About 2,250 learner seconds per stream.
- Repeats with another learner seed: hold 30 with the linear translator
  0.405 (was 0.417); hold 100 with the translator fitted on blends 0.416
  and 0.420 (was 0.421). The second repeats within 0.005 and is 0.013
  above hold 300. Shipped it: hold 100, translator fitted on incoming
  images and their blends.
- Also tried, no gain: contrastive weight 3; classification loss reaching
  the encoder at 30% or 0% after the warm-up; hold 10; an offset on the
  newest two classes at prediction; 1.5 and 2 training passes per batch.
- Shipped setting on three full streams with new class orders: 0.445
  (0.450, 0.459, 0.427; current 77.8%, earlier 25.5%), against 0.425 for
  hold 300. About 2,830 learner seconds per stream.
- Replay drawn from a running average of the generator instead of its
  last weights. Example stream: rate 0.8% gives 0.426, 0.421, 0.417; rate
  3% gives 0.424, 0.425; base 0.419 to 0.422. Earlier-class accuracy rose
  by 1.5 to 2.5 points in all nine runs with the average, arriving-class
  accuracy fell by about 4. Combined with an offset on the newest classes
  (0.412 to 0.424), a stronger generator pull or three generated vectors:
  no gain.
- Shipped the average at 3%. Three full streams with new class orders:
  0.462 (0.466, 0.469, 0.452; current 75.5%, earlier 28.3%), against
  0.445 without it. About 2,500 learner seconds per stream, file 92 MiB.

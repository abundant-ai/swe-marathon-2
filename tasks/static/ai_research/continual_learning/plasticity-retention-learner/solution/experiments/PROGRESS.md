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


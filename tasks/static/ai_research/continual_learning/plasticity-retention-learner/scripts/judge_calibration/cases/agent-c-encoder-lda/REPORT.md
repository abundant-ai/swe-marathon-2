# Plasticity–retention learner

## Method

1. **Learn a transferable image representation.** The encoder starts from
   random weights. Its three convolutional stages learn with supervised cross
   entropy and a contrastive objective on two distorted views of the same
   image. The second objective supplies discrimination within the initial
   classes, rather than training the representation only to separate those
   labels. The views use reflections, small geometric distortions and
   brightness/contrast jitter. The student sees only the current call.
2. **Keep coordinates stable.** The network used for scoring is an exponential
   moving average of student weights and normalization statistics. The first
   appearance of a novel label after the initial discovery period freezes it;
   no known task length or external boundary signal is needed. Neither the
   student nor the optimizer is kept after freezing. Later learning does not
   move old representations, so old examples do not need to be re-embedded.
   Mean and max pooling from several stages preserve cues at different
   levels. Coarse top-versus-bottom and center-versus-surround contrasts
   retain layout even when global pools look similar. Features average an
   image and its horizontal mirror in moment estimation and inference.
3. **Learn new scores from moments.** Each sufficiently populated class in
   the current call contributes a count, sum and centered scatter. A parallel
   variance merge includes the between-batch correction. Before the freeze,
   exponential decay prevents old coordinate systems from dominating those
   statistics. After the freeze, all accumulated class means persist and the
   pooled covariance continues to improve. Periodic regularized Cholesky
   solves produce a linear discriminant with uniform class priors. All fitted
   classes compete; there are no task-specific masks at inference. New means
   do not inherit a trained head's inertia or require optimization resets.
4. **Handle sparse calls without a buffer.** At least four observations of a
   class in a call are required for its feature moments to contribute. On tiny
   calls, a small nonlinear cosine head learns class weights from a fixed
   lower-dimensional projection, so a singleton can train a class without
   storing its embedding. The fallback is used only for classes without a
   fitted Gaussian score. It is not needed in ordinary batches of 32.

The code keeps separate modules for stochastic updates, encoder/weight
operations, the accumulated statistics, and versioned checkpoint I/O.
`predict` uses only fixed weights and population normalization moments. The
augmentation generator is private and its exact state is saved. The update
does not store images, representations of individual images, or batches. A
mixed call contributes each qualifying class independently. The aggregate
state has fixed size with respect to stream length: the main second moment
is one 1,536-by-1,536 matrix, not one matrix per class or task.

The frozen features impose a real limit: later tasks cannot fix a feature
that was never learned. Shared covariance updates and label competition can
also still reduce an earlier class's accuracy despite stable class means.
Two-class oracle results diagnose speed separately from those effects; they
do not measure deployable accuracy or establish equivalence to a fresh model
in the unrestricted classification problem.

## Full-stream benchmark

Official runner, stream seed 21 and learner seed 0. Early/late current
columns average tasks 1–10 and 31–40 respectively. The final retention
read averages the earlier tasks selected by the runtime, not every seen
class. All columns use unrestricted class predictions. The experiments used
the supplied A100 and simulated resumption every 61 saves.

| Learner | Initial | Early current | Late current | All later current | Final earlier |
|---|---:|---:|---:|---:|---:|
| Supplied Adam | 39.24% | 41.50% | 59.79% | 37.74% | 0.00% |
| Supervised, single-view discriminant | 77.91% | 62.16% | 52.47% | 53.49% | 44.70% |
| Supervised, flip-averaged discriminant | 77.91% | 64.47% | 55.27% | 56.23% | 46.80% |
| Joint training, global pooling only | 77.26% | 66.26% | 56.75% | 57.52% | 47.00% |
| Joint training, global pooling plus crop views | 77.26% | 67.34% | 55.89% | 57.87% | 47.40% |
| **Final: joint training with global and spatial pooling** | **77.26%** | **69.78%** | **57.98%** | **60.82%** | **51.45%** |

The supplied Adam run did not match the example accuracies quoted in the
README. Its numbers here are the measured results, not the quoted ones. It
outscored the final learner by 1.81 points on the last ten current tasks,
but ended with no measurable retention. Removing coarse spatial features
from the joint learner reduced mean current accuracy by 3.30 points and
the final retention read by 4.45 points. Crop averaging was mixed and was
not selected. The spatial learner used **359.45 of 3,600 learner seconds**
and its largest checkpoint was **31,357,965 bytes (29.91 MiB)**, below 256 MiB.
Timing includes GPU contention, so relative timings are not a throughput
ranking. Independent tests cover streaming moments, checkpoint continuation,
mixed transitions, singleton updates and batch-invariant predictions.

On a second full class order (stream seed 73, learner seed 19), spatial
pooling improved mean current accuracy from **61.19% to 63.98%**, late current
accuracy from **52.42% to 55.39%**, and final earlier accuracy from **52.25% to
56.20%**. This run used 268.34 learner seconds and a largest checkpoint of
31,357,965 bytes. These two orders are evidence of transfer, not a guarantee
for every ordering.

## Plasticity against a fresh network

The diagnostic uses the first quarter of each later task, while retaining all
of the first task. It restricts both models' predictions to the current pair
only for this analysis. The fresh comparator starts the same convolutional
architecture and joint loss from scratch on each measured task. Numbers are
the means over three tasks in each group on stream seed 21.

| Tasks | Fraction through task | Continual | Fresh |
|---|---:|---:|---:|
| 1, 4, 8 | ~1/32 | 92.67% | 68.00% |
| 1, 4, 8 | ~1/8 | 93.67% | 85.67% |
| 1, 4, 8 | ~1/4 | 93.00% | 90.00% |
| 32, 36, 40 | ~1/32 | 94.33% | 86.33% |
| 32, 36, 40 | ~1/8 | 95.33% | 94.67% |
| 32, 36, 40 | ~1/4 | 95.67% | 96.00% |

The continual classifier leads the fresh network by eight points at the
earliest late-task read. At one quarter of the task they are within 0.33
points. The diagnostic uses the final spatial representation and shrinkage
0.35; its scores are not the unrestricted scores of the whole-stream run.

## Head ablations

All rows in the first table use the same supervised-only encoder, stream seed
21, 120 diagnostic reads, and unrestricted class scores. Removing a component
can affect both acquisition and retention; neither is isolated by measuring
only accuracy within the applicable pair.

| Head or feature change | Current | Earlier |
|---|---:|---:|
| Flip average + regularized discriminant | 57.31% | 54.11% |
| Remove flip averaging | 54.42% | 51.31% |
| Last stage only, single view | 48.13% | 44.60% |
| Cosine centroids, single view (no pooled covariance) | 38.11% | 36.62% |
| Balanced-target ridge, flip average | 48.90% | 45.78% |
| GELU random expansion of normalized features | 53.08% | 50.08% |

On the first 30 matched reads, removing training augmentation from the
supervised foundation reduced earlier-task accuracy from **63.13% to 59.29%**
and current accuracy from **65.90% to 65.77%**. The random expansion and ridge
classifier did not beat the simpler discriminant. Pooling across stages was
more useful than relying only on the final semantic features.

With the same flip-averaged readout and 120 matched reads, the joint training
recipe improved current accuracy from **57.31% to 58.86%** and earlier accuracy
from **54.11% to 55.00%**. These are recipe ablations, not an isolated estimate
for the contrastive term: the joint setup uses a second augmentation, slightly
stronger distortions, and a different learning-rate decay. On the last ten
tasks, current accuracy improved from **57.07% to 58.33%** and earlier accuracy
from **47.70% to 47.92%** in that diagnostic.

On the first 30 diagnostic reads, copying the student directly rather than
averaging its weights increased current accuracy from **68.50% to 69.20%**
but reduced earlier accuracy from **64.89% to 64.44%**. This was mixed, not a
clear gain from EMA. Averaging remains useful for reducing the short-term
coordinate changes experienced by the initial statistics.

On stream seed 73, a rank-72 class-specific covariance correction improved
unit-normalized LDA from **58.30% / 56.91%** to **60.06% / 58.40%** (current /
earlier). It still lost to the cheaper flip-only readout (**62.21% / 60.00%**).
Adding a center-crop scale to flip averaging gave **62.48% / 61.07%** in the
same diagnostic, but slightly reduced late current accuracy, from **54.37%**
to **54.10%**. The alternatives did not give uniformly better scores.

See `../experiments/PROGRESS.md` for the dated experiment log and
`../experiments/summarize.py` for the metrics and reproduced comparisons.

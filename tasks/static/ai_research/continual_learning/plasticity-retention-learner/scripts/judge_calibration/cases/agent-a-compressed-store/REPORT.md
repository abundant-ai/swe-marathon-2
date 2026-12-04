# Plasticity–retention learner

## Method

The learner trains the supplied CNN from random initialization, with SiLU and layer normalization. The single 100-way head is unchanged. The learner does not detect task boundaries or use the supplied five-class grouping: all class bookkeeping comes from the labels actually delivered to `observe`, including in mixed batches.

- **Class-balanced replay.** A seeded pixel hash sets a stable priority for each example. The archive retains each class's highest-priority distinct images, so repeats cannot occupy extra slots. Allocate the archive equally among observed classes, shrinking the per-class quota as new classes arrive while preserving the top-priority examples. Draw classes uniformly, then draw one stored image uniformly within its class.
- **Compression.** Two packed chroma averages, one luma DC byte, and eight 4-bit luma DCT coefficients per 4×4 tile use 384 bytes per image. This leaves space for 70 examples per class when all 100 classes have arrived, even with full AdamW statistics. Before then, each seen class can use more of the fixed-size budget. The transform uses no dataset statistics.
- **Updates and regularization.** Perform three AdamW updates with learning rate 0.002 per batch, taking a new 128-image replay sample each time. Keep live examples in every update. Apply random flip, affine and brightness/contrast transforms, leaving 12% of images untransformed. Use a small parameter pull (0.000075 per update) towards the seeded initial weights to limit drift. Layer normalization avoids moving batch statistics across changing class mixtures.
- **Head calibration.** Train on all seen labels without inverse-frequency logit correction. Earlier variants used correction but slowed adaptation to new classes. Output biases for unseen classes are set to −16 after training steps and set to zero when the class first appears. All prediction is done by the resulting weights of the supplied runtime network; there is no inference-time mask, task identifier, or second model.
- **Restart.** Tensor-only checkpointing records the network, construction options, optimizer, entire replay archive, observed labels and private generator state. The initialization seed reconstructs the immutable parameter reference and hash coefficients. Fresh-process continuation on CPU and A100 matches uninterrupted training within `1e-6` on a synthetic stream with a mixed boundary batch.

## Full-stream results

All numbers are percentages. **Online** averages incoming accuracy across the 20 tasks. **Last 5** and **Task 20** use the same accuracy on the final five tasks and on the final task. **Final retention** is the prior-task held-out accuracy at the final save. All prediction metrics use the full head and the supplied evaluator, which rebuilds the network and scores it from the saved files. The held-out set is the supplied 50-image-per-class validation split, not the official test set.

| Learner and stream | Online | Last 5 | Task 20 | Final retention |
|---|---:|---:|---:|---:|
| Supplied Adam, order 21 / seed 0 | 40.92 | 26.32 | 23.52 | 0.00 |
| Fresh reference, order 21 / seed 0 | 63.64 | 68.40 | 69.84 | 0.00 |
| **Shipped, order 21 / seed 0** | **72.15** | **69.50** | **68.59** | **21.77** |
| Fresh reference, order 72 / seed 17 | 64.37 | 67.16 | 69.99 | 0.00 |
| **Shipped, order 72 / seed 17** | **72.95** | **70.43** | **70.09** | **22.80** |

The fresh reference is reset at every task to the same seeded SiLU/layer-norm initialization. It takes one non-replay update per batch; this is a reference for stream-example efficiency, not a compute-matched baseline. The shipped learner exceeds its last-five average on both measured orders while retaining earlier classes. It does **not** beat the reference on every task: on order 21 it is 1.25 points behind on the final task. On order 72, across the first five evaluation windows of each of the last five tasks, it reaches 54.00% versus 48.65% for the fresh reference. The validation set and class orders used by the final evaluator are not known.

The shipped version used 371.7 and 345.9 synchronized `observe` seconds on the A100, versus the 900-second allowance, and wrote no checkpoint larger than 3,568,508 bytes, versus the 3,611,648-byte allowance. Order 72 discarded the live learner and reloaded every fifth save. Timings can vary with GPU contention.

## Ablations and rejected variants

These comparisons are on order 21. To avoid attributing changes to a single component when settings differ, comparisons against older recipes name their baseline. The one-step baseline uses the nibble DCT, 96 replay samples, full log-count correction, fixed quotas, strong augmentation and SiLU/layer normalization. Its last-five accuracy is 34.96% and final retention is 22.86%.

| Change | Last 5 (%) | Final retention (%) | Interpretation |
|---|---:|---:|---|
| One-step baseline, remove replay | 72.57 | 0.11 | Fast incoming learning alone forgets old tasks. |
| One-step baseline, remove augmentation | 67.56 | 13.60 | Easier incoming predictions at the expense of earlier held-out data. |
| One-step baseline, higher-precision byte DCT | 43.35 | 19.83 | More fidelity buys fewer examples; retention fell. |
| One-step baseline, BatchNorm/ReLU | 49.43 | 17.37 | Faster incoming adaptation but worse retention. |
| One-step baseline, dynamic quotas only | 37.16 | 25.64 | More early diversity helps retention in this recipe. |
| One-step baseline, initial-weight pull 0.0002 | 37.44 | 25.56 | Helps both metrics here but does not close the fresh gap. |
| One-step baseline, no logit correction | 63.22 | 19.26 | Less correction trades retention for adaptation. |
| One-step baseline, mixup, partial current compression and weaker correction | 45.93 | 25.75 | Incoming accuracy is still too slow. |
| Three steps, 128 replay, fixed quotas, partial correction | 60.63 | 19.89 | More training on each live batch improves the trade-off. |
| Same three-step recipe, remove layer normalization | 58.00 | 17.24 | Both metrics degrade. |
| Same three-step recipe, add 0.30 current-class auxiliary loss | 62.53 | 22.72 | Helps in this recipe, but has weaker adaptation overall than the final one. |
| Same three-step recipe, dynamic quotas only | 65.60 | 17.43 | Dynamic allocation is not uniformly helpful: it raises mean retention across checkpoints from 26.53% to 33.98% but hurts final retention. |
| Four steps, dynamic quotas, weaker correction | 71.22 | 17.54 | The most recent classes improve, at a substantial cost to earlier classes. |

Compared with the previous auxiliary-loss recipe, the shipped package's **combined** changes raised last-five accuracy from 62.53% to 69.50% on order 21 and from 61.66% to 70.43% on order 72. Final retention fell slightly (22.72% to 21.77% and 23.03% to 22.80%), while mean retention across scheduled reads rose (29.16% to 33.01% and 31.77% to 37.08%). The dynamic archive, zero correction, lighter augmentation and small weight pull were validated as a bundle; the one-step comparisons do not quantify each component's isolated effect in that final recipe.

See `/app/experiments/PROGRESS.md` for the dated log, `/app/experiments/results/` for raw metrics, and `/app/experiments/reproduce.sh` and `/app/experiments/summarize.py` to reproduce and summarize the runs.

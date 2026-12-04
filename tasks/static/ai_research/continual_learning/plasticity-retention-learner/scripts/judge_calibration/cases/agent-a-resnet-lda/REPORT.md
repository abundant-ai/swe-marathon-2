# Plasticity and retention without example replay

## Method

1. **Learn a stable feature space.** For the first 480 observations, take three momentum SGD steps per observation with label-smoothed cross-entropy. Reflection crops, horizontal flips, and color perturbations are generated only from the current batch. An auxiliary loss asks the first 320 pooled activations to predict an 8×8 grid of RGB and channel-averaged horizontal/vertical absolute-difference averages. These targets are computed from the augmented images, require no extra head, and encourage features that carry information beyond the first five labels.
2. **Freeze the feature extractor and its batch normalization.** Old statistics then remain meaningful. For each batch after the switch, measure pooled features for the original and reflected images, and merge them into class counts, class sums, and a shared within-class scatter. The merge includes the correction for displacement between the previous and incoming means. Mixed batches contribute to each class directly; this phase does not need task lengths or a boundary signal.
3. **Refit one joint classifier.** Every eight batches, shrink the pooled covariance toward a diagonal and solve `W[c] = covariance⁻¹ mean[c]`. Write `W[c]` and `−mean[c]·W[c]/2` directly into the existing head, masking classes not yet observed. The covariance captures correlated nuisance directions that a diagonal or nearest-mean classifier cannot. Old class means are never deleted, and all classes use the same classifier at prediction time.
4. **Favor the current cohort moderately.** Add 3 logit units to the seen classes in the cohort containing the maximum output index in the current batch. This uses the specified five-label grouping, not a task ID, file-save timing, or prediction-time signal. When the cohort changes, the previous cohort loses the offset; its moments stay intact. This prioritizes incoming accuracy while preserving nonzero earlier-task accuracy.

The feature extractor cannot become less trainable due to a long optimization trajectory because late adaptation does not use its gradients: the head can incorporate a class as soon as its features arrive. The downside is that it cannot learn new visual features after the switch. Stable feature coordinates also do not prevent interference: similar newly added classes still compete with earlier ones.

### Checkpoint and inference

The checkpoint contains the unmodified runtime module's state dict, SGD momentum while bootstrapping, the aggregate moments, a step counter, settings, and the private augmentation generator state. No images, per-image activations, or examples are stored. The checkpoint phase chooses the correct optimizer on load; there is no external state. At prediction time the runtime calls only its own evaluation-mode ResNet-18. Flipped views and spatial targets are training-only.

## Results

Online accuracy means the unweighted mean of official per-task incoming accuracies unless noted otherwise. Final retention is the official mean held-out accuracy over earlier tasks at the last save. It does not include the most recently completed task. Full streams and shorter ablations have different save grids; compare runs within a table. Only the supplied 450/50 training/validation split was used.

| Twenty tasks, stream seed 21 / model seed 0 | Online mean | Last five, mean | Task 20 online | Final retention |
|---|---:|---:|---:|---:|
| Supplied Adam, uninterrupted | 66.90% | 66.35% | 63.35% | 0.00% |
| Supplied Adam, freshly initialized at task 20 | — | — | 71.98% | — |
| Contrastive bootstrap + LDA | 19.51% | 12.16% | 13.28% | 10.40% |
| Supervised bootstrap + LDA | 23.91% | 15.34% | 14.15% | 13.79% |
| Contrastive bootstrap + isolated residual experts | 17.76% | 8.30% | 9.09% | 12.38% |
| Spatial bootstrap + LDA, without current-cohort bias | 27.35% | 18.48% | 17.24% | 15.66% |
| Spatial bootstrap + LDA, with current-cohort bias | 52.59% | 48.81% | 44.14% | 11.89% |
| Spatial bootstrap + LDA, adaptive Gaussian calibration | 47.87% | 44.15% | 38.94% | 13.52% |
| Spatial bootstrap + symmetric feature-map replay | 33.14% | 24.57% | 22.07% | 19.81% |
| Two isolated paths, reset and retrain the plastic path per cohort | 54.75% | 52.70% | 51.15% | 8.97% |
| **Finer spatial targets and three warmup steps, with current-cohort bias (shipped)** | **54.59%** | **49.29%** | **44.98%** | **14.38%** |

In the coarse spatial warmup ablation, the bias adds 26.90 percentage points on task 20 and costs 3.77 points in final retention relative to the model without bias. The finer warmup improves both scores at the same bias. The shipped learner retains more than uninterrupted Adam, **but does not match fresh-start learning** on task 20 (44.98% vs. 71.98%). The selected run took 87.63 synchronized seconds in `observe` and its largest checkpoint was 91,114,117 bytes, versus allowances of 1,800 seconds and 179,587,648 bytes.

The two-path variant split channels throughout the existing network, using a frozen statistical path for earlier classes and a resettable supervised path for the current group. It gained 6.17 points of task-20 accuracy over the shipped learner but lost 5.41 points of earlier-task accuracy; the added plasticity did not compensate for the loss in retention.

On a second class order and initialization (stream seed 8, model seed 3), the shipped learner reached 53.50% mean online accuracy, 50.91% over the last five tasks, 41.74% on task 20 versus 73.30% for fresh Adam, and 17.09% final retention. The coarse spatial variant reached 39.66% on task 20 and 14.63% final retention. The direct release run took 71.74 synchronized seconds and used at most 91,113,861 checkpoint bytes. The candidate full runs reload every fifth save. A fresh-process synthetic test found bitwise-identical resumed state across bootstrap, feature freezing, and a mixed-label boundary, and bitwise agreement between the compact release and the measured prototype.

| Five-task ablation, same seeds | Online mean | Final retention |
|---|---:|---:|
| Contrastive bootstrap + LDA | 33.64% | 30.00% |
| Diagonal covariance instead | 29.77% | 26.90% |
| Balanced ridge instead | 31.00% | 29.30% |
| Supervised bootstrap, no contrastive loss | 41.20% | 35.60% |
| No reflected views, same supervised bootstrap | 41.53% | 35.70% |
| Supervised 480-step bootstrap, no spatial loss | 41.08% | 35.20% |
| Supervised 480-step bootstrap, with spatial loss | 45.78% | 39.00% |
| Finer spatial targets and three warmup steps, without bias | 47.23% | 41.70% |
| Supervised 384-step bootstrap, with current-group bias | 55.15% | 22.10% |
| Gaussian replay; real current and synthetic old joint classification | 56.62% | 5.70% |
| Gaussian replay; joint classification only on synthetic old and new | 33.01% | 37.20% |

**What did not work.** Instance contrast was worse than supervised training. Solving for a full shared covariance helped; a ridge head did not. Spatial supervision improved both metrics in a matched-length ablation. The extra reflected view had no measurable benefit in the supervised ablation; it was retained in the spatial configuration used for comparison. Isolated experts reduced destructive parameter updates but did not yield well-calibrated scores for novel classes. Gaussian replay improved incoming accuracy in one variant but usually lost most earlier-class accuracy; restricting joint classification to synthetic inputs reduced that loss but hurt online learning. A current-group bias raises late-task accuracy at a cost in retention; it is not a principled elimination of interference.

## Reproduction

Run from `/app` on the supplied A100 with the installed runtime:

```sh
export PYTHONPATH=/app:/app/experiments:/opt/plasticity_retention
export OMP_NUM_THREADS=2 PYTHONDONTWRITEBYTECODE=1
/opt/venv/bin/python experiments/summarize.py
/opt/venv/bin/python experiments/reproduce.py fine_prior_s21_m0 /tmp/fine-prior.json
/opt/venv/bin/python experiments/reproduce.py release_fine_s8_m3 /tmp/second-seed.json
/opt/venv/bin/python experiments/reproduce.py contract_release_fine /tmp/contract.txt
```

`experiments/results/` records the full per-task counts and retention curve. `experiments/prototype/` preserves experimental methods independently of the vendored learner. The A100 timings are synchronized for candidate runs; concurrency varies, so exact timings are not reproducible. Adam's supplied-run timing is the original runtime measurement without per-batch synchronization. The fresh Adam comparison masks out non-target examples only during training at the mixed boundary; it still predicts from all 100 outputs and is evaluated on the official snapshot grid.

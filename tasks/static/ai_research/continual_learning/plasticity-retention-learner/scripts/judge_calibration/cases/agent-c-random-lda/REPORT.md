# Exemplar-free plasticity and retention

## Method

The learner uses a seeded, multiscale convolutional feature network. Before
the first statistical update, it conditions the random patch filters with a
regularized inverse power of the first batch's pooled patch scatter (skipped
when the first batch is too small). This boosts spatial frequencies that
otherwise elicit little response. The patch buffer and scatter are local
temporaries; only the resulting filters persist. Absolute responses encode
textures at two resolutions, and a deeper random convolution encodes their
spatial arrangement. The router also sees pooled color, color-difference and
oriented-edge histograms. The coordinate system then stays fixed, so the
representations accumulated for old classes remain meaningful even when their
images stop arriving. The classifier assigns a joint score to every seen
class; it does not infer the answer from a task hint or from neighboring
images in a prediction batch.

The discriminant tracks per-class counts and sums and one pooled second moment.
Subtracting the between-class part gives shared within-class scatter. A
ridge-regularized solve turns class means into a linear discriminant, with no
iterative head that can become hard to optimize or that must push down old
classes to learn new ones. The ridge has both an isotropic term and a
per-coordinate term scaled by the empirical within-class variance. During
enrollment the learner refits frequently, then uses a coarser cadence. It
forms a translated view using only the current batch and averages its
features with its mirror before updating the moments. Prediction similarly
averages the original and mirror scores. Training on symmetrized features
lets the covariance describe the representation that is actually scored.

The statistical head forms a class update from a cohort of at least four
images in the same call. If an unrepresented class has too few images for a
cohort, a small cosine network can update its weights instead, after a lossy
64-dimensional nonlinear projection. The learner never stores an image, a
per-image descriptor or a synthetic replay exemplar. Checkpoints hold model
weights, aggregate moments, the fitted discriminant, counters and augmentation
RNG state. The saved-state test verifies tensor equality after continued
training in both the original and a new Python process, includes singleton
and boundary batches, and compares prediction
before and after splitting and shuffling a batch. It also compares saved
state before and after prediction.

## Measurements

The supplied full stream uses stream seed 21 and learner seed 0. Current
columns average held-out accuracy from regularly spaced checkpoints. Final
earlier-task accuracy uses the evaluator's sampled read; final all-class
accuracy instead evaluates every held-out class at once.

| Full 50-task stream | First 10 current | Last 10 current | Final earlier | Final all-class |
|---|---:|---:|---:|---:|
| Initial stationary model | 70.7% | 39.5% | 36.6% | — |
| Color/edge branch without patch conditioning | 72.7% | 40.7% | 37.3% | 35.0% |
| Patch conditioning and color/edge branch | 75.2% | 43.3% | 39.9% | 37.6% |
| Also average mirror features at training | 75.8% | 44.3% | 40.3% | 38.7% |
| Instead use variance-scaled ridge | 75.9% | 44.8% | 41.2% | 39.2% |
| **Final: both mirror pooling and variance-scaled ridge** | **75.9%** | **45.6%** | **42.8%** | **40.4%** |

The final recipe used 215.2 measured learner seconds (allowance 3,600) and a
largest checkpoint of 27,926,006 bytes (limit 268,435,456). The test restored
the learning process every 19 saves, in addition to the restore used for
every measured prediction. On a second 50-task class order (stream seed 13,
learner seed 307, shortened to 16,000 examples per task), patch conditioning
raised last-ten current from 40.9% to 42.7%, final earlier accuracy from
37.1% to 39.6%, and final all-class accuracy from 35.7% to 38.3%.
The final recipe improved those results further, to 45.6%, 41.7%, and 40.6%,
respectively.

These are class-incremental results. A fresh model given just two classes
is not exposed to the same cross-class competition. In a separate oracle
diagnostic, simply restricting the continuing color/edge model to the two
correct candidate labels gave 92.5% last-ten accuracy (50 tasks, 14,000
draws per task), versus 94.9% for the same model reset at each task. Thus
there is a small within-pair gap to fresh training and a much larger gap
from routing among all the classes. No oracle restriction is used in
production, and the learner does not match fresh two-class accuracy in the
task-blind evaluation.

### Controlled screens

Each row below except the expert rows uses the same first 30 tasks shortened
to 8,192 examples per task. Accuracy is in percent. «Earlier» is the final
runtime retention read, not the average of retention at multiple times.

| Variant | First 10 current | Last 10 current | Earlier |
|---|---:|---:|---:|
| Stationary multiscale convolution + regularized linear discriminant | 67.5 | 37.5 | 35.9 |
| More filters and denser spatial grids | 68.3 | 37.2 | 38.3 |
| Six soft prototypes per class | 68.2 | 37.2 | 37.5 |
| Add spatial color/edge histograms | 69.1 | 38.4 | 37.2 |
| Condition the first convolutional filters on pooled patch scatter | 70.4 | 39.8 | 40.1 |
| **Condition filters and add spatial color/edge histograms** | **71.5** | **40.1** | **40.5** |
| Remove learned covariance from that combined model | 46.8 | 17.4 | 15.3 |
| Also condition the deep random filter bank | 70.6 | 39.4 | 39.6 |
| Add a projected class-specific covariance correction | 66.4 | 35.3 | 36.7 |
| Add a contrastive branch trained on the first pair only | 68.5 | 37.2 | 37.1 |

Soft specialist fusion was counterproductive: on a separate matched 10-task
screen at 12,000 examples per task it reduced mean current-class accuracy from
69.1% to 64.3%, and reduced final earlier-class accuracy from 63.3% to 58.8%.
Only reranking the most likely pair was less damaging (68.4%, 63.1%), but
still did not beat the router on its own.
Increasing width and adding multimodal prototypes each improved retention
in this screen, but did not improve both objectives together.

| Augmentation ablation (color/edge router) | Last 10 current | Final earlier |
|---|---:|---:|
| Random crop/flip at training; mirror score averaging at inference | 38.4 | 37.2 |
| Omit random crop/flip at training | 38.7 | 37.2 |
| Omit mirror score averaging | 38.6 | 36.3 |
| Average two mirror features for each training sample | 39.3 | 37.6 |

## Reproduction

The experiment script `experiments/run.py` wraps the supplied evaluator. Each
result JSON includes the seed, stream length, and variant settings, and
`experiments/reproduce.py` reruns those settings, for example:

```sh
/opt/venv/bin/python experiments/reproduce.py experiments/frozen_baseline.json
/opt/venv/bin/python experiments/reproduce.py experiments/screen_coloredges.json
/opt/venv/bin/python experiments/reproduce.py experiments/full_symmetric_diagonal.json
/opt/venv/bin/python experiments/reproduce.py experiments/alternate_final.json
/opt/venv/bin/python experiments/check_contract.py --restart
```

Regenerate `experiments/baseline_5.json` with `experiments/run.py --tasks 5
--reload 5`. See `experiments/PROGRESS.md` for the dated
experiment log. Timing depends on whether other experiments are sharing the
GPU, CPU threads, and checkpoint filesystem.

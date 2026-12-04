# Plasticity–retention learner

## Method

The runtime's unmodified CNN uses GELU and layer normalization (one-group
GroupNorm in the convolutional layers). It starts from PyTorch's seeded
random initialization. Prediction is the single 100-way head in the
runtime model. There is no inference wrapper or task input.

1. **Stable replay space.** Train the whole network for 320 observations,
   then freeze the convolutional encoder and discard its AdamW moments.
   The convolutional features capture some image structure from the stream
   without letting later feature drift invalidate historical statistics.
   Both dense hidden layers and the head continue training. Random flips
   and replicated-edge translations of up to two pixels regularize training.
2. **Aggregate replay.** In log-transformed pooled feature space, maintain
   class counts and means and a pooled within-class covariance sketch.
   A class needs at least two examples in a batch to update its moments and
   at least 16 accumulated observations to be replayed. With 96 fixed
   landmark coordinates, store feature-to-landmark scatter and the full
   variance diagonal; no examples or per-example embeddings persist.
   The Nyström covariance is reconstructed by a ridge-stabilized triangular
   solve and supplemented with independent residual variance. Each update
   draws 128 transient synthetic features, uniformly across the eligible
   observed classes, and applies the inverse feature transform.
3. **Two loss scopes.** Real-example loss combines 90% cross-entropy over
   labels present in the batch and 10% cross-entropy over all observed
   labels. The global real loss subtracts one logit from absent classes,
   which reduces negative-only pressure on older classes. The synthetic
   examples train a separate global cross-entropy over all observed labels.
   Training masking does not constrain any prediction to a task.
4. **Recency calibration.** A 1.8-logit target offset for present labels is
   smoothed into the head's bias (25% per update). This recent-class prior
   restores competition for new classes without removing old candidates.
   The offset is removed before training and reapplied afterward. This
   works at mixed boundaries and does not depend on class-index groupings,
   task lengths, or checkpoint frequency.

`update.py` implements the objective, `weights.py` partitions the existing
network for training, `replay.py` and `statistics.py` manage aggregate
moments, and `checkpoint.py` owns serialization. Checkpoints contain the
network, AdamW buffers, aggregate replay and calibration state, observe
count, and the private generator state. The statistical coordinates are
deterministically constructed, independent of the data. Neither the
learner nor the experiments use any official CIFAR-100 test images.

## Measurements

All runs use the supplied checkpoint-only evaluator on an A100. *Late
online* is the mean of the evaluator's incoming-example accuracy for tasks
16–20. *Final retention* is the final mean held-out accuracy for tasks
1–19; each prediction competes against all 100 outputs. These are distinct
metrics, not the accuracy of a single validation set. The fresh oracle
restarts the same GELU/layer-normalized architecture and AdamW from the
same initial weights at each task, with no old competitors. It is an
experiment-only reference, not a valid continual learner.

| Seed 21 variant | Late online | Final retention | Result |
| --- | ---: | ---: | --- |
| Supplied plain Adam | 47.5% | 0.0% | `adam21.json` |
| Fresh-per-task oracle (flip only) | 71.2% | 0.0% | `fresh21.json` |
| **Delivered learner**, deterministic convolutions, reload every fifth save | **66.8%** | **10.7%** | `delivered21.json` |
| Landmark replay, fixed calibration (development run) | 66.8% | 11.5% | `lmbias21.json` |
| No replay (fall back to global real loss) | 73.7% | 0.0% | `lm-no-replay21.json` |
| Freeze a random encoder without warmup | 63.9% | 12.5% | `lm-no-warmup21.json` |
| Warm up for 120 instead of 320 observations | 64.9% | 11.5% | `lm-warmup12021.json` |
| Warm up for 490 instead of 320 observations | 65.8% | 12.4% | `lm-warmup49021.json` |
| Remove translations (keep flips) | 65.2% | 13.7% | `lm-nocrop21.json` |
| Fit replay moments in raw feature space instead of log space | 60.1% | 14.0% | `lm-linear21.json` |
| Replace log-space landmark replay with raw-space diagonal replay | 72.3% | 1.4% | `lm-diagonal21.json` |
| Remove the global real loss (retain the global replay loss) | 42.4% | 16.5% | `lm-noglobal21.json` |
| Remove recency calibration | 40.0% | 16.9% | `landmark21.json` |
| Adaptive calibration instead of fixed | 66.5% | 12.5% | `lmadaptive21.json` |
| Narrower, larger replay with stronger local loss | 57.9% | 15.6% | `lmsharp21.json` |
| Variance-matched translated residuals with retuned loss | 61.8% | 12.2% | `matched21.json` |
| Block covariance, no recency calibration | 55.1% | 9.7% | `logseed21.json` |

On stream seed 67, the delivered learner reached **66.5% late online** and
**11.2% final retention** (`delivered67.json`).

The shipped learner's full runs, synchronized after every update and
reloaded every fifth save, took 116.2 and 113.0 observe seconds against
900 allowed. Their largest checkpoint was 1,092,283 bytes against
1,152,448 allowed. CPU and GPU checks compare resumed and uninterrupted
updates across warmup, a mixed-label batch, and replay. They also verify
predictions from an independent weights-only reader.

**What did not work:** logit calibration cannot recover a new-class score
without some retention cost. Switching to completely local real-data loss
with block replay and no bias correction retained 17.6%, but reached only
13.3% late online (`local1.0seed21.json`). Strong current-class supervision
with old-only replay approached fresh plasticity but mostly erased old
classification. Adaptive calibration and larger replay yielded different
tradeoffs, not a clear improvement on both metrics. The fixed setting is
closer to the fresh reference than the other better-retaining settings;
the delivered run is 4.4 points behind the fresh reference and still
misclassifies most examples from past tasks.

## Reproduce

Run from `/app` with the provided Python environment:

```sh
export PYTHONPATH=/app:/opt/plasticity_retention
export OMP_NUM_THREADS=2
PY=/opt/venv/bin/python
$PY experiments/run.py --variant delivered --reload 5 --synchronize-observe --output experiments/reproduced.json
$PY experiments/reproduce.py experiments/lmbias21.json experiments/reproduced-variant.json
$PY /opt/plasticity_retention/run_stream.py cifar100-incremental --learner adam_learner
$PY experiments/check_contract.py --device cuda
$PY experiments/check_contract.py --device cpu
```

`experiments/` holds the raw checkpoint-evaluator counts, exact options,
contract check, and dated progress log. To reproduce any structured result,
pass its JSON file to `reproduce.py` in place of `lmbias21.json`. Some
development results predate deterministic convolutions, so exact counts can
differ on rerun. Wall-clock times vary with GPU contention. All settings were
developed on supplied data; performance on the grader's held-out class
orders and examples is not known.

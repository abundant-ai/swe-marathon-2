# Plasticity–retention learner

## Final full-stream results

The public default was evaluated on three complete CIFAR-100 streams with regular saves and a live learner reload every 19 saves. The supplied runtime computes accuracy from a separate restored copy, using mixed validation batches and no task hints. Early and late acquisition are means over the first and last ten tasks respectively. Final retention is the runtime's last read over its sampled earlier tasks, not a task-oracle score.

| Class order | Early acquisition | Late acquisition | Final earlier | Learner seconds | Largest checkpoint |
|---|---:|---:|---:|---:|---:|
| 21 | 0.627 | 0.773 | 0.082 | 1224.3 | 20.10 MiB |
| 43 | 0.602 | 0.610 | 0.052 | 1243.3 | 20.10 MiB |
| 97 | 0.609 | 0.665 | 0.089 | 1256.5 | 20.10 MiB |
| Mean | 0.613 | 0.683 | 0.074 | — | — |

Order 21 improves on the supplied Adam learner (0.461 late acquisition, 0.000 retained) but does not match the fresh two-class oracle (0.934 late acquisition). Earlier-class retention remains well below the 0.2 reference in the request. In particular, old pairs often remain separable in isolation while the correct old score loses to a more recent class. Neither the fresh-network acquisition target nor the desired retention level was achieved.

## Method

The learner uses a single shared, randomly initialized convolutional encoder. It feeds color and local differences into the learned stem and combines a steady low-level branch and a faster deeper branch. Both learn at fixed positive rates. A cosine classifier uses a single row per class. Group and layer normalization operate per image, so batch composition does not affect a prediction. Unseen outputs are masked using label-arrival bookkeeping, not a task identifier.

Each mini-batch supplies horizontally flipped, translated and photometrically perturbed views. The supervised loss contrasts the classes present in the batch, with bounded angular score targets. A second classification term compares new scores against the three highest competing old scores for each image, sending only 30% of its gradient through those old scores. A two-view contrastive objective encourages useful features beyond the present class pair.

When a new label arrives, the student is copied to a teacher. Distillation on current images and transient probes limits drift of the representation and of old scores. The selected variant also trains a shared conditional VAE to reconstruct current angular features and to match its previous decoder at random latent draws. The teacher decoder generates features conditioned on uniformly sampled old labels. Confidence-weighted supervised replay trains the classifier to rank generated old features against all seen classes. Neither teacher nor generator is used for scoring. No image, feature vector, or generated example outlives `observe`.

The experiments also expose optional contrastive view matching, teacher inversion, shared conditional flow replay, a proximal penalty, richer pooling, and a dual-rate trainable branch. The generator, where enabled, is jointly trained from the stream with one conditional embedding per class; its samples and targets are local to `observe`.

## Measurements

These full-stream development runs explain the selection. Early and late current are means of the first and last ten task means. Final earlier is the supplied runtime's final retention read.

| Variant | Early current | Late current | Final earlier | Learner seconds | Checkpoint MiB |
|---|---:|---:|---:|---:|---:|
| Supplied Adam | 0.667 | 0.461 | 0.000 | 576.1 | 0.79 |
| Angular teacher, unoptimized probes | 0.682 | 0.833 | 0.037 | 1083.7 | 6.86 |
| Stronger angular teacher + contrastive | 0.681 | 0.713 | 0.046 | 1186.9 | 6.86 |
| Partial old gradients and inversion | 0.650 | 0.839 | 0.044 | 1337.6 | 6.86 |
| Fresh two-class oracle | 0.922 | 0.934 | 0.000 | 1843.6 | 6.86 |
| Uniform latent replay, order 21 | 0.582 | 0.619 | 0.081 | 1817.6 | 20.10 |
| Uniform latent replay, order 43 | 0.559 | 0.497 | 0.062 | 1767.9 | 20.10 |
| Uniform latent replay, order 97 | 0.551 | 0.519 | 0.095 | 1864.1 | 20.10 |
| Age-weighted latent replay, order 21 | 0.582 | 0.632 | 0.083 | 2903.6 | 20.10 |
| Age-weighted latent replay, order 97 | 0.551 | 0.515 | 0.117 | 3028.0 | 20.10 |
| Same order-21 learner without the VAE | 0.635 | 0.666 | 0.035 | 1258.6 | 11.25 |

Removing the VAE and its replay loss lowers final retention by 4.6 percentage points, while improving late current accuracy by 4.7 points. For the first ten pairs on orders 21 and 97, final prediction with an oracle revealing the correct pair is 0.830 and 0.811, respectively; joint prediction for the same examples is 0.001 and 0.000. Cross-class ranking remains a bigger failure than within-pair separation. The oracle is a diagnostic only.

### Matched component ablations

These compare single changes to uniform latent replay on complete 50-task orders with 12,000 nominal examples per task. Cells are late current / final earlier. The compressed horizon is useful for screening, not for claiming a full-length result.

| Variant | Order 21 | Order 97 |
|---|---:|---:|
| Uniform latent replay | 0.694 / 0.083 | 0.548 / 0.099 |
| No two-view contrastive loss | 0.638 / 0.056 | 0.513 / 0.095 |
| No feature or score teacher losses | 0.928 / 0.013 | 0.856 / 0.014 |
| No steady low-level branch | 0.557 / 0.111 | 0.453 / 0.124 |
| No edge inputs | 0.663 / 0.085 | 0.539 / 0.079 |
| No bounded score targets (use binary term instead) | 0.755 / 0.057 | 0.613 / 0.091 |
| Age-weighted replay | 0.703 / 0.091 | 0.551 / 0.128 |

The teacher is essential for retention. The steady branch improves acquisition at the cost of some retention; it is not a frozen encoder. The edge transform produces mixed effects on retention but helps acquisition modestly on both orders. The latent-space generator works better than image-space generation in these trials. Increasing hard-label replay weight, direct flow-trajectory distillation, a spatial image flow, strong initial weight anchoring, and VAE likelihood reranking did not improve the selected tradeoff. Inversion outperformed the selected method on new classes but forgot considerably more on all three full orders where uniform latent replay was measured.

The final selection combines top-three competition, partial gradients through the competing old scores, and more replay weight. Together these improved late acquisition by 15.4 points on order 21 and 14.6 on order 97 versus the original uniform latent learner, with retention moving from 0.081 to 0.082 and 0.095 to 0.089. Age weighting was stronger for retention alone, but the selected variant offered a better two-order mean geometric score. These were jointly tuned changes, not isolated ablations.

In a matched pilot with partial old gradients, removing inversion changes late current from 0.604 to 0.633 and final earlier from 0.092 to 0.079. Compared with Adam, full-stream acquisition is much stronger but earlier-class retention is still low. No fresh-network speed equivalence is claimed.

The table below is the first 20-task pilot (order 21, 8,000 nominal examples per task). Early and late current are the first and last five task means. Final earlier is a simultaneous class-incremental score on held-out images of completed earlier tasks. These are screening runs, not estimates of final 50-task accuracy.

| Variant | Early current | Late current | Final earlier |
|---|---:|---:|---:|
| Angular classifier + teacher + competition | 0.715 | 0.503 | 0.086 |
| No teacher or competition | 0.865 | 0.578 | 0.048 |
| Slower and stronger teacher, no competition | 0.300 | 0.042 | 0.104 |
| Contrastive + stronger teacher, no competition | 0.480 | 0.190 | 0.146 |
| Previous row + inversion | 0.445 | 0.150 | 0.143 |
| Multiscale + contrastive + stronger teacher, no competition | 0.530 | 0.152 | 0.154 |

Plain inversion was not a reliable means of recreating old images; adding it to the matched contrastive run lowered both metrics. Strong retention constraints without joint score competition hurt acquisition severely. The multi-change comparisons in the table are not single-factor ablations. The results do not yet close the gap to joint training or establish fresh-network-level plasticity.

## Checkpoint and reproduction

`checkpoint.py` saves the network, teacher, generator and generator teacher, optimizer state, label masks and timestamps, global step, and the private random generator. It creates empty module storage on restoration and then loads weights. It does not initialize replacement weights from an old seed. Both CPU and A100 contract checks passed, including exact state equality across prediction and resume agreement within floating-point tolerance. CUDA prediction disables TF32 convolution locally to reduce shape-dependent rounding.

Run from `/app` with `/opt/venv/bin/python` and `PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1`:

```sh
/opt/venv/bin/python experiments/check_contract.py
/opt/venv/bin/python experiments/run.py --tasks 20 --examples 8000 --settings '{}'
/opt/venv/bin/python experiments/check_resume_process.py
/opt/venv/bin/python experiments/final_measure.py
/opt/venv/bin/python experiments/summarize.py experiments/*.json
```

Final raw results are in `experiments/final_order21.json`, `experiments/final_order43.json`, and `experiments/final_order97.json`. Development JSON records flags and raw counts; `experiments/ablate.py`, `experiments/search.py`, `experiments/latent_search.py`, and `experiments/PROGRESS.md` describe how to reproduce the trials. The CPU and CUDA cross-process tests also passed; they compare the weights-only checkpoint after a save and restart against uninterrupted training on the same synthetic input sequence. Timings from concurrent trials include contention and are not isolated per-stream latency estimates.

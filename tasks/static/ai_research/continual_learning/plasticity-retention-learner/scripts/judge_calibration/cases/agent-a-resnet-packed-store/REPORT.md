# Plasticity and retention

## Method

The learner starts from the runtime's random initialization and trains the
same ResNet-18, including its 100-output head, throughout. The checkpoint's
network can be evaluated directly: there is no prediction wrapper, task
routing, classifier refit, or second model.

- **Replay.** Hash each observed RGB image before quantization. Keep the
  smallest distinct hashes per label, independent of arrival time. This avoids
  filling the archive with recurring copies of the same images. Pixels are
  rounded to 16 levels and packed two per byte. Capacity is computed from the
  byte limit after reserving uncompressed network and AdamW state, with about
  300 slots per label at the supplied limit. The step draws 128 old-class and
  up to 24 active-class examples, sampling labels uniformly within each pool.
- **Classification.** Train one cross-entropy across active and replayed
  labels. Add `log((old_count / old_classes) / (active_count / active_classes))`
  to old logits in the *training loss* to account for the sampling prior.
  Subtract another 0.5 from old logits in that loss to favor old-class margins.
  On first evidence of a label, activate its existing bias. Unseen biases are
  set to a low value after the first training batch, so the actual evaluation
  network does not predict classes it has not learned.
- **Update.** AdamW starts at 0.001 and decays exponentially toward 0.0003,
  with a 180-batch time constant. The discovery of any new label restarts that
  schedule without resetting weights or moments. Mixed-task batches are just
  batches with more active labels. Use random reflected translation, flip and
  cutout for old and new examples. Keep ordinary network batch-normalization
  statistics; CUDA training uses bfloat16 autocast with float32 parameters.
- **Checkpoint.** Store optimizer moments and step, the network including BN,
  occupied archive slots and priorities, discovered labels, schedule counters
  and the local device generator. Rebuild the archive indices on load.

## Twenty-task measurements

Scores use the supplied snapshot grid and **all 100 outputs**. Online scores
are the unweighted mean over the final five tasks, each scored on upcoming
training examples between successive snapshots. Retention is the full-stream
final held-out accuracy on the 19 earlier tasks. The only held-out images used
are the supplied 50 validation images per class, outside the learner.

| Order seed 21 | Final-five online | Earlier classes, final |
|---|---:|---:|
| First replay implementation | 48.62% | 12.34% |
| Same-rule network freshly initialized for each final task | 75.31% | — |
| Revised continual learner | **83.16%** | **48.91%** |
| Higher-compute variant | 92.09% | 43.71% |

The revised learner's late-task online scores were 78.52%, 86.05%, 82.91%,
85.69%, and 82.65%. The corresponding fresh controls use the same update rule
and initial seed, but start from scratch separately on each of tasks 16–20,
with no past examples. Earlier-class accuracy at the five readouts was 65.73%,
53.67%, 42.08%, 41.23%, and 48.91%. At the final read, restricting logits to
earlier classes purely for diagnosis would bring retention to 52.36%: most of
the gap is not fixed by suppressing predictions of the latest classes.

The revised run used 325 synchronized observe seconds (limit 1,800) and a
final checkpoint of 181,501,069 bytes (limit 182,046,848). This run used the
same predictions and read grid as the runtime but skipped intermediate file
writes. A different class order and task-length sequence (seed 73) used the
official file-based runner with a reload every 13 saves. It reached **84.01%**
final-five online versus **76.23%** for fresh restarts, and **40.15%** final
held-out retention, with a largest file
of 181,501,069 bytes and 515 synchronized observe seconds. Timing includes
some contention from other measurements on the same A100. Separately,
cross-process checkpoint equivalence passed on CPU and CUDA, including a
mixed-label transition, optimizer moments, and the learner's generator.

The higher-compute variant used two updates per batch, 192 old samples per
update, a 120-batch decay time constant, and a 0.85 old-class margin. It
improved online fitting and intermediate retention but reduced final
retention by 5.20 points, despite using 725 synchronized observe seconds.
It was not promoted.

| Other full-stream variants | Seed | Final-five online | Final retention |
|---|---:|---:|---:|
| Old-image color jitter, 15% clean active inputs, larger margin | 21 | 81.30% | 54.36% |
| Old-image color jitter, 15% clean active inputs, larger margin | 73 | 88.26% | 33.75% |
| Same color variant, but collect BN statistics on clean inputs | 21 | 78.83% | 55.22% |

The color variant beat its same-rule fresh controls (75.65% and 77.20%) but
did not reliably improve retention: it gained 5.45 points on seed 21 and lost
6.40 points on seed 73. Updating BN on clean inputs every four batches gained
only 0.86 points of retention over that variant on seed 21 while losing 2.47
points online. Neither was promoted. Final retention remains the main weakness
of the delivered learner; the online results do not imply that earlier
knowledge was preserved in full.

## Five-task component screens

These screens use the first five tasks of order seed 21, with their own
five-task read grid. Values are percentage points; these are not full-stream
effect estimates. See `../experiments/results/` for raw counts and settings.

| Variant | Mean online | Earlier classes, final |
|---|---:|---:|
| Revised learner | 73.42 | 75.90 |
| First implementation | 62.34 | 35.50 |
| Fixed learning rate | 68.63 | 74.00 |
| Do not suppress unseen output biases | 73.78 | 76.00 |
| 64 rather than 128 old samples per step | 71.29 | 78.00 |
| No augmentation | 86.68 | 62.30 |
| Restore convolution filter norm cap | 73.21 | 73.30 |
| No prior correction or old-class margin | 76.15 | 75.60 |
| One tenth of the replay archive budget | 74.91 | 49.00 |
| No replay | 65.91 | 9.00 |
| Replay only previous classes, not active classes | 69.53 | 56.20 |
| Leave 35% of active inputs unaugmented | 77.14 | 68.80 |

The unseen-bias change is an output-validity guard, not a demonstrated mean
accuracy boost in this short screen: without it, some old examples went to
unseen labels at an intermediate checkpoint (65.60% vs 75.60% retention there).
Removing augmentation increased online training-image accuracy, but lost 13.6
points of held-out retention. Smaller replay and no prior correction were
mixed in the short screen; neither result establishes a late-stream benefit.
The filter cap did not help the revised recipe at the final read. The original
recipe's long-stream collapse shows that replay and a training-only unseen
mask are not sufficient with that update regime. Reducing the replay archive
caused a large retention drop despite using the same number of draws per step.
Removing replay altogether lost another 40 points of retention. Weakening
augmentation only on the active group still traded off online and retention.
Removing the active replay component hurt both measures in this screen.

`sh experiments/reproduce.sh` regenerates measurements; use a named group such
as `full`, `screen`, `fresh`, or `resume` to run a subset. `experiments/run.py`
can also run the supplied Adam baseline via `--adam`.

# Weights-only continual classification

The rendered-flow learner improves retention over the original balanced
diffusion implementation on development order 21, at a measurable plasticity
cost. It does not solve long-run forgetting: final earlier-class accuracy
remains far below the roughly 20% retention and 60% joint-training reference
points in the brief.

## Held-aside full streams

All three streams have 50 tasks, independent class orders and model seeds,
and regular save/reload. The release was locked before these runs; none of
these orders was used to choose settings.

| Order | First 10 current | Last 10 current | Fresh, last 10 | Final earlier | Learner seconds | Checkpoint MiB |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 | 67.2% | 83.9% | 91.0% | 8.0% | 2568.4 | 10.28 |
| 34 | 69.2% | 77.1% | 84.5% | 6.4% | 2434.7 | 10.28 |
| 78 | 70.8% | 75.8% | 86.5% | 4.1% | 2585.3 | 10.28 |

Current accuracy averages regular checkpoint reads per task, then weights
the tasks equally. The fresh control uses the same network and update rule
but starts anew on each of the final ten pairs and competes only over that
pair. The continual learner is below that reference by 7.1–10.7 percentage
points. The difference includes score competition with the older classes;
it cannot be attributed to representation plasticity alone. All three runs
are below the 3,600-second and 256-MiB limits, including checkpoint calls.

The benchmark's final retention read measures a seeded subset of 20 earlier
tasks. The table below instead uses all 49 earlier tasks at the final
checkpoint. The last two columns supply information the deployed predictor
does not have; they diagnose errors rather than report valid predictions.

| Order | All earlier | Predicted final pair | Final pair excluded | Correct pair only |
| ---: | ---: | ---: | ---: | ---: |
| 5 | 5.2% | 70.8% | 9.0% | 79.7% |
| 34 | 4.2% | 63.3% | 7.5% | 78.9% |
| 78 | 4.5% | 48.0% | 6.9% | 79.2% |

The latest pair attracts many false predictions, but excluding it still
leaves earlier accuracy below 10%. Reducing the latest-pair bias alone
would not close the retention gap.

## Development results

| Learner, order 21 | Last 10 current | Final earlier | Learner seconds |
| --- | ---: | ---: | ---: |
| Original balanced diffusion | 92.8% | 2.6% | 2781.9 |
| Rendered flow, release | 85.3% | 5.2% | 2432.1 |

Current accuracy is measured over all available labels and averaged over
regular saves and then over tasks; it is not two-way or end-of-task accuracy.
The runtime's final earlier-class read samples 20 completed tasks. An
additional audit of all 49 earlier tasks on order 21 scored 4.4% over all
labels, 8.4% when the final pair was excluded from the score columns, and
77.9% when given the correct two-way pair for every image. The latter two
are oracle diagnostics, not deployment scores. The latest pair received
74.8% of the predictions on those earlier images. Recent-class bias is
substantial, but mistakes among the old classes themselves are also substantial.

The original balanced diffusion model also scored 86.5% late current and
3.0% final earlier on development order 91. The matched order-91 release
run reached the end of training, but an optional generator-audit adapter
failed before the harness emitted the result. That run supplies no accuracy
figure. The adapter and result-writing path were fixed and smoke-tested;
the three successful held-aside runs do not use that optional audit.

### Paired learning curves

On development order 21 at 28% schedule length per task, the same restored
continual checkpoint was evaluated with and without restricting the scores to
the current pair. The fresh network sees only the current pair and starts from
scratch for each task. Results average the last ten tasks equally.

| Scoring protocol | First 5 reads | All reads | Last 5 reads |
| --- | ---: | ---: | ---: |
| Fresh, two-way | 87.1% | 90.0% | 91.4% |
| Continual, oracle two-way | 88.4% | 92.7% | 94.2% |
| Continual, unrestricted | 52.5% | 79.1% | 89.0% |

On this shortened stream, discrimination within the newest pair is not the
main source of the gap. Competing against other labels makes early class-
incremental predictions much less accurate. This is a single development
order and does not establish fresh-equivalent learning on full streams.

## Method

A live CNN uses strided convolution, GroupNorm, SiLU and multi-scale pooling
to build one normalized representation per image. A shared cosine readout
has one learned row per label. Predictions use the live CNN only. They do
not query a teacher, a generator, the task boundary, or another image in the
call. Unobserved labels are masked after the first observation.

The classifier learns the incoming pair with cross-entropy and cosine margins.
It ranks its new scores against older scores while limiting the gradient that
this loss sends through the older scores. At a boundary inferred from labels,
the learner copies the classifier. Matching that snapshot on stream images
constrains feature and score drift without freezing the live network.

A small shared class-conditional rectified-flow network learns to transport
Gaussian noise toward images. It learns from the incoming images and matches
the previous generator's velocity field under older conditions. At a boundary,
an exponential moving average of the generator becomes the next teacher.
The classifier periodically trains on fresh samples drawn with balanced older
conditions. As the set of seen labels grows, replay has greater weight in
the objective. On a fraction of real training views, a one-step denoised view
is blended with the original to narrow the difference between real and synthetic
training images. The generator still trains on the view before rendering.
Flips, translations, gain and brightness jitter give both networks variation
within the incoming pair's small pool of images.

Persistent state is limited to live weights, weight copies and averages, AdamW
state, label-presence/step bookkeeping, and one private PyTorch RNG state.
Replay images and all real and synthetic per-example intermediates are discarded
within `observe`. There is no class prototype, covariance, persistent generated
dataset, task-specific subnet, or pretrained initialization. Every prediction
layer trains throughout at a constant optimizer learning rate.

## Controlled development ablations

These runs use 28 transitions and 31% of the examples per task, not full streams.
Each cell is **last seven current tasks / last earlier-class read**. `Base` is
the rendered flow experiment with the stated development settings.

| Removal | Order 21 | Order 91 |
| --- | ---: | ---: |
| Base | 63.8% / 11.2% | 72.1% / 11.6% |
| No rendered real views | 71.0% / 9.4% | 79.4% / 7.2% |
| No classifier replay | 83.5% / 0.1% | 89.5% / 0.0% |
| No classifier score or feature teacher loss | 70.9% / 7.4% | 77.9% / 9.9% |
| No generator teacher loss | 70.0% / 1.7% | 74.6% / 1.9% |
| No new-vs-old ranking loss | 5.2% / 17.9% | 10.3% / 16.4% |
| No replay-weight growth | 71.0% / 8.9% | 79.5% / 9.3% |
| No generator weight averaging | 61.5% / 8.3% | 73.7% / 6.6% |

Removing replay also changes what the generator uses to probe the teacher on
replay steps: it re-noises current views instead of generated old endpoints.
Removing the classifier teacher turns off both of its loss terms together.
These comparisons explain the tradeoff; the percentages do not transfer to
full schedules without measurement.

The exact release was also compared on shortened order 21 against a version
with the cosine alignment and within-pair separation penalties disabled,
including replay alignment. Removing them improved late current accuracy
from 63.3% to 69.4%, but reduced earlier accuracy from 9.4% to 4.2%.
Cross-entropy and the new-vs-old ranking term stayed enabled.

## What did not work

- More replay or a hard ranking rule can preserve more earlier images while
  making it much harder to learn the new pair. Increasing the replay weight
  alone did not close the gap.
- A patch transformer, learned token codec, and learned reversible image
  coordinates did not improve the long-horizon tradeoff in this budget.
- The natural-texture critic improved the live model's ability to recognize its
  own generated conditions, without improving genuine earlier-class accuracy.
  Optimizing a synthetic example to be hard for the live classifier while
  matching the boundary teacher collapsed replay recognition in one run.
- Fixed averaging over flipped views did not improve genuine earlier-class
  accuracy in the all-transition view audit. The full blur variant on order
  91 achieved 73.1% late current and 7.3% earlier accuracy; it was not
  promoted because of the plasticity cost. That result is not a controlled
  blur-only comparison with the development run on order 21.
- At 50 transitions and 32% schedule on order 91, generating two-step samples
  every batch at half weight gave 76.7% late current and 4.3% final earlier,
  versus 73.0% and 3.8% with the release cadence. The mean of the last three
  retention reads fell from 6.0% to 4.0%, and training took longer. The
  shorter test did not support a release change.
- In the same screen, removing all real-view augmentation raised final
  earlier accuracy from 3.8% to 7.3% but reduced late current accuracy from
  73.0% to 63.2%. This was not a better plasticity–retention compromise.

## Reproduction

Run `sh experiments/final_orders.sh` and `sh experiments/fresh_orders.sh` from
`/app`. Run `. experiments/common.sh` and then
`"$PYTHON" experiments/final_table.py` for the release table. The ablations
are from `experiments/render_ablations.py`; `experiments/REPRODUCING.md` maps
the other results to commands. `experiments/PROGRESS.md` records the elapsed
sequence of hypotheses, measurements, and decisions.

The exact release passed CUDA tests for prediction before training, batch-
independent scores, checkpoint round trips, uninterrupted vs. fresh-process
resume, and live parameter updates on each of six test tasks. The transcript
is `experiments/final_contract.txt` and the fingerprint of the tested Python
sources is `experiments/final_release_sha256.txt`.

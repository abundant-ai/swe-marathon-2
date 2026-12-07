# Continual angular classification

The learner learns one output row per class by SGD in a shared, stationary
image representation. Prediction ranks all classes seen so far at once. It
does not use a task ID, a recency bonus, or any prediction-batch statistic.

## Method

- **Stationary representation:** seed-initialized convolutional banks and
  per-image color, contour, and texture features at several spatial scales.
  Centering each descriptor block within the image removes a common offset;
  a separate shared wavelet branch adds local orientation energy. Seeded
  projections keep the readout small. Frozen features prevent representation
  drift, but cannot learn new semantic features.
- **Nonlinear expansion:** random cosine features at several bandwidths add
  nonlinear interactions without fitting a drifting shared encoder. The base
  representation is retained alongside the expansion.
- **Common score scale:** normalized descriptors and class rows give cosine
  scores. A bounded-scale positive term trains new rows, and a pairwise margin
  trains them against the other labels actually present. A second margin
  compares the true class with the most competitive earlier rows. Its
  gradients are asymmetric: a stronger signal raises the new true score,
  while a smaller signal lowers an earlier score on a verified negative,
  with a penalty toward its last supervised weights. The loss handles mixed-
  task and single-label batches without knowing task boundaries.
- **Bounded intercept:** a gradient-trained intercept is the last coordinate
  of the ordinary classifier row. Bounding its contribution to ±0.24 keeps
  the angular comparison meaningful. It is not a post-training correction or
  a statistic computed from predicted outputs.
- **No augmentation by default:** reflected translations and mirrors were
  tested, but reduced accuracy in matched screens. The opt-in augmentation
  path uses a checkpointed private generator and never saves augmented views.
- **Checkpoint:** the only learned state is the readout and its weight anchor.
  Ordinary SGD has no momentum buffers. A seen-label mask, initial seed, and
  augmentation RNG state complete the checkpoint. Frozen parameters are
  reconstructed exactly from the seed. No images, features, predictions,
  class statistics, or example-level gradients survive an `observe` call.

## Screening results

50 tasks, order seed 21, 6,400 nominal observations/task. `Late` is mean
current-task accuracy on the last ten tasks; `Earlier` is the final retention
read, not joint training accuracy. These are fractions, not percentages.

| Setting | Mean current | Late | Earlier |
|---|---:|---:|---:|
| Initial fixed descriptor, unnormalized logits | .188 | .033 | .031 |
| Initial, no old-class negatives | .050 | .012 | .027 |
| Initial, no augmentation | .192 | .035 | .031 |
| Rich fixed descriptor, unnormalized logits | .174 | .034 | .040 |
| Rich fixed descriptor, plus random Fourier expansion | .179 | .047 | .051 |
| Centered angular scores, absolute negative margin | .135 | .067 | .072 |
| Centered angular scores, pairwise margin | .257 | .139 | .112 |
| Add anchored all-seen ranking | .384 | .254 | .162 |
| Stronger all-seen ranking and old negatives | .381 | .245 | .136 |
| Uncentered angular scores, aggressive old negatives | .773 | .797 | .015 |

The last row makes the tradeoff explicit: high current accuracy alone did not
mean the learner recognized old classes. Random Fourier expansion helped only
slightly on the unnormalized baseline. Translation/mirroring did not improve
that initial baseline in the short screen. The comparisons that change both
the features and the objective are not single-factor ablations.

The optional stationary wavelet branch improved mean current and final
retention on orders 21 (`.410/.170` versus `.384/.162`) and 53 (`.406/.145`
versus `.377/.135`) at this short budget. Orientation-resolved second-order
scattering on 53 gave `.409/.144` but worsened late current accuracy from
`.229` to `.217`. At 3,200 observations/task on order 187, removing descriptor
centering reduced final retention from `.167` to `.129`; removing training
augmentation instead raised it to `.189`. Order 53 at 6,400 showed a smaller
augmentation-free improvement (`.146` vs `.135` earlier).

The learned intercept increased late current from `.254/.229/.246` to
`.305/.291/.311` on orders 21/53/109. Final earlier changed from
`.162/.135/.188` to `.168/.145/.188`. The deployed combination adds the wavelet
branch and disables augmentation. At 6,400 observations/task on orders
53/109/187 it scored `.317/.337/.341` late and `.156/.211/.199` earlier.

On order 53 at the same short budget, anchored ranking reached .377 mean
current / .229 late / .135 earlier. Removing old-row negative updates gave
.276 / .163 / .130. Increasing the anchor coefficient from 0.6 to 2.0 gave
.316 / .189 / .132. These are single-factor changes to the ranking learner.

A joint linear probe of the centered stationary representation reached .294
in a separate diagnostic. It saw a shuffled mix of the same supplied training
pools; neither this probe nor its data are used by the learner. The gap to
the stated .60 joint-training reference suggests that preventing forgetting
in the head cannot by itself close the representation gap.

## What did not work

Conditional rectified-flow feature replay increased retention slightly on a
12-task, 12,800-observation/task screen, but harmed current accuracy. The
matched frozen descriptor baseline achieved .415 current/.174 earlier; replay
achieved .174/.193, and lower replay weight .333/.185. This did not justify
deploying a generator and its optimizer/teacher state.

Against a matched 12-task anchored ranking control, image diffusion replay
also failed to improve the balance (`.690/.292` versus `.689/.306`). Direct
classifier feature inversion was cheaper, but its largest current gain came
with slightly lower retention (`.403/.160` versus `.384/.162` on 50 short
tasks). The learned masked-prediction branch and the initial supervised
distilled branches caused more interference than the stationary descriptors.

## Full-stream results

### Final deployed defaults

The last three full-length streams used the exact package defaults, the
official runtime, and reload every 100 saves. Fractional accuracies:

| Class order | Mean current | Last ten current | Final earlier | Final all-class | Learner seconds |
|---|---:|---:|---:|---:|---:|
| 67 | .725 | .563 | .189 | .184 | 548 |
| 173 | .716 | .538 | .168 | .181 | 517 |
| 317 | .712 | .539 | .149 | .192 | 524 |
| Mean | .718 | .547 | .169 | .186 | 530 |

The largest saved file was 1,539,933 bytes. Results are in
`experiments/final-order-*.json`; regenerate with
`bench.py --order SEED --reload 100 --end-diagnostics`.

On those same orders, reducing wavelet weight to 0.65 gave late
`.554/.522/.520` and final earlier `.182/.165/.150`. See
`experiments/final-wavelet-ablation-*.json`.

Matched acquisition curves for the last class pair were `.778/.931/.806`
for the deployed learner in the oracle two-class diagnostic, versus
`.814/.940/.848` for a fresh copy. The same continual predictions scored
`.389/.531/.289` when the evaluator ranked all seen classes. Raw curves are
in `experiments/final-curve-*.json`, generated by `plasticity_curve.py` with
the same order seeds. This does not demonstrate parity with fresh learning.

### Ranking and representation controls

The retuned ranking configuration with wavelet weight 0.65 finished the official 50-task stream on three
class orders with restart every 100 saves. All predictions used all seen
classes. The final earlier read samples earlier tasks as specified by the
runtime; the all-class column uses every supplied validation image at the
final checkpoint.

| Class order | Mean current | Last ten current | Final earlier | Final all-class | Learner seconds |
|---|---:|---:|---:|---:|---:|
| 21 | .692 | .535 | .188 | .190 | 515 |
| 53 | .692 | .544 | .165 | .179 | 529 |
| 187 | .711 | .541 | .182 | .176 | 546 |

The largest measured checkpoint was about 1.54 MB. Before the final ranking
retune, the kernel variant reached `.532/.537/.543` late and `.183/.153/.183`
earlier on orders 21/53/187. Its full-stream controls without the kernel
expansion gave `.520/.525/.532` late current and `.180/.151/.177` final
earlier on the same orders (`combined-full-*.json`). Timings across these
variants were taken under different GPU-sharing loads, not a speed ablation.
The learner does not meet fresh-network parity or the stated .60 joint-training
reference. An adaptive CNN could raise late accuracy further, but hurt old
accuracy: the bounded plastic branch reached .700 late and .090 earlier on
short order 53, and a separately trained residual gave .545/.132.

In the matched final-pair learning curves (`experiments/plasticity_curve.py`),
the retuned continual learner averaged `.764/.872/.787` when evaluated against
the final pair only on orders 71/157/283, versus fresh `.831/.883/.821`.
Against all seen classes on the same images and reads it averaged
`.540/.397/.273`. This diagnostic separates part of the learning-speed gap
from the much larger cross-task discrimination gap; the actual learner never
gets the pair hint. The earlier untuned acquisition curves on orders
21/53/187 are also in the experiment folder.

On three additional held-out orders, 71/157/283, the retuned configuration
averaged `.519` late / `.175` earlier, compared to `.518/.166` before the
retune. Larger offsets and weaker local ranking improved retention in
screening but could reduce late accuracy; a moderate increase in the
older-row ranking gradient recovered the late accuracy at full length.

Reproduce those results with `bench.py --order SEED --reload 100 --end-diagnostics
--options '{"wavelet_weight":0.65}'`. The
retuned results are in `more-past-full-*.json` and
`extended-validation-balanced-more-past-*.json`. The earlier
`kernel-full-*.json` used the equivalent research module
`experiments.kernel_expansion` before the ranking retune.

The working default increases wavelet weight from 0.65 to 0.92. Across six
full streams (31/113/239 and 71/157/283), this raised late acquisition on every
order. Final earlier accuracy changed by roughly +0.001 on average, with
mixed effects by order. Results are in `late-sweep-stronger-wavelet-*.json`
and `strong-wavelet-full-*.json`.

### Full-stream controls

Three 50-task full-length runs of the local-only angular control completed
using the official runtime, with reload every 100 saves. The all-seen ranked
variants are separate comparisons. These timings are for GPU-sharing runs.

| Class order seed | Mean current | Last ten current | Final earlier | Learner seconds |
|---|---:|---:|---:|---:|
| 21 | .275 | .142 | .131 | 1,250 |
| 53 | .251 | .123 | .124 | 1,340 |
| 187 | .294 | .162 | .126 | 1,444 |

The largest control checkpoint was 617,117 bytes. To regenerate these
controls, run `bench.py --order SEED --reload 100 --options
'{"rule":{"global_rank":0,"past_rank":0},"wavelet_weight":0,"offset_limit":0,"kernel_weight":0,"augmentation":true}'`.

## Reproduction

Use the installed Python environment and run from `/app`. The underlying runs
use `plasticity_retention_runtime.run_stream`; all measured predictions come
from restored checkpoints. Raw JSON, experiment modules, and the timing log
are in `/app/experiments`. Each `bench.py` result records its arguments.

```sh
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
/opt/venv/bin/python experiments/bench.py --examples 6400 --reload 80
/opt/venv/bin/python experiments/check_contract.py
/opt/venv/bin/python experiments/joint_probe.py --center
```

For the initial baseline use `--module experiments.baseline`. The flow runs
use `--module experiments.feature_replay --tasks 12 --examples 12800`; the
lower replay variant adds `--options '{"replay":0.25,"every":3}'`.

The CPU and CUDA contract checks restored exactly the same subsequent weights
and scores as uninterrupted execution for mixed-task and variable-size
batches. The largest singleton-versus-batch rounding difference was `9.8e-6`
on CUDA before kernel expansion (`1.5e-5` afterward); calling `predict` left
serialized state unchanged. A fresh angular-only learner
trained only on the last task of order 21 averaged .802 over its reads and
ended at .820. This is a two-class control, not an all-class result or evidence
that the continual learner matches fresh performance.

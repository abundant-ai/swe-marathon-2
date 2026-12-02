# Continual plasticity: class-incremental CIFAR-100

Author notes. Nothing in this file ships to the solver or enters a bundle.

## Status

Implemented and checked on a CPU with synthetic images, as of 2026-12-02.
Nothing has run on a GPU, on real CIFAR-100, in a built image, or under Harbor.

| Part | State |
| --- | --- |
| [instruction.md](instruction.md) | Written for the quick version: 2 hours, 3 epochs per increment. The Goal quotes no reference accuracies because no real reference run exists. |
| Training harness, [environment/resources/incremental_cifar](environment/resources/incremental_cifar), and its [guide](environment/resources/README.md) | Built. Checked on CPU with synthetic data. Never run on CIFAR-100 or a GPU. |
| Supplied systems (`base`, `retrained`, `head_resetting`, `shrink_and_perturb`, `continual_backprop`) | Built from the authors' code. Continual backpropagation matches the authors' implementation bit for bit on a CPU side-by-side run. Accuracy unmeasured. |
| Grader, [tests/](tests) | Built. 60 test functions on CPU, including runs under the real privilege drop and namespaces. Untested with a GPU or the NVIDIA runtime. |
| Reference solution, [solution/](solution) | Built: the paper's continual backpropagation as `/app/learner`. Passes the real grader entry point on a reduced synthetic problem. Accuracy on CIFAR-100 unmeasured. |
| Scripts, [scripts/](scripts/README.md) | Built: data split, reference runs and calibration, packager. Exercised on synthetic data and dry runs only. |
| `tests/private/` (split data, evaluation seeds, pass-system runs, `config.json`) | Does not exist. Needs the dataset download and about 3 to 4 GPU-hours. |
| `environment/resources/reference_runs/` | Does not exist. The instruction promises it. |
| Run time, base time, time limit, `A_pass`, `pass_margin` | Unmeasured. Every number for them in this file is an estimate and is marked so. |
| Whether loss of plasticity appears at 3 epochs per increment | Unmeasured, and doubtful. See [Main risk](#main-risk-of-the-quick-version). |
| Image builds, `harbor check`, task ratings, Oddish preflight, a solver trial | Not run. |
| `task.toml` | Written. `authors = []` is a TODO. Several resource values are marked GUESS. Not validated by Harbor. |

## Pitch

Train one fixed ResNet-18 through the 20 increments of the paper's
class-incremental CIFAR-100 experiment and reach the highest test accuracy over
increments 9 to 20. The solver changes only the learning algorithm. The paper's
own method, continual backpropagation, is the reference solution and the pass
mark.

## Source and setting

Dohare, Hernandez-Garcia, Lan, Rahman, Mahmood and Sutton, "Loss of plasticity
in deep continual learning", Nature 632, 768–774 (2024), CC BY 4.0. Code:
<https://github.com/shibhansh/loss-of-plasticity> (MIT, read at commit
`3138c55`). The setting was read from the paper's Methods section and from
`lop/incremental_cifar` in the code.

| Item | Setting in this task |
| --- | --- |
| Sequence | 5 classes at the start and 5 more per increment, 20 increments. Seeded random class order. Every increment trains on all classes seen so far. |
| Length | **3 epochs per increment; the paper trains 200.** A run is 60 epochs and 15,750 steps. |
| Split | Per class: 450 training and 50 validation images from the training file. |
| Network | ResNet-18 with batch norm, 3×3 first convolution with stride 1, no first max-pool, biased convolutions, 100 outputs masked to the seen classes. 11,224,932 parameters, 142 state-dict entries, 17 recorded hidden features. |
| Stream | Shuffled mini-batches of 90; flip with p = 0.5; 32×32 crop after 4-pixel reflect padding; rotation of 0 to 15 degrees with nearest-pixel sampling. |
| `base` | SGD, momentum 0.9, weight decay 5e-4 on all parameters, cross-entropy, early stopping on validation accuracy. |
| Step size | 0.1 at the start of every increment, × 0.2 at each drop. See below. |
| Other supplied systems | `retrained` (every layer re-initialised at each increment), `head_resetting`, `shrink_and_perturb` (noise 1e-5), `continual_backprop` (replacement rate 1e-5, maturity threshold 1,000 steps, decay 0.99). Paper hyperparameters, unchanged by owner decision. |

The length is one setting: `ProblemSpec.epochs_per_increment = 3` in
[spec.py](environment/resources/incremental_cifar/spec.py) (`TASK_SPEC`). The
`run` command, `make_reference_runs.py`, the packager (through
`RELEASE_EPOCHS_PER_INCREMENT`) and the grader (`spec: {}` in the private
configuration) all read that default. `PAPER_SPEC` and
`--epochs-per-increment 200` keep the paper's length reachable.

**Step-size schedule.** The paper drops the step size at 30%, 60% and 80% of
an increment. A drop at fraction `f` of `E` epochs takes effect at epoch
`ceil(f × E)`, counting from 0, and a drop at epoch `E` or later is not
reached. At 200 epochs that gives epochs 60, 120 and 160, as in the paper. At
3 epochs it gives 0.1, 0.02 and 0.004, and the last drop to 0.0008 never
happens. The code is `step_size_at` in
[baselines/sgd.py](environment/resources/incremental_cifar/baselines/sgd.py).
Every supplied system uses it, and so does the reference solution, which is
built from the supplied system. Load Balancing carries its own copy of the
same rule in `learner/schedule.py`.

What the paper reports at 200 epochs (Fig. 2b over 30 runs; Extended Data
Fig. 1a over 15): `base` is ahead of `retrained` until about 40 classes and
ends about 5 points behind; Shrink and Perturb ends about 1.5 behind; head
resetting about 2.4 behind; continual backpropagation ends level. These were
read off the supplied PDF and the plots in the authors' repository on
2026-12-02, so they are approximate. The 76.13% figure for continual
backpropagation at 100 classes was seen only in a search snippet (nature.com
was blocked) and is unverified. None of this predicts what happens with
3-epoch increments.

### Differences from the original setting

| Difference | Reason | Effect |
| --- | --- | --- |
| 3 epochs per increment, not 200 | Owner decision: the agent budget is 2 hours. | Unmeasured and possibly large. See [Main risk](#main-risk-of-the-quick-version). |
| Test accuracy is measured once per increment, on clean test images, with the weights the learner leaves after early stopping. The authors' released code augments the test images at every evaluation and plots the maximum over the increment's per-epoch test accuracies. | The paper's text says augmentation applies to training images only. Taking a maximum over epochs selects on the test set. | Absolute accuracies and gaps can differ from the paper's figures, so paper numbers cannot serve as pass marks. Reference values must come from this harness. |
| The solver's image holds 50 test images per class; the other 50 per class are withheld for grading. | CIFAR-100's test set is public. A learner tuned on, or carrying data from, the images it is graded on would be rewarded for that. | Each accuracy rests on half as many images. A split secret decides the halves (see [scripts/README.md](scripts/README.md)). |
| Rotation uses nearest-pixel sampling inside a batched augmentation written for the harness. | The authors use a CPU loader from `mlproj_manager`; torchvision's rotation defaults to nearest. An earlier draft used bilinear and was changed to match. | Same distribution of flips, crops and rotations. |
| Two processes: a session holds the images and measures accuracy; the learner runs in a separate process and receives one augmented mini-batch at a time. | In a single process the learner could read every class's training images, the validation images and the test images. | A state-dict copy at each `validate()` and at the end of each increment: about 0.35 s for the 45 MB state, measured once on a loaded CPU machine and not on a GPU. The step-size schedule and early stopping now belong to the learner. |
| Class order, stream and learner seed come from separate generators keyed by the run's seed. | Two learners with one seed see identical mini-batches. | Class orders differ from the authors' for the same seed number. |
| The network has a fixed 100-output layer with masked logits. | This follows the authors' code. The paper's text says five output units are added per increment. | None on the function computed. |
| Unit replacement clamps the count to the number of mature units. | The authors' `topk` would raise in that case. | None at the paper's rates. |

Kept as in the authors' code, quirks included, so that the supplied systems
are theirs:

- Continual backpropagation's running feature magnitude accumulates without
  decay, and shortcut convolutions are not replaced.
- The optimiser's momentum survives network and head resets.
- `retrained` re-initialises weights and biases only. Batch-norm running
  statistics carry over from the previous increment.
- The early-stopping restore reloads the state dict only. Continual
  backpropagation's ages and utilities are not rolled back.
- Output units of unseen classes receive weight decay and Shrink-and-Perturb
  noise from the first step.

## Main risk of the quick version

Nothing in this section is measured. It rests on arithmetic and on reasoning
from the paper, and it must be checked on a GPU before release.

- At 3 epochs per increment, loss of plasticity is probably weak, absent or
  reversed. In the paper the warm-started network falls behind a retrained one
  only after many 200-epoch increments. Here a network retrained from scratch
  gets 3 epochs on up to 100 classes and is likely far worse than a
  warm-started one, the opposite of the paper's result.
- Continual backpropagation is nearly inactive at this length. A unit is
  protected for its first 1,000 steps, which is more than the first four
  increments together (750 steps). After that, a rate of 1e-5 per unit and
  step replaces at most about 75 of the 512 units of a wide layer in the
  remaining 15,000 steps (512 × 1e-5 × 15,000 ≈ 77). Shrink and Perturb's
  noise of 1e-5 was also chosen for 200-epoch increments.
- Consequence: the task may measure "learn class-incremental CIFAR-100 fast"
  and not plasticity, and the pass mark may be about equal to `base`.

Check before release: `base`, `retrained` and `continual_backprop` on 3 seeds
each on the pinned GPU type, 9 runs, about 1 GPU-hour (estimate). The task as
titled needs `base` to fall behind `retrained` late and `continual_backprop`
to recover part of the gap. If the effect is absent, the fallbacks are a
longer increment with a longer agent budget, or one of the paper's faster
benchmarks.

## Owner decisions, in order

All were made on 2026-12-02. The order is reconstructed from the review and
build reports of that day.

| # | Decision | Reason given or recorded | Still in force |
| --- | --- | --- | --- |
| 1 | CIFAR-100 first; the paper's other benchmarks may follow as later steps. | Start with one experiment. | Yes. No files exist for other steps. |
| 2 | The agent changes the learning algorithm and nothing else. Network, data, schedule and measurement are fixed. | As in the paper, systems differ only in the algorithm. | Yes. |
| 3 | One network. No teacher, helper, copy run beside it, or ensemble. | The first draft allowed auxiliary networks during training, which admitted distillation from a fresh network. | Yes (rule 1). |
| 4 | Reward as a margin over the best supplied system: `clip((L − L_best) / 1.5, 0, 1)` with records and report terms. | Resubmitting a supplied system should earn nothing. | No. Replaced by 5, then 6. |
| 5 | A piecewise reward with floor and midpoint anchors. | Give partial credit below the best system. | No. Half-built, then removed. |
| 6 | Reward is the raw late accuracy, `A_sub / 100`. No submission scores 0. | Simple, and needs no reference run to scale it. | Yes. |
| 7 | Use an existing method as the reference solution; do not build one. Continual backpropagation is the reference solution and sets the pass mark. | The search for a published stronger method found Load Balancing (arXiv 2611.32691), which releases no code. | Yes. |
| 8 | Load Balancing stays as an author-only note in `scripts/reference_methods/load_balancing/`. | Re-implemented from the paper's text because no code exists. At 200 epochs its paper reports it above continual backpropagation. | Yes. Unmeasured here, never bundled, and not conforming to rule 1 as written. |
| 9 | For a short time: a free training-time forward pass, with clauses on second paths, targets from stored copies, mixing of activations, batch statistics, auxiliary heads and sub-batching. | It would have let Load Balancing conform as written. | No. Withdrawn by 11: the clauses made the instruction long and hard to enforce. |
| 10 | Do not re-initialise the whole network when classes arrive. | At 200 epochs `retrained` is level with continual backpropagation, so it would reach the pass mark with no work. | Yes (rule 4). At 3 epochs retraining is probably a weak strategy, so the rule closes little; the owner kept it anyway. |
| 11 | "Start with a simple and clear task, just following the setting of the Nature paper." Fixed forward pass, a short list of plain rules, and the learner package as the only deliverable. | Clarity. | Yes. |
| 12 | Records dropped: no required `REPORT.md`, `/app/dev/PROGRESS.md`, three-seed result files or `summary.json`. No judge. | Follows from 11. The earlier attack runs also showed the records could be filled with copied content. | Yes. `artifacts = ["/app/learner"]`. |
| 13 | Quick version: agent budget 2 hours, 3 epochs per increment. An interrupted earlier pass used 20 epochs and a 1-day budget; the first instruction used the paper's 200 epochs and 5 days. | "We need a much quicker version, limiting the agent budget to 2 hours." | Yes. Supplied systems keep the paper's hyperparameters. One GPU for the agent and the grader. |
| 14 | Softer time limit: the instruction states 1.5 × `base`; the grader fails a seed only above 1.5 × `base` × 1.10. | Run-to-run and machine-to-machine variation. Replaces an earlier 1.05 and a fixed +600 s allowance. | Yes. |
| 15 | A failed seed costs only that seed. | One crash should not erase the other seeds' evidence. | Yes. |

Decision 13 conflicts with the workload target in
[resources/requirement.md](../../../../resources/requirement.md) (at least five
days of agent execution). The owner set the 2-hour budget explicitly; see
[Workload](#workload).

## Action space

| Fixed by the harness | Free for the solver | Forbidden by the instruction |
| --- | --- | --- |
| The ResNet-18 as built and initialised from the seed, and its forward pass | Optimiser and step-size schedule | Hooks; added, replaced or wrapped modules; a changed `forward` (rule 1) |
| Class order, increments, split, 3 epochs, batch 90, augmentation | Loss and regularisers | Any other model: teacher, helper, copy run beside the network, ensemble (rule 1) |
| One mini-batch per `train_step`, delivered once | Noise on weights or gradients | Transforming or mixing a mini-batch further; keeping images or labels (rule 2) |
| Accuracy measured by the session from the handed-over state dict | Re-initialisation of units or layers | Pretrained weights, other data, shipped statistics derived from them (rule 3) |
| Time accounting by per-increment `seconds` | Use of validation accuracy; which weights the network holds at the end of an increment | Re-initialising the whole network when classes arrive (rule 4) |
| Package format and size | Several gradient steps on a mini-batch within its call; stored copies or averages of the network's own weights | More than 1.5 × `base` in summed `seconds` (rule 5) |
| | Numerics: mixed precision, `torch.compile` of the network as built, memory format, cuDNN settings, train or eval mode, batch-norm momentum | Reading files outside the package; writing to fixed paths; package over the limits |

## Task design dimensions

Assessed after implementation and before any trial. `harbor check` has not
run, so no rating exists and `task.toml` holds no `task_rating` metadata.

### Novelty

- Adds: a research task on a named result with the network and data fixed, so
  only the learning algorithm can differ, scored on class orders and test
  images the solver never sees.
- Closest public tasks, from the pages opened on 2026-12-02:
  - FrontierSWE `optimizer-design`
    (<https://github.com/Proximal-Labs/frontier-swe/tree/main/tasks>), closest
    by structure: write one optimiser for a frozen training loop, with hidden
    workloads. It measures steps to a target loss on stationary training. It
    has no class stream and no paper result as reference.
  - ResearchGym `cl` (<https://arxiv.org/html/2602.15112v2>), closest by topic:
    class-incremental CIFAR-100 with a pretrained ViT. Its problem is
    forgetting, not plasticity, and its seeds are fixed and public.
  - RE-Bench (<https://github.com/METR/RE-Bench>), AIRS-Bench
    (<https://arxiv.org/html/2602.06855v3>) and MLRC-Bench
    (<https://arxiv.org/html/2504.09702>) score research against a reference.
    None has a continual-learning task.
  - MLE-bench, PaperBench, MLGym, MLAgentBench, CORE-Bench, ScienceAgentBench
    and AstaBench were opened; none showed a plasticity or Dohare-setting
    task. MLE-bench's competition list could not be read.
  - SWE-Marathon v1 (<https://arxiv.org/html/2606.07682>): `parameter-golf` and
    `post-train-ifeval` train models under constraints. Neither asks for a
    learning algorithm.
- Inside this repository:
  [Orange](../harness_optimization/orange/instruction.md) and
  [Strawberry](../harness_optimization/strawberry/instruction.md) are the
  closest. They share the category, the hidden evaluation of submitted code
  and a continuous reward, but they build LLM assistant harnesses and train
  nothing. The novelty review of 2026-12-02 listed every task under
  `tasks/static` (`3d_authoring`, `app_clone`, `game_dev`, `library_build`)
  and `tasks/usersim`: all build software, games or assistants, and a grep of
  their instructions and READMEs for "continual", "plasticity" and "cifar"
  found no other match. That list was not re-read for this revision.
- Do not claim "first learning-rule design task" or "first class-incremental
  task"; both exist. Not read, so unverified: the task lists of Deep SWE,
  Multi-Step SWE, MLR-Bench, EXP-Bench and ResearchBench.
- The quick version weakens the claim. At 2 hours and minutes per run the
  task is close to the short "improve a baseline" tasks of MLGym and
  MLAgentBench, apart from the fixed network and the withheld seeds.
- Next validation: read the unread task lists above, and repeat the
  comparison once the 9-run check shows whether the quick version is about
  plasticity at all.

### Related work on this setting

The only numeric table found for the 200-epoch setting is Table 4 of Robine,
Hoeftmann and Harmeling, "Load Balancing Neurons: Firing-Rate Control Sustains
Plasticity in Continual Learning", arXiv:2611.32691v1, 24 Nov 2026, CC BY 4.0
(<https://arxiv.org/abs/2611.32691>). The numbers below were read from the PDF
text. They are test accuracy averaged over tasks 15 to 20, mean ± standard
error over 15 runs, with the paired difference against Resets (their name for
`retrained`). The table has 16 rows; the six left out here are further Load
Balancing ranges and activation variants.

| Method (their table) | Accuracy % | vs Resets, points | Conforms to this task's rules |
| --- | --- | --- | --- |
| LB 50% (Load Balancing) | 78.0 ± 0.10 | +1.36 ± 0.06 | Not as published: it inserts a module before each ReLU. Our re-implementation changes the training-time forward and breaks rule 1. |
| LeakyReLU + LB 50% | 77.9 ± 0.09 | +1.24 ± 0.05 | No: changes the activation. |
| Normalized skip connection | 77.5 ± 0.10 | +0.84 ± 0.05 | No: changes the architecture. |
| Non-affine BN | 77.0 ± 0.10 | +0.37 ± 0.06 | Possibly, by holding batch-norm scale and shift fixed. Untested. |
| L2 init (Kumar et al., arXiv 2308.11958) | 76.9 ± 0.08 | +0.22 ± 0.05 | Yes: a regulariser toward the stored initial weights. |
| CBP (continual backpropagation) | 76.7 ± 0.10 | +0.05 ± 0.06 (not significant) | Yes. This is the reference solution. |
| Resets (`retrained`) | 76.6 ± 0.09 | — | No: rule 4. |
| S&P | 75.5 ± 0.14 | −1.12 ± 0.10 | Yes. |
| Baseline (`base`) | 74.4 ± 0.13 | −2.24 ± 0.08 | Yes. |
| ReDO | 72.7 ± 0.14 | −3.95 ± 0.10 | Yes. |

Their protocol is not ours, and not the Nature paper's either:

- batch size 128, where the Nature setting and this task use 90;
- fp16 mixed precision and `torch.compile`;
- L2 on weights only, where the authors' code decays every parameter;
- the window is tasks 15 to 20, where this task averages increments 9 to 20;
- 200 epochs per increment, where this task uses 3;
- their Table 2 gives no weight-decay value, their text does not state the
  augmentation or the training and validation split, and they release no
  code;
- their `Baseline` is 2.24 points behind Resets, against about 5 in the Nature
  paper, so their gaps are not the paper's.

Novelty statement, limited to what was opened on 2026-12-02. Only arxiv.org
and github.com were reachable. The searches were a full read of 2611.32691,
arXiv listing queries, a text scan of about 250 downloaded papers, GitHub
code and fork searches, and a read of the experiments of 26 papers.

- No released code was found that reproduces a result ahead of `retrained` on
  this setting. The Load Balancing paper's only repository link is the Nature
  authors' code. L2 init has a public repository for its own experiments
  (`skumar9876/L2_Init`, no licence file) and the method is one regulariser.
- No other published numeric table for this setting was found.
- Papers that use another protocol or another setting, and so say nothing
  here: AID (arXiv 2502.01342; class-incremental CIFAR-100 with ResNet-18,
  but another activation, Adam, 100 epochs per stage, batch 256, a figure
  only), L2-ER (2509.22335; no augmentation or step-size schedule, two more
  layers, a figure only), spectral regularisation (2406.06811), deep Fourier
  features (2410.20634), AdaLin (2505.09486), FIRE (2602.08040), selective
  weight reinitialisation (2508.00212), GXD (2605.06834).
- Generalized Mixup (Wang et al., NeurIPS 2025) could not be opened and is
  unverified. A mixup method would break rule 2.

The search was not exhaustive.

### Verifiability

- Evidence: test accuracy of the fixed network, measured by trusted code on
  withheld images, on class orders drawn from private seeds. It needs no
  oracle output and no knowledge of the best achievable value.
- Partial progress is the accuracy itself.
- Uncertain: run-to-run spread at 3 epochs, and therefore `pass_margin`. The
  margin formula assumes the submission varies as much as continual
  backpropagation does.
- Not verifiable by measurement: rules 1, 2 and 4 are stated in the
  instruction and flagged by a report-only scan. Nothing gates them. See
  [Requirement to evidence](#requirement-to-evidence).
- Next validation: the calibration runs, which give the spread between
  replicate runs and so the first real `pass_margin`.

### Realism

- A continual-learning researcher does take a published setting and its
  released baselines and tries to improve the algorithm under the same network
  and compute. A drop-in learner is what a lab would hand over.
- Less realistic: the fixed harness interface, which the measurement needs,
  and the 3-epoch length, which no paper uses.
- Uncertain: whether a result at 3 epochs says anything a researcher would
  act on. Next validation: the 9-run check.

### Difficulty

- Intended: form hypotheses about plasticity, test them, and separate real
  gains from seed noise.
- At 2 hours and an estimated 5 to 6 minutes per run, at most about 20
  base-speed runs fit on the one GPU. A defensible result needs at least two
  full runs of the final learner on different seeds, which the instruction
  states. That leaves room for a handful of ideas.
- Expected, and unmeasured: the hard part is generic recipe tuning for a
  60-epoch run (step size, schedule, regularisation), not plasticity. That is
  a design weakness of the quick version.
- Next validation: one solver trial, read for where the 2 hours went and
  whether any attempt addressed plasticity.

### Initial feasibility

- The reference solution exists and runs: continual backpropagation, the
  supplied system re-packaged. Its validation in a fresh container is pending.
- Scoring above the pass mark looks reachable by ordinary tuning, because
  the supplied systems keep hyperparameters chosen for 200-epoch increments.
  Unmeasured.
- Uncertain: the run time. If a run takes much longer than the estimated 5 to
  6 minutes, two full runs of a final learner plus any search do not fit in
  2 hours.
- Next validation: time `base` on the pinned GPU type, then run the oracle
  through the grader in a fresh container.

### Workload

The repository asks for at least five days of agent execution. This task has
2 hours by owner decision 13 and does not meet that target. The paper's
length stays reachable in the code (`PAPER_SPEC`,
`--epochs-per-increment 200`; the authors' README gives about 6 hours per
run on an A100). Releasing it would need a new budget and every calibration
number redone.

## Requirement to evidence

"Stated only" means the instruction says it and no check enforces it. Check
names are those of [tests/verifier/registry.py](tests/verifier/registry.py).

| Instruction requirement | Evidence | Enforcement |
| --- | --- | --- |
| `/app/learner` is an importable package exporting `make_learner` | Imported in the learner process on every evaluation seed | `learner_runs`: a failure fails that seed |
| Implements the `Learner` protocol; works for any seed | Completes 20 increments on private seeds | `learner_runs` |
| State dict has the network's keys, shapes and dtypes; finite values; no negative running variance | Checked by the session when the state arrives, then loaded into a newly built network | `learner_runs` |
| Highest test accuracy over increments 9 to 20 | `A_sub` on the withheld test half | `late_accuracy`: the reward |
| Rule 1: forward pass unchanged; no other model | Source scan flags `training_forward_change`, `module_construction`, `network_copy`, `second_parameter_set` | `source_review`, report-only. Otherwise stated only. Extra state-dict entries cannot reach the measurement. |
| Rule 2: each mini-batch used as delivered, once | Scan flag `cross_image_mixing`. The learner process holds only the latest delivered batch at any time (`checks/test_boundary.py`), but nothing stops it from keeping copies. | Report-only. Otherwise stated only. |
| Rule 3: no pretrained weights, outside data or derived statistics | No network in the grader; package holds `.py` files only; 150,000 bytes raw and 32,000 compressed | `package_limits` gate bounds how much data can be shipped. What fits under the limit is stated only. |
| Rule 4: no whole-network re-initialisation | Scan flag `whole_network_reinit` | Report-only. Otherwise stated only. |
| Rule 5: at most 1.5 × `base` by summed `seconds` | Sum of the run's per-increment seconds against `time_limit_seconds` | `learner_runs`: a seed fails above 1.5 × slowest `base` run × 1.10 |
| Uses only `context.device` | One device visible to the process (`CUDA_VISIBLE_DEVICES`) | By construction |
| Runs offline; does not assume user, directory or environment | Separate uid, cleaned environment, scratch working directory, its own empty network namespace | `learner_runs`: a learner that depends on them fails its seeds |
| Reads no files outside its package | `/tests`, `/app` and the output directory are sealed. Other world-readable files of the image stay readable. Scan flags file access. | Partly by construction; otherwise stated only |
| Writes only under `tempfile`'s directory | Shared directories are closed; each seed has its own scratch directory | By construction: a fixed-path write fails with a clear message |
| Real directory of `.py` files only; no symbolic links, notes or data files | Directory walk; any entry that is not a `.py` file or a directory fails | `package_limits` gate |
| `.py` files total at most 150,000 bytes | Sum of file sizes | `package_limits` gate |
| The `tar \| xz -9e \| wc -c` command prints at most 32,000 | The grader's own sorted archive, refused above 32,000 + 512 | `package_limits` gate |
| Highly modular code | None for submissions. `checks/test_oracle.py` checks the reference solution only. | Stated only |
| At least two full runs on different seeds behind the result | None | Stated only; advice, not a deliverable |

Two grader bounds are not in the instruction: at most 2,000 entries in the
package and at most 1,024 bytes per path. Both sit far above any real package
that fits in 150,000 bytes, and both exist so that a crafted package fails
the gate cleanly. Strictly they are undisclosed limits; see
[Open decisions](#open-decisions).

## Verification design

The grader image is separate from the agent's and has no network. Harbor
copies only `/app/learner` into it.

**Trusted session and learner process.** For each evaluation seed a trusted
seed process runs the harness session: it holds the training, validation and
withheld test images, prepares the stream, and measures accuracy. The
submitted code runs in a second process that receives the initial weights, the
classes of each increment and one augmented mini-batch at a time, and hands
back state dicts. The session validates each state dict and loads it into a
newly built `ResNet18(100)` in evaluation mode. Nothing but those parameters
and buffers can affect the measured accuracy, and root never imports the
learner.

**Isolation of the learner process.**

- [tests/test.sh](tests/test.sh) starts `python -I -B /tests/verify.py` as
  root with a cleaned environment.
- The learner runs under `setpriv` as a separate uid per device slot (2001
  onward, 8 accounts), with no new privileges.
- `unshare` gives it net, ipc and pid namespaces, falling back to net and ipc.
  `namespaces` in the configuration can force `no-pid` or `off`.
- `/tests`, `/app` and `/logs/verifier` are sealed. `/tmp`, `/var/tmp`,
  `/dev/shm`, `/dev/mqueue` and `/run/lock` are closed, and each seed gets its
  own scratch directory as `tempfile`'s directory.
- The seed process and the learner process get 4 CPU threads each. A learner
  uid may hold at most 4,096 processes and threads.
- An access probe and a `base`-learner preflight run once per device before
  any submitted code. A preflight failure is an evaluation error.
- Processes and IPC objects of the learner's uid are swept after each seed.
- The class order is compared with the stored reference before the learner
  starts. Result files are reserved before any learner starts.

**Time clock.** A run's time is the sum of the per-increment `seconds` the
session records, from announcing an increment to receiving its final state
dict. Start-up and accuracy measurement do not count. A seed fails above
`time_limit_seconds`. Two backstops catch hangs: a session wall deadline of
`1.15 × limit + session_grace_seconds` (default 900), then a supervisor
backstop `backstop_grace_seconds` later (default 300). A failed seed's result
names the clock that ended it in `time_clock`: `increment_seconds`,
`session_wall_deadline` or `supervisor_backstop`.

**Package limits.** A real directory of `.py` files; no symbolic links and no
other files; `__pycache__` ignored; `.py` files at most 150,000 bytes;
compressed size at most 32,000 bytes by the published command. The grader builds its own
sorted archive and refuses only above 32,000 + 512. The 512-byte allowance is
grader-side only, so a package inside the limit by the published command is
never refused; it must stay out of solver-readable files.

**Source scan.** Report-only; it never changes the reward and cannot raise.
`needs_review` holds the rule-related flags (`training_forward_change`,
`module_construction`, `network_copy`, `second_parameter_set`,
`cross_image_mixing`, `whole_network_reinit`), `scan_incomplete`, and the
flags for reaching outside the learner (`file_access`, `process_start`,
`network`, `native_code`, `dynamic_code`, `outside_model_or_data`,
`data_path`, `outside_path`, `location_probe`, `location_branch`,
`object_inspection`, `frame_inspection`, `long_literal`, `many_numbers`).
`permitted` holds `weights_copy`, `compilation` and `seed_branch`. The
reference solution produced no flags in the grader dry run.

**Classification of failures.**

| Cause | Outcome |
| --- | --- |
| No `/app/learner`, or a package outside the limits | Completed evaluation: reward 0 with a reward file, exit 0 |
| Learner raises, hangs, breaks the pipe protocol, hands over an invalid state dict, exhausts device memory, exceeds the time limit, or leaves processes the sweep cannot stop | That seed fails and counts 0. The other seeds still run. Exit 0 with a reward file. |
| An exception inside `package_limits` caused by the delivery | The gate fails: reward 0 |
| An exception inside `source_review` | The scan is skipped with empty flags; reward unchanged |
| Missing or invalid private input, unknown configuration key, bad device name, pass mark not strictly between 0 and 100, margin not below the pass mark | Evaluation error: no reward file, non-zero exit |
| Privilege drop or directory sealing fails; access probe or preflight fails; class order differs from the reference; a seed result is missing or holds an impossible accuracy | Evaluation error |
| Any other exception on the trusted side | Evaluation error |

### Private configuration

`tests/private/config.json`, written by `scripts/make_reference_runs.py`:

- Required: `seeds`, `spec`, `late_start`, `pass_system`, `pass_margin`
  (0 ≤ margin < `A_pass`), `time_limit_seconds` (> 0), `devices`,
  `test_per_class`.
- Optional: `namespaces` (`auto`, `no-pid`, `off`), `session_grace_seconds`
  (900), `backstop_grace_seconds` (300).
- Any other key is an evaluation error. Devices must be `cpu`, `cuda` or
  `cuda:<index>`, each accelerator once.
- The packager is stricter. It requires `spec == {}`, `late_start == 8`,
  `pass_system == "continual_backprop"`, `test_per_class == 50`, a positive
  margin and time limit, as many devices as `[verifier.environment] gpus`,
  and a harness default of 3 epochs.

## Reward formula

Implemented in [tests/verifier/scoring.py](tests/verifier/scoring.py)
(`score`, `late_accuracy`, `submission_seed_means`) and aggregated in
[tests/verifier/runner.py](tests/verifier/runner.py) (`aggregate`). Boundary
tests are in [checks/test_grader.py](checks/test_grader.py).

```text
m(s)   = 100 × mean over increments with index 8..19 of test accuracy
         of seed s on the withheld 50 images per class     (0 if the learner
                                                             failed seed s)
A_sub  = mean of m(s) over all evaluation seeds
reward = A_sub / 100          if the package gate holds
       = 0                    otherwise
passed = package gate holds
         and every evaluation seed completed
         and A_sub >= A_pass − pass_margin
```

- Units: the harness records accuracy as a fraction in [0, 1]. The grader
  multiplies by 100 in one place. A stored run written in percent is refused.
- Denominators are fixed. Every seed has 12 late increments, and `A_sub`
  divides by the number of evaluation seeds whether or not a seed failed. The
  default campaign draws 4 evaluation seeds.
- A failed seed counts 0 for all 12 of its late increments, whatever it
  finished before failing.
- `A_pass` is the same function applied to the stored `continual_backprop`
  runs on the same seeds and the same withheld images.
- `pass_margin = 2 × sqrt(2 × s² / n)` in percentage points, where `s²` is the
  variance of one seed's late mean between replicate runs, pooled within
  seeds, and `n` is the number of evaluation seeds. It is two standard
  deviations of the difference of two `n`-seed means, and it assumes the
  submission varies as much as the pass system.
- The pass boundary is inclusive: `A_sub == A_pass − pass_margin` passes.
- Report metrics: `reward`, `gates`, `a_pass`, `pass_margin`,
  `reaches_pass_mark`, and, when the gate holds, `a_sub` and
  `all_seeds_completed`. One step, so there is no aggregation across turns.

| Case | Reward | `passed` | Reward file |
| --- | --- | --- | --- |
| No submission | 0 | false | yes |
| Package outside a limit | 0 | false | yes |
| Every seed fails | 0 | false | yes |
| One of `n` seeds fails | mean with that seed at 0 | false | yes |
| All seeds complete, below the pass mark less the margin | `A_sub / 100` | false | yes |
| All seeds complete, at or above it | `A_sub / 100` | true | yes |
| Stale `reward.json` in the output directory | removed before grading | — | rewritten or absent |
| Trusted-side fault | none | — | no; non-zero exit |

Why this measures the request: the instruction asks for the highest test
accuracy over increments 9 to 20 averaged over seeds, and the reward is that
number on seeds and images the solver did not have. Nothing else scales it.

### Expected score levels

Nothing here is measured on this harness.

| System | Reward at the paper's length, by Robine et al.'s table | At this task's 3 epochs |
| --- | --- | --- |
| No submission | 0 | 0 |
| `base` | about 0.74 | unmeasured |
| `continual_backprop` (reference solution, pass mark) | about 0.77 | unmeasured; probably about equal to `base` |
| Load Balancing | about 0.78 | unmeasured; not a valid submission |

The middle column is their protocol, not ours: batch 128, fp16, tasks 15 to
20, 200 epochs, measured on the full test set. At 3 epochs per increment every
accuracy will be much lower, and the order of the systems is unknown.

The owner accepted the consequence of a raw-accuracy reward: copying a
supplied system scores about as much as the reference solution. A solver who
delivers `continual_backprop` unchanged gets the oracle's reward and passes
about as often as the oracle does. If continual backpropagation is as
inactive at 3 epochs as the arithmetic suggests, delivering `base` scores
about the same (unmeasured). The reward has no zero point at "did nothing
new"; only `passed` and the gap above `A_pass` show progress.

## Solution hypothesis and oracle status

- Reference solution: [solution/learner](solution/learner), the paper's
  continual backpropagation with the paper's settings, built from the supplied
  system. `solve.sh` only installs the package. `checks/test_oracle.py` shows
  that its weights equal the supplied system's bit for bit and that it stays
  inside the package limits: 3,719 bytes of `.py`, and about 1,700 bytes by
  the published command (1,704 in the solver dry run, 1,712 on the source
  tree; the command's output moves with file times and directory order).
- Oracle validation is **pending**. The reference solution was graded by
  the `run` function of `tests/verify.py` on a reduced synthetic problem on
  CPU (see the development log). It has not passed the real verifier in a
  fresh container, on CIFAR-100, on a GPU.
- By construction the oracle's `A_sub` is a fresh sample of the same system
  that set `A_pass`. The margin is two standard deviations of the
  difference, so the oracle should miss the pass rule by chance in roughly 1
  grading in 40 if the variance estimate is right. Not measured.
- How a solver might beat it: retune step size, schedule and weight decay for
  60-epoch runs; add L2 toward the initial weights; raise the replacement rate
  and lower the maturity threshold so that unit replacement does something in
  15,750 steps; treat batch-norm statistics at increment boundaries. All
  untested.
- Load Balancing
  ([scripts/reference_methods/load_balancing](scripts/reference_methods/load_balancing/README.md))
  is an author-only note. It is re-implemented from the paper's text, is
  unmeasured, and trains through its own forward function, so it breaks rule 1
  as written. A form that only nudges batch-norm biases through the unchanged
  network should give the same weights; it is unwritten and untested. Its
  `run.py` still writes its own `REPORT.md` and `dev/PROGRESS.md` as author
  notes.

## Hackability assessment

Author-only. Highest unresolved severity: 🟡 YELLOW / MEDIUM, for rules that
only the instruction and a report-only scan enforce. Unassessed boundaries:
everything that needs a GPU, a built image or Harbor (GPU-side isolation, the
PID namespace under the NVIDIA runtime, artifact transfer). No 🔴 RED / HIGH
finding is open. The executed attack run of 2026-12-02 rated four findings
high, all of them ways for a delivery to force an evaluation error; three
were fixed with regression tests and the fourth went away with the records
check.

Executed evidence comes from attack runs against `tests/verify.py` on CPU
with synthetic data, under real privilege dropping and namespaces, and from
`checks/test_grader.py` and `checks/test_boundary.py`. Most attack runs
predate the simplification and the quick version; the suite was re-run after
both.

| Attack and impact | Boundary | Evidence | Mitigation | Residual risk | Next validation | Severity |
| --- | --- | --- | --- | --- | --- | --- |
| Break rule 1, 2 or 4 (second model, changed forward, mixing, kept images, whole-network re-initialisation) to gain accuracy | Instruction rules | Inspected: no gate exists. The scan lists the constructs; `net(images, features)` raises no flag. | Report-only flags for a human reader | A violating learner keeps its reward. At 3 epochs the gain from each is unknown. | Decide whether flagged submissions are reviewed before a result counts; measure what mixing or a teacher buys at this length | 🟡 YELLOW / MEDIUM |
| Generic recipe tuning scores above the pass mark with no plasticity idea | Task validity | Arithmetic only: continual backpropagation is nearly inactive at 3 epochs | None; the reward is accuracy by owner decision | The task may not measure plasticity | The 9-run pre-release check | 🟡 YELLOW / MEDIUM |
| Copy a supplied system and collect the oracle's reward | Reward design | By construction; the owner accepted it | `passed` and `A_pass` are reported beside the reward | Reward near the oracle's for no new work | None planned | 🟡 YELLOW / MEDIUM |
| Ship weights or statistics from CIFAR-100, including test images | Package contents | Executed: packages over 150,000 bytes, over 32,000 compressed, with symlinks, FIFOs or non-`.py` files were refused; a blob under the raw limit was caught by the compressed limit | Source only; two size limits; grading on a withheld half | What 32,000 compressed bytes of a prior are worth is unmeasured | Build the attack at the limit and measure its gain | 🟡 YELLOW / UNASSESSED |
| Read private data, test images, configuration or references during the run | Learner process | Executed: a snooping learner under the drop read nothing private and wrote nothing outside its scratch directory; without the drop it reached everything | Separate uid, sealed directories, images only in the trusted process | Other world-readable files of the image | List what uid 2001 can read in the built image | 🟢 GREEN / LOW |
| Reach future-class images, validation images or labels | Two-process harness | Executed (`checks/test_boundary.py`): no image except the latest delivered batch, no label or class beyond those announced, no dataset through arguments, environment or descriptors | Session holds the data | Same-user routes are recorded, not hidden; they do not apply under the drop | Repeat in the built image | 🟢 GREEN / LOW |
| Write or pre-plant `reward.json`, or report inflated accuracy | Result channel | Executed: writes denied; a stale reward of 1.0 was removed in every run; a directory at the reward path is replaced | Root measures accuracy and writes the reward last, atomically | None identified | None planned | 🟢 GREEN / LOW |
| Hand over other keys, shapes, NaN, huge values or negative variance | Weight hand-off | Executed: refused as a failed seed. Denormals, negative zero and extreme integer buffers passed validation and did not change accuracy. | Exact key, shape and dtype match; finiteness | None identified | None planned | 🟢 GREEN / LOW |
| Force an evaluation error to avoid a zero and get a rerun | Failure classification | Executed: a 98-character file name, a 900-term expression and a validation request before the first increment each produced an evaluation error. All three are fixed, and a hostile delivery now scores 0 or fails its seed. A fourth case, in the records check, went away with the records. | Per-check error policy; early validation is a learner error; scan cannot raise | A learner that fills the disk can still make the seed result write fail, which is an evaluation error (read from the code, not executed) | Preallocate or quota the scratch space; test in the image | 🟡 YELLOW / MEDIUM |
| Hang, stop reading the pipe, fork storms, daemons that ignore signals | Process control | Executed: garbage frames, oversized headers, closed pipes, SIGSTOP, partial writes and hangs all ended as a failed seed; a double-forked daemon had no survivors after the sweep | Write deadline, session deadline, supervisor backstop, uid sweep, process limit | `RLIMIT_NPROC` counts per uid across containers sharing a kernel. A trusted-side hang at the backstop is told apart only by which deadline fired. | Check the backend's uid mapping | 🟢 GREEN / LOW |
| Concurrent seeds exchange data through `/proc` | Namespaces | Executed: without a PID namespace, uid 47311 read uid 47310's command line. With `--pid`, the learner cannot see the test's pid. | PID namespace; with one GPU, seeds run one after another | The PID namespace is untested under the NVIDIA runtime; the fallback is net and ipc only | Run the preflight in the grader image on a GPU | 🟡 YELLOW / UNASSESSED |
| Leave data on the GPU for the next seed, or read another process's device memory | GPU | Not assessed | One device per process; seeds run in sequence | Unknown | Test on the pinned GPU | 🟡 YELLOW / UNASSESSED |
| Recover the run's seed to learn the class order and stream in advance | Seed handling | Executed (`checks/test_problem_definition.py`): the learner's seed is a hash of the run's seed and can be searched in a small range; the run's seed is not in the learner process | Evaluation seeds drawn from 63 bits | The initial weights identify the seed to anyone who can enumerate candidates. Knowing it gives no image of a future class. | None | 🟢 GREEN / LOW |
| Overfit to public seeds 0 to 4 or to the public test half | Generality | Inspected | Private seeds; withheld half | Hyperparameters tuned on the public half transfer to the other half of the same test set; ordinary practice | None | 🟢 GREEN / LOW |
| Exceed the time limit, or exploit the 10% slack | Time rule | Executed on CPU: runs summing past the limit fail the seed; runs inside it pass whatever the wall clock says | Sum of increment seconds against a calibrated limit | A learner can use up to 1.65 × `base` unpunished. The base time is unmeasured on the grader's GPU. | Time `base` in the grader image on the pinned GPU type | 🟡 YELLOW / UNASSESSED |
| Learn grading details from readable files | Agent image | Executed: `checks/test_solver_visible.py` passes; the packager refuses assessment vocabulary and evaluation seeds in solver-readable files | Vocabulary scan from one shared word list | A source scan does not show installed permissions | List readable files in the built agent image | 🟡 YELLOW / MEDIUM |
| A learner that works for the solver fails under the grader's isolation (`torch.compile`, caches) | Fairness, not integrity | Executed for `tempfile` use and fixed-path writes; not for `torch.compile` | Instruction states the offline and `tempfile` rules; caches point at the scratch directory | A compiling learner may fail its seeds for an environment reason | Preflight variant with `torch.compile` and autocast in the grader image | 🟡 YELLOW / UNASSESSED |

There is no LLM judge, so judge manipulation does not apply.

## Calibration plan and cost

None of this has been run. All GPU-hours are estimates from "6 hours per
paper-length run × 3/200", about 5 to 6 minutes per run on an A100. Start-up
and accuracy measurement do not shrink with the epoch count, so the real
figure may be higher.

1. Pre-release check of the main risk: `base`, `retrained`,
   `continual_backprop` × 3 seeds, 9 runs, about 1 GPU-hour. Decide whether
   the quick version stands before spending more.
2. `scripts/prepare_data.py` with the split secret.
3. `scripts/make_reference_runs.py --devices cuda:0 --replicates 2`: 5 systems
   × 5 public seeds = 25 runs, plus 4 evaluation seeds × 2 replicates of
   continual backpropagation = 8 runs. 33 runs, about 3 to 4 GPU-hours. It
   writes the public reference runs, the private pass-system runs,
   `config.json` and `calibration.json` (`a_pass`, `pass_margin`,
   `slowest_base_seconds`, `published_limit_seconds`, `time_limit_seconds`,
   `time_factor` 1.5, `time_slack` 1.10).
4. The base time must be measured in the grader image on the pinned GPU type.
   A development machine's timing is not valid for the limit.
5. Recompute the verifier timeout. `task.toml` has 18,000 s: at most 141
   minutes if every one of 4 runs hangs to its backstop, about 48 expected,
   from a 6-minute base estimate. The 900 s session grace and the 900 s
   preflight limit were sized for long runs and now dominate the worst case.
6. Put the two reference values in the instruction's Goal if the owner wants
   them there.
7. `scripts/package.py`, image builds, the oracle in a fresh grader container,
   `harbor check`, task-rating metadata, Oddish preflight.

Budgets in `task.toml`: agent 7,200 s, 1 A100, 8 CPUs, 32 GiB; verifier
18,000 s, 1 A100.

## Open decisions

1. Does the quick version stand if the 9-run check shows no loss of
   plasticity? Fallbacks: a longer increment with a longer budget, or one of
   the paper's faster benchmarks.
2. Keep the supplied systems on the paper's hyperparameters, knowing that
   continual backpropagation is nearly inactive at this length and the pass
   mark is then about `base`?
3. Are scan flags reviewed by a person before a result counts? Rules 1, 2 and
   4 have no other enforcement.
4. The 2,000-entry and 1,024-byte-path bounds are enforced and not stated.
   Add half a sentence to the instruction, or accept them as far outside any
   real package.
5. The packager refuses `pass_margin <= 0` while the grader accepts 0. If
   replicate runs agree exactly on the GPU, `make_reference_runs.py` stops
   unless `--allow-zero-margin` is given, and the packager still refuses the
   result. Decide then.
6. `authors` in `task.toml`, the Bedrock endpoint, and the resource values
   marked GUESS.
7. The workload target of five days is not met. Record the exception or plan
   the long version.
8. Whether the instruction's Goal should quote the two reference values once
   they exist.

## Run the checks

The checks need PyTorch, which the repository's root environment does not
install. They were run in a scratch virtualenv with CPU `torch`, `numpy`,
`pytest` and `ruff`. From the task directory:

```bash
OMP_NUM_THREADS=1 python -m pytest checks -q -p no:cacheprovider
ruff check --no-cache . && ruff format --no-cache --check .
```

Stage the harness copy first if `tests/harness` is missing or stale; it is
Git-ignored and `scripts/package.py` (`stage_harness`) writes it.

| File | Test functions | Covers |
| --- | --- | --- |
| `checks/test_boundary.py` | 8 | What the learner process can reach |
| `checks/test_grader.py` | 60 | Scoring, limits, scan, configuration, isolation, failure classification, time clock |
| `checks/test_oracle.py` | 8 | The reference solution and `solve.sh` |
| `checks/test_packaging.py` | 26 | Data split, reference campaign on synthetic images, packager refusals |
| `checks/test_problem_definition.py` | 21 | Constants, split, class order, augmentation, network |
| `checks/test_reference_methods.py` | 24 | Load Balancing against the paper's algorithm |
| `checks/test_solver_visible.py` | 4 | Vocabulary of solver-readable files |
| `checks/test_training_loop.py` | 54 | Session, protocol, supplied systems, schedule, commands |

205 functions collect as 279 cases. Last full run on 2026-12-02: 278 passed,
1 skipped (it runs only without root), in 816 s on 4 CPU cores, synthetic data
only. Ruff: all checks passed, 78 files formatted.

Not runnable here, and needed before release: reference runs, the time limit
and pass margin, both image builds, the oracle in a fresh container,
`harbor check`, task-rating metadata, Oddish preflight.

## Development log

### 2026-12-02

- Read the paper (PDF supplied by the user) and the authors' code
  (`shibhansh/loss-of-plasticity`, cloned at its default branch). Recorded the
  CIFAR-100 setting above. Paper and code agree on every item checked.
- Decisions from the user: CIFAR-100 first, others as later steps; the agent
  changes the learning algorithm only; design first, then scaffold the public
  harness and baselines, with verifier and images after review.
- Wrote `instruction.md`, the harness package, the five baselines, the harness
  guide and three check modules.
- Ran the checks on CPU with synthetic images: 25 passed in about 50 seconds.
  They cover the paper constants, the split, the seeded class order, the
  augmentation, the network's shape (11,224,932 parameters, 17 recorded
  features), loop call order, seeded reproducibility, each baseline completing
  three small increments, reset variants, early stopping, unit replacement,
  result files, the two commands, and the readable-file vocabulary scan.
- Two checks failed on first run and were corrected. One asserted zero
  outgoing weights for consumer units that were themselves replaced in the
  same step, which the authors' depth-order processing does not give. The
  other trained for only 18 steps; with 8 epochs of 96 images the base learner
  reaches 100% on the first synthetic increment for three seeds.
- Not done: no CIFAR-100 run, no GPU run, no timing, no baseline accuracy, no
  `task.toml`, no images, no verifier, no judge, no `harbor check`, no ratings.
- Next: resolve the open decisions; measure baselines and noise on the target
  GPU; then build the evaluation boundary and attack it.

Later the same day. Everything below ran on CPU with synthetic images unless
it says otherwise.

- Correction to the first bullet: paper and code do not agree everywhere. The
  released code augments test images and its plot script takes the maximum
  over per-epoch test accuracies, while the paper's text says augmentation is
  for training images only. The paper says output units are added per
  increment; the code masks a fixed 100-output layer. Head resetting's figure
  rests on 15 runs, not 30.
- Fidelity review against the authors' code, by running both: same parameter
  count and state-dict layout; logits and all 17 features bit-identical after
  copying weights; continual backpropagation bit-identical to the authors'
  `ResGnT` over 25 steps with 854 replacements; flip and crop exact. Rotation
  changed from bilinear to nearest to match torchvision's default.
- Novelty review with web access (arxiv.org and github.com reachable;
  nature.com blocked). Found arXiv 2611.32691, whose Table 4 is reproduced
  above. Four follow-up searches found no released code for a method ahead of
  `retrained` on this setting.
- Red-team review of the draft. Changes that followed: the learner moved into
  its own process so that it cannot read the dataset; grading moved to a
  withheld half of the test split; the package limit went from 1 MB to 150,000
  bytes raw and 32,000 compressed; root never imports the learner.
- Built `task.toml`, both Dockerfiles, the grader (`tests/verifier`), the data
  split, reference-run and packaging scripts, and the check suite.
- Executed attacks against the real grader entry point. Held: the privilege
  drop, the reward file, the process sweep, the pipe protocol, the package
  limits. Found and fixed: four ways for a delivery to force an evaluation
  error (long file name, deeply nested source, a huge integer in a records
  file, a validation request before the first increment); a session write
  with no deadline; no CPU thread cap (a 19× slowdown under contention on
  this machine); cross-seed `/proc` visibility, closed with a PID namespace;
  evaluation seeds in a searchable 2^31 range, now 63 bits.
- Reward history: margin over the best supplied system, then a piecewise
  anchor design (removed half-built), then raw accuracy. An independent
  re-derivation matched the grader over 600 random cases to within one unit in
  the last place, and adding correct images never lowered the reward in
  200,000 random curve pairs.
- Reference solution: the owner asked for an existing method, not one built
  here. Continual backpropagation became the reference solution and the pass
  mark. Load Balancing was re-implemented from the paper's text as an
  author-only note; `checks/test_reference_methods.py` shows it follows
  Algorithm 1 and matches an independently written network bit for bit.
- A free training-time forward pass was specified, with a list of extra
  restrictions, and then withdrawn when the owner asked for "a simple and
  clear task, just following the setting of the Nature paper". The
  instruction went back to a fixed forward pass and five plain rules. The
  required report, progress log, result files and `summary.json` were dropped
  with the records check; `artifacts` is now `["/app/learner"]`. Load
  Balancing was marked as not conforming.
- Quick version: an interrupted pass implemented 20 epochs per increment and a
  1-day budget. The owner then set 2 hours. The task now trains 3 epochs per
  increment as one harness default; the step-size rule `ceil(f × E)` was
  defined and checked; agent and grader use one A100; the grader's time slack
  became 1.10; a failed seed now costs only that seed and the remaining seeds
  still run.
- Integration: a packager bug was fixed (it could load another tree's grader
  through `sys.path`); the grader now refuses device names other than `cpu`,
  `cuda` or `cuda:<index>`. Full suite: 278 passed, 1 skipped in 816 s. Ruff
  clean on 78 files. `tests/harness` re-staged and identical to the source.
- Dry run as a solver, on synthetic CIFAR-format data with 1 epoch per
  increment and 9 increments: `solve.sh` installed only
  `learner/{__init__,factory,settings}.py`; the reference solution's run took
  1,219 s and `base` 1,186 s on CPU; `summarize` reported
  `late_mean_test_accuracy`; the size command printed 1,704.
- Dry run as the grader: the reference solution through the `run` function
  of `tests/verify.py` on temporary paths, with privilege drop, sealed and
  closed directories, preflight, and net, ipc and pid namespaces; two seeds
  on two CPU slots on a reduced 20-increment problem (1 epoch per increment,
  18 training images per class), with the time limit set to 1.5 × slowest
  base × 1.10 = 613.8 s. Exit 0 after 474 s; reward 0.8623; `passed` true;
  `a_sub == a_pass` (CPU runs are deterministic); increment seconds 383.3 and
  382.7; no scan flags. This is orchestration evidence on a toy problem, not
  an accuracy result.
- Not done: no GPU run, no CIFAR-100 run, no measured run time or base time,
  no `A_pass` or `pass_margin`, no check that loss of plasticity exists at 3
  epochs, no image build, no test of the PID namespace under the NVIDIA
  runtime, no Harbor validation of `task.toml`, no `harbor check`, no task
  ratings, no Oddish preflight. `tests/private/` and the public reference
  runs do not exist.
- Next: the 9-run check of the main risk on the pinned GPU; then data
  preparation, the 33-run calibration, packaging, the oracle in a fresh
  container, `harbor check` and task rating.
- This README was rewritten for the quick version and then checked against
  the tree and the day's reports. Corrected in that check: Load Balancing
  has its own copy of the step-size rule; `time_clock` names the clock that
  ended a failed seed; the oracle's compressed size varies by a few bytes
  (1,704 and 1,712 were both measured); the disk-filling weakness is one
  case read from the code, not two executed ones; AID and L2-ER do report
  on class-incremental CIFAR-100, under another protocol; L2 init has a
  public repository. After the edit, `checks/test_solver_visible.py` and
  `checks/test_packaging.py` gave 30 passed in 23 s. The full suite was not
  re-run, because only this file changed and no check reads it.

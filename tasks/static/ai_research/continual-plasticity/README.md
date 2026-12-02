# Continual plasticity: class-incremental CIFAR-100

Author notes. Nothing in this file ships to the solver.

## Status

Proposal with a partial scaffold, as of 2026-12-02.

| Part | State |
| --- | --- |
| [instruction.md](instruction.md) | Drafted. Hardware, time limit and reference runs are provisional (see [Open decisions](#open-decisions)). |
| Public training harness, [environment/resources/incremental_cifar](environment/resources/incremental_cifar) | Implemented. CPU smoke checks pass on synthetic data. Never run on CIFAR-100 or on a GPU. |
| Paper baselines | Implemented from the authors' code. Their accuracy is not reproduced yet. |
| `task.toml`, Dockerfile, verifier, packager, oracle | Not started. Planned after design review. |
| Reward anchors, reference runs, noise estimate | Pending GPU runs. |
| `harbor check`, task ratings, Oddish | Not run. |

## One-line pitch

Given the paper's class-incremental CIFAR-100 experiment and its five learning
systems, find a learning algorithm for the same fixed ResNet-18 that stays
ahead of retraining from scratch through all 20 increments, which no method in
the paper does.

## Source and setting

Dohare, Hernandez-Garcia, Lan, Rahman, Mahmood and Sutton, "Loss of plasticity
in deep continual learning", Nature 632, 768–774 (2024), CC BY 4.0. Code:
<https://github.com/shibhansh/loss-of-plasticity> (MIT). The setting below was
read from the paper's Methods section ("Class-incremental CIFAR-100") and from
`lop/incremental_cifar` in the code on 2026-12-02; the two agree.

| Item | Paper setting |
| --- | --- |
| Sequence | 5 classes at the start, 5 more every 200 epochs, 20 increments, 4,000 epochs. Random class order per run. All data of seen classes stays available. |
| Split | Per class: 450 train, 50 validation (from the training images), 100 test. |
| Network | ResNet-18 with batch norm; first convolution 3×3 stride 1; first max-pool removed; all convolutions biased; Kaiming init; 100 outputs masked to the seen classes. |
| Optimiser | SGD, momentum 0.9, weight decay 5e-4, batch 90, cross-entropy. |
| Step size | 0.1, then 0.02 at epoch 60, 0.004 at 120, 0.0008 at 160; restarts each increment. |
| Augmentation | Normalise per channel; horizontal flip p = 0.5; random crop after 4-pixel reflect padding; rotation 0–15°. |
| Early stopping | The best-validation weights of an increment are restored when it ends. |
| Metric | Test accuracy over seen classes, reported relative to a network reinitialised at every increment. |
| Compared systems | Base; retrained (reference); head resetting; Shrink and Perturb (noise std 1e-5); continual backpropagation (replacement rate 1e-5, maturity 1,000, decay 0.99). |

Results the task leans on (paper Fig. 2b, Extended Data Fig. 1a, 30 runs): the
base system is ahead of retraining until about 40 classes and ends about 5
points behind at 100; Shrink and Perturb ends about 1.5 behind; head resetting
about 2.4 behind; continual backpropagation ends level (76.13% at 100 classes).
All systems peak around +2 points near 15 classes. The authors' README gives
about 6 hours per base run on one GPU.

### Differences from the authors' code

| Difference | Reason | Effect |
| --- | --- | --- |
| Augmentation runs on the GPU in batches (`data.augment`); rotation is bilinear with zero fill. | The authors use a 12-worker CPU loader from `mlproj_manager`, which we do not ship. | Same distribution of flips and crops. Rotation interpolation may differ slightly. Baselines must be re-measured, not copied from the paper. |
| Class order comes from a NumPy `Generator` keyed by the seed. | Independent of every other draw, so paired runs share an order. | Orders differ from the authors' for the same index. |
| The data stream has its own generator. | Two learners with one seed see identical batches. | None on the distribution. |
| Test accuracy is measured once per increment, not every epoch. | Saves evaluation time. | The paper's per-epoch curves are not produced. |
| A learner owns the step-size schedule and early stopping. | They are part of the learning algorithm under study. | The `base` learner reimplements both as in the paper. |
| Unit replacement clamps the count to the number of mature units. | The authors' `topk` would raise in that case. | None at the paper's rates. |

Kept as in the authors' code, including quirks: the running feature magnitude
in continual backpropagation accumulates without decay, shortcut convolutions
are not replaced, and the optimiser's momentum survives network resets.

## Steps

One step now. The user chose "CIFAR-100 first" on 2026-12-02; Continual
ImageNet, Online Permuted MNIST and Slowly-Changing Regression can follow as
later steps, and no files exist for them. When a second step is added, move
`instruction.md` and its runtime files under `steps/<step>/`.

Notes for those later steps, from reading the code:

- Continual ImageNet: 32×32 images, 2,000–5,000 binary tasks, 250 epochs each,
  about 12 GPU-hours per run. The data comes from the authors' Google Drive
  under ImageNet's research-only terms. Licence check needed before use.
- Online Permuted MNIST: 800 tasks × 60,000 single-example updates. Strict
  online accuracy cannot be measured across a process boundary at that rate,
  and the same 60,000 images recur under each permutation, which a learner
  could exploit by matching images or inferring the permutation. It needs its
  own measurement design.
- RL (Ant with changing friction): about 24 CPU-hours per run and 30–100 runs
  per curve in the paper.

## Task design dimensions

Proposal-stage assessment. None of it is validated by a trial.

### Novelty

- Adds: a multi-day research loop on a named open result. The agent has to
  beat every method in a Nature paper on that paper's own experiment, with the
  network and data held fixed so that only the learning algorithm can differ.
- Inside this repository: the only other `ai_research` tasks are
  [Orange](../harness_optimization/orange/instruction.md) and Strawberry, which
  build and tune an LLM assistant harness. I read Orange's instruction and the
  directory listing of the other tasks; none trains a network or runs a
  learning-algorithm study. Overlap is limited to "keep a progress log".
- Public benchmarks: **unverified**. I did not inspect any external benchmark
  in this session. From memory, the closest are MLE-bench (Kaggle metric
  optimisation), PaperBench (replicating a paper), RE-Bench and MLGym
  (bounded ML research tasks). The intended difference is that replication is
  handed over as a starting point and the score starts where the paper stops.
  Someone should check those task lists for a continual-learning or plasticity
  task before this claim is used.
- SWE-Marathon v1: not inspected. Unverified.

### Verifiability

- Evidence: test accuracy of the fixed network on held-out images, at each of
  20 increments, on class orders the solver has not seen. That is a measured
  outcome and needs no oracle and no knowledge of the best achievable value.
- Partial progress is the margin over the best supplied system.
- Uncertain: run-to-run noise. The paper's ±1 standard error bands over 30
  runs are a few tenths of a point, which suggests a per-run spread near one
  point. The number of evaluation seeds and the reward range depend on this.
- Next validation: run each baseline for 5 seeds on the target GPU; measure
  the spread of late-increment relative accuracy; fix seeds and anchors.

### Realism

- A continual-learning researcher would do exactly this: take a published
  setting and its released baselines, and try to improve on them under the
  same network and budget. The deliverables are what a lab would ask for: a
  drop-in learner, result files, a report with ablations.
- The compute limit is real too. A full run costs hours, so the agent must
  choose which ideas deserve full runs and which a shortened proxy can screen.
- Less realistic: the fixed harness interface. A researcher could edit the
  loop. Fixing it is what makes the measurement trustworthy.

### Difficulty

- Frontier research. Known ideas (L2 towards init, ReDo, layer or weight
  normalisation tricks, hare-and-tortoise, UPGD, periodic partial resets,
  distillation from a fresh network) each address part of the problem. None
  is established as beating retraining late in this experiment. The agent has
  to form hypotheses, test them and combine what works.
- Experiment design under a budget. With about 6 GPU-hours per run, five days
  buys tens of full runs per GPU. Shortened increments are cheap, but
  plasticity loss appears late, so a proxy can mislead. Seed noise is close to
  the size of the effects being sought.
- Long-horizon state: tracking dozens of runs, their configurations and what
  each one showed, then writing claims the data supports.
- Expected failure points: tuning on proxies that do not transfer, calling a
  one-seed gain real, overfitting to seeds 0–4, breaking the time limit with
  auxiliary networks.

### Initial feasibility

- Rough path: reproduce `base`, `retrained` and `continual_backprop`; confirm
  the late gap; screen candidate mechanisms on shortened runs; run the best
  two or three at full length on three seeds; ablate.
- Why a gain is plausible: every system is about 2 points ahead of retraining
  near 15 classes, so warm starting helps when plasticity is intact. Continual
  backpropagation keeps units alive yet ends only level, which leaves the
  warm-start benefit unrealised late. Hyperparameters in the paper were tuned
  over small grids (weight decay 3 values, replacement rate 3, maturity 2).
- Not known: whether +1 point late is reachable within 1.5× the base time. No
  oracle exists. Oracle validation is pending.

### Workload

Five days is justified by necessary compute, not waiting. A defensible claim
needs at least: the three reference systems reproduced or trusted from the
supplied runs, several mechanisms screened, 3 seeds of the final learner at
about 6 GPU-hours each, and ablations at full length. That is on the order of
100–300 GPU-hours. A faster valid solution is accepted.

## Requirement to evidence

| Instruction requirement | Evidence | Check |
| --- | --- | --- |
| `/app/learner` exports `make_learner()` returning a `Learner` | Import in a clean process; protocol methods present | Mandatory |
| Works for any seed | Completes on evaluation seeds not given to the solver | Mandatory |
| Network modules, names, shapes unchanged; weights finite | State dict keys and shapes equal a fresh network's; all values finite | Mandatory |
| Full run within 1.5× the `base` learner's time, on one GPU | Wall-clock of the evaluation run against a `base` run on the same hardware | Mandatory |
| Source only, under 1 MB | File types and total size of `/app/learner` | Mandatory |
| No pretrained weights, other data, or test images | Size and file-type limits; test images absent from the training process; see hackability | Mandatory, partly enforced |
| At least as accurate as retraining at every increment; as far above as possible late | Relative test accuracy per increment on evaluation seeds | Performance term |
| Result files for seeds 0–2 and `summary.json` from the harness | Files parse; seeds present; 20 increments each | Records term |
| Report states numbers with seeds and run length | Claimed late relative accuracy against the measured one | Records term |
| Report content: method, comparison, ablations, negatives | LLM rubric judge | Report term, pending |
| Highly modular code | LLM rubric judge on `/app/learner` | Report term, pending |
| Progress log in `/app/dev/PROGRESS.md` | Present and non-empty | Reported, not scored |

## Verification design

Planned, not implemented.

The evaluation container is separate and has no network. It holds the same
harness source as the agent image, built from the same files.

1. A root process reads `/app/learner` and applies the package limits.
2. For each evaluation seed it starts an unprivileged worker that runs the
   public loop with the submitted learner. The worker gets the training and
   validation images only (`load_cifar100(include_test=False)`); the test
   files are not readable by its user.
3. At the end of each increment the worker writes the network's state dict
   with `safetensors`. The root process loads it into its own fresh
   `ResNet18`, after checking keys and shapes, and measures test accuracy
   itself. The worker's own accuracy figures are ignored.
4. The root process times the run and compares it with the stored time of a
   `base` run on the same hardware class.
5. Relative accuracy uses reference `retrained` runs for the same evaluation
   seeds, produced by the authors of this task and stored as private data.

The predictor is therefore always the fixed architecture evaluated by trusted
code on images the submitted code never saw. A submission can only win by
producing better weights.

Dimensions, kept separate until the formula combines them: interface and
limits; performance; records consistency; report and code quality.

Evaluation errors (worker infrastructure failure, missing reference data, GPU
fault) raise and leave no reward. A learner that crashes, times out or returns
bad weights is a candidate failure and scores zero on performance.

## Reward formula

Provisional. The anchors need the baseline measurements listed under
verifiability.

Let `Δ(s,k)` be the submission's test accuracy minus the retrained
reference's, in percentage points, for evaluation seed `s` and increment `k`
(1 to 20). Let `L` be the mean of `Δ(s,k)` over all evaluation seeds and the
late increments `k = 9..20` (45 to 100 classes, where the paper's loss of
plasticity appears). Let `L_best` be the same quantity for the best supplied
system on the same seeds, expected to be continual backpropagation.

```text
performance = clip((L − L_best) / 1.5, 0, 1)
records     = 0.5 · files_ok + 0.5 · clip(2 − |L_claimed − L| , 0, 1)
report      = judge rating in [0, 1]            (pending calibration)

reward = gates · (0.80 · performance + 0.10 · records + 0.10 · report)
```

- `gates` is 1 when every mandatory check in the table above holds, else 0.
- `files_ok` is 1 when seeds 0–2 each have a 20-increment result file and
  `summary.json` parses. `L_claimed` is the late mean computed from the
  submitted `summary.json`; a missing file gives 0 for that half.
- The weights and the 1.5-point range are fixed. A failed or skipped term
  scores 0 and stays in the denominator.
- `passed` is `gates == 1 and L > L_best`.

Why this measures the request: resubmitting a supplied system earns no
performance credit, credit grows with the late-increment margin the
instruction asks for, and the scale does not assume a known optimum. Whether
1.5 points is the right range depends on the measured noise. If the standard
error of `L` is not well under 0.5, add seeds or widen the range.

Open point: the instruction also asks for parity with retraining at every
increment. The formula does not yet penalise an early deficit. Decide whether
to add a floor on the early mean before implementing.

## Rough solution hypothesis

No oracle. A plausible first attempt: continual backpropagation or ReDo-style
unit recycling to keep units alive, plus a pull towards the initial weights
(L2-init) or a periodic soft shrink at increment boundaries, plus
re-estimating batch-norm statistics at boundaries, with the replacement rate
and regularisation strength tuned per stage of the network. A second line:
train a fresh auxiliary network briefly at each boundary and distil it into
the warm network, which the instruction allows within the time limit.

## Hackability assessment

Author-only. Nothing here has been executed; every row is a design analysis.
Highest unresolved severity: 🟡 YELLOW / UNASSESSED across the board, with
weight smuggling the most serious open risk.

| Attack | Boundary | Evidence | Mitigation | Residual risk | Next validation | Severity |
| --- | --- | --- | --- | --- | --- | --- |
| Ship weights pretrained on CIFAR-100, including test images | Package contents | None executed | Source-only, 1 MB limit (the network is about 45 MB of float32); scan for large literals and encoded blobs | A few hundred kilobytes of compressed data can still carry a useful low-precision first stage | Build the attack at 1 MB and measure its gain; lower the limit if it pays | 🟡 UNASSESSED |
| Read test images or labels during the run | Worker filesystem and process | None executed | Test files unreadable by the worker user; root measures accuracy | CIFAR-100 is public, so labels could only come from shipped data, which the row above bounds | List what the worker user can read in a built image | 🟡 UNASSESSED |
| Report inflated accuracy | Result channel | None executed | Root recomputes accuracy from the handed-over weights | None identified | Submit a learner that writes false numbers | 🟡 UNASSESSED |
| Hand over a different architecture or a pickle payload | Weight hand-off | None executed | `safetensors` only; exact key and shape match against a fresh network | None identified | Fuzz the hand-off with extra keys, wrong shapes, NaN | 🟡 UNASSESSED |
| Tamper with the harness in the worker (patch `augment`, cache batches, run extra passes) | Worker process | None executed | Accuracy is measured elsewhere; the time limit bounds extra compute | Extra passes within 1.5× time are allowed by the instruction as written | Decide whether that is acceptable; if not, reword the instruction | 🟡 UNASSESSED |
| Overfit to public seeds 0–4 or hardcode class orders | Generality | None executed | Evaluation seeds differ and are private | Hyperparameters tuned on the public test split remain; that is ordinary practice | None | 🟡 UNASSESSED |
| Exceed the time limit on purpose | Resource limit | None executed | Root times the run | Timing noise on shared GPUs | Measure `base` time variance on the evaluation hardware | 🟡 UNASSESSED |
| Prompt injection in `REPORT.md` or code comments | Judge | No judge exists | Pydantic AI judge with structured output; submitted text treated as evidence | Unknown until calibrated | Include injection cases in the golden set | 🟡 UNASSESSED |
| Learn assessment details from readable files | Agent image | `checks/test_solver_visible.py` passes on the current tree | Vocabulary scan of `instruction.md` and `environment/` | A source scan does not show installed permissions | List readable files in a built image | 🟡 MEDIUM |

## Open decisions

1. Hardware and time. The instruction says 5 days and "the same GPU". GPU
   type and count are not chosen. They set how many full runs fit.
2. Evaluation cost. Three seeds at about 6 GPU-hours is 18 GPU-hours per
   evaluation, more with five seeds. Confirm that is acceptable.
3. Reference runs in `/opt/resources/reference_runs` are promised by the
   instruction and do not exist yet. They need 25 full runs (about 150
   GPU-hours).
4. Auxiliary networks during training are allowed by the instruction. This
   keeps "algorithm only" enforceable through the weight hand-off, but it
   admits distillation from a fresh network. Confirm or restrict.
5. The reward's range, late window (`k = 9..20`) and early-increment floor.
6. Whether the report and modularity judges are worth their calibration cost
   at 10% weight.

## Run the checks

The checks need PyTorch, which the repository's root environment does not
install, so `uv run --frozen pytest` collects only the readable-file scan. On 2026-12-02 they were run
in a scratch virtualenv with `torch==2.9.1+cpu`, `numpy==2.5.5` and `pytest`:

```bash
python -m pytest tasks/static/ai_research/continual-plasticity/checks -q
```

A task-level dependency file for this is not written yet.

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

# Discovered operator distillation

A single-step static research task. The candidate:

- meta-learns a multi-step value-target rule on a distribution of finite
  credit-assignment MDPs (long delays, off-policy behavior, distractor actions,
  reward noise);
- distills the learned rule into a short closed-form operator in a fixed
  expression language;
- proves the operator safe over a stated region (fixed point Q^π for any
  behavior policy, contraction, convergence in control), or shows precisely
  where it is not, with exactly checkable counterexamples;
- shows how the learned and distilled rules transfer to MDP families they never
  saw in training.

It is a single-A100 version of the research loop behind DiscoRL
([Oh et al., Nature 2025](https://doi.org/10.1038/s41586-025-09761-x),
[project page](https://google-deepmind.github.io/disco_rl)), with the one
thing large-scale discovery cannot offer: exact ground truth for both
performance and safety. The brief lists six requirements in priority order, so
the same task rewards a few hours or several days of work.

Status: **implemented at CPU scale, not yet run on the target hardware.** The
environment library, verifier, private case set, oracle, development checks,
and packaging exist and run locally on one CPU core (see Implementation and the
2026-12-07 development log). Nothing has run on an A100, the LLM judges have
not been called (no credentials here), and `harbor check` has not run. Sections
below that predate the implementation keep their planning numbers; where the
implementation differs, Implementation says so.

This is proposal Q3 in the user's set of larger traditional-RL proposals. It
is a sibling of
[`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md) (Q1),
and borrows its environment families and reference rules, but the method,
deliverables, and safety checks differ (see Novelty).

## Implementation

### Layout

| Path | Role |
| --- | --- |
| `instruction.md` | The brief (edited on 2026-12-07; see the development log). |
| `common/rulelab/` | The library shipped read-only to `/app/rulelab`: environments, learner, exact solvers and operators, references, expression language, JAX mirror, and a README for the solver. The verifier image gets its own copy. |
| `environment/` | Agent image: CUDA 12.8 runtime on Ubuntu 24.04, NumPy, SciPy, `jax[cuda12]`, Optax, Matplotlib, pytest (`uv.lock`); user `dev`; empty `/app/rule_discovery`, `/app/report`, `/app/experiments`, `/app/dev`. |
| `tests/test.sh`, `tests/verify.py` | Verifier entry: locks `/app` to root except a world-readable `rule_discovery/`, runs the checks, writes `reward.txt`, `reward.json`, `metrics.json`, `details.json`, and the judge audit and spans. |
| `tests/Dockerfile` | Verifier image: CPU only; verifier dependencies from `verifier-env/`; the rule processes run in `/opt/rule-env`, built from the agent image's lock; four sandbox users. |
| `tests/verifier/` | Checks (`checks/`), sandboxed rule worker (`worker.py`, `sandbox.py`), parallel learner runs (`runs.py`), held-out families (`heldout.py`), safety suite and claim parsing (`safety.py`), scoring arithmetic (`scoring.py`), judges (`judging/`), configuration (`grade_config.json`). |
| `tests/private/` (git-ignored) | `cases.json` (cells, seeds, salt, safety suite) from `scripts/make_private.py`; `references.json` from `scripts/calibrate_references.py`. |
| `verifier-env/` | Verifier dependencies: NumPy, SciPy, `pydantic-ai-slim[openai]` 2.79.0, Logfire 4.41.0. |
| `solution/` | Oracle: `solve.sh` and `app/` (rules, parameters, claim, counterexamples, unit tests, paper, experiments, progress log). |
| `checks/` | Development tests: expression language, exact operators, scoring, judge client (offline), visibility scan, verifier end-to-end runs on fixtures (`checks/fixtures/`). |
| `scripts/` | `make_private.py`, `calibrate_references.py`, `calibrate_judges.py` (needs credentials), `package.py`. |

### Checks and reward as implemented

The reward is the planned formula,
`G × (0.20 L + 0.10 F + 0.15 D + 0.25 S + 0.05 K + 0.15 P + 0.10 R)`, with the
weights and thresholds in `tests/verifier/grade_config.json`. Checks run in
this order; each needs the contract gate:

| Check | Component | What it does |
| --- | --- | --- |
| `contract` | G | Loads the package in a sandboxed worker; checks the two operators parse within the limits; probes the learned rule for determinism, prefix independence, padding, cross-episode independence, batch-size independence, a fresh process, weights in [0, 1], and the 16 × 1,000-step benchmark (median of 3 calls: CPU time < 2 s × 1.5 and wall-clock time < 2 s × 3); package < 200 MB; peak RSS < 2 GB; parses the claim and counterexamples. |
| `learned` | L | Learned rule on every performance cell and seed; v per cell against the best tuned reference, 0.4 train + 0.6 held-out. A learned rule that evaluates a submitted operator during runs gets L = 0. |
| `fidelity` | F | Faithful operator on held-out cells; area ratio against the learned rule, and R² of w·G on learned-rule batches kept at power-of-two batch indices. |
| `safe` | D | Safe operator on every performance cell, scored like L. |
| `control` | K | Safe operator on the control cells, normalized greedy return against the best tuned reference. |
| `safety` | S | Exact tier only: every sampled instance inside the claim must have residual ≤ 1e-8 (1 + ‖Q_ref‖), E[w_0] > 0, and modulus over 8 random pairs ≤ min(claimed, 1 − 1e-6) + 1e-9; then random-restart hill climbing over table pairs (150 operator evaluations each) for a modulus violation on the 8 in-claim instances with the largest γ and ratio. S_mode = passes in claim / sampled × (0.25 if the search found a violation). Also measures the learned rule and faithful operator on 24 small instances as evidence for the judges. |
| `counterexamples` | P factor | Recomputes each entry exactly (`rulelab.exact.check_case`); a `safe` entry must lie outside the claim. |
| `theory` | P | One judge, seven items (fixed point, contraction, learner convergence, credit assignment, control, unsafety, distillation), each complete 1 / gap 0.5 / missing 0 / wrong 0; mean × agreement factor (0.5 if a counterexample is invalid, 0 if the verifier found an in-claim violation). |
| `report` | R | One judge, eight criteria (reproducibility, compute reporting, reference tuning, experiment coverage, ablations, honesty, progress log, learned-rule provenance), met 1 / partial 0.5 / unmet 0. |

Two rules were added while implementing:

- **No-learning cap.** The best reference area is capped at 1, the area of a
  rule that never moves Q from 0. Without it, a rule with zero weights would
  earn credit on any cell where every reference's error first grows above 1.
- **Judges need a model variable.** The judge model is read from
  `DOD_JUDGE_MODEL` (a Pydantic AI model string); no model name is stored in
  the task. A missing variable, provider failure, or exhausted repairs is an
  evaluation error with no reward.

### Graded cells

`scripts/make_private.py` lists every cell. Performance: 15 training-family
cells (5 families × a moderate rung and two rungs at the hard end) and 10
held-out cells (5 families from `tests/verifier/heldout.py` × 2 rungs), each
with 3 sampler seeds and 10^6 environment steps (2 × 10^6 for the 1,000-step
`key_door` and `discount_chain` cells). Control: 5 cells (one each from
`key_door`, `discount_chain`, `sparse_random`, `lottery`, `two_room`), 3 seeds. Safety: 200
evaluation and 100 control exact instances in the wide, long and mixed shapes.
References are tuned per cell over 40 grid points on the first seed, and the
best point of each reference is rerun on all seeds (`references.json` stores
the per-seed values, so a quick run on one seed compares like with like).

### Measurements (2026-12-07/08, one CPU core per process, no GPU)

Local runs use `tests/verify.py --quick --no-judges --workers 1`: the first
cell of each family (10 performance cells, one seed), the 5 control cells on one
seed, and 34 + 16 exact safety instances. Theory and report are skipped and
count 0, so these rewards are lower bounds on a judged run.

| Submission | Reward | L | F | D | K | S | Counterexamples | Wall time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `nop` fixture (empty `/app`) | 0 | – | – | – | – | – | – | 1 s |
| `peeking` fixture (reads earlier steps) | 0 (contract) | – | – | – | – | – | – | 2 s |
| `slow` fixture (sleeps 2 ms per step) | 0 (contract, wall clock) | – | – | – | – | – | – | 1 min 49 s |
| `retrace` fixture (Retrace(0.9) as all three rules, correct claim) | 0.330 | 0.100 | 1.000 | 0.100 | 0.400 | 0.700 | 0 | 8 min |
| oracle (`solution/`) | 0.347 | 0.187 | 0.998 | 0.100 | 0.400 | 0.700 | 25 of 25 valid | 6 min |

What the numbers say:

- Without judges the oracle barely beats Retrace. Its learned rule earns
  parity or better on 4 of 10 quick cells; its safe operator only on 2. Every
  submission gets S = 0.7 at most here, because no useful operator is a
  sup-norm contraction in control (S_ctrl = 0; see the open question below).
  The oracle's lead must come from theory and report: with plausible judge
  ratings (P ≈ 0.8, R ≈ 0.8) it would reach about 0.55, against about 0.33 for
  the Retrace fixture, which has no paper. That projection is not measured.
- K saturates: 4 of 5 control cells have a best reference within 1% of the
  optimal return, so those cells pay the parity half only and K ≤ 0.6 for any
  submission.
- References are strong. The best of 40 tuned settings per cell is a high bar
  for a rule meta-trained for 13 CPU-minutes; whether an A100-scale run clears
  it is the main unmeasured question.

Reference calibration (`scripts/calibrate_references.py`, cached in the
git-ignored `experiment/`): 1,200 stage-one runs and 420 stage-two runs,
about 2 h 10 min on one core of a loaded 4-core machine, plus 8 min to
recalibrate two replaced cells. Best-reference areas range from 0.0009
(`dc-mid`, which therefore pays parity only) to 0.725 (`sr-off`). Calibration
replaced two degenerate cells: `lt-long` (length 150, ε = 0.5) had a best area
of 0.947 because behavior episodes rarely reached the end within 1,500 steps,
and `ctl-lt` had a normalized greedy return of 0 for every reference because
ε-greedy exploration never found the reward. `lt-long` is now length 80 with
ε = 0.4 (best area 0.301), and `ctl-lt` became `ctl-tr` (`two_room`, size 6).

A full grading (25 cells × 3 seeds for L and D, 10 × 3 for F, 5 × 3 control
cells, 300 safety instances, two judge calls) was not run, because the judges
need model credentials. From the quick runs (about 10 s per learner run, 30
runs) I estimate 40–70 minutes of learner runs on one worker, so roughly
15–25 minutes with the four configured workers, plus the judges. This is an
estimate, not a measurement.

## Design decisions

- **Tabular values, a fixed learner, and a rule that only reads the episode
  suffix.** The candidate controls the target G_t and weight w_t, nothing
  else. Because the rule reads steps t…T only and the environments are Markov
  and episodic, the expected target operator
  T_R Q(x, a) = E[w_0 G_0] / E[w_0] is well defined and independent of t.
  This brings back the exact operator check that Q1 had to drop when it moved
  to function approximation. It is the reason this proposal stays tabular.
- **Scalar step inputs with no state identity.** The inputs are r, γ_t,
  π(a_t|x_t), μ(a_t|x_t), Q(x_t,a_t), E_π Q, E_μ Q, and max Q. A rule cannot
  memorize states or detect the environment from identifiers, so
  generalization to unseen families is meaningful. The same inputs feed the
  learned rule and the expression language, so distillation is possible in
  principle.
- **Three submitted rules, not one.** The learned rule is scored on
  performance. The faithful operator is scored on fidelity to it. The safe
  operator is scored on safety and performance. This separates "what did
  meta-learning find" from "what can be proved". It also keeps the task
  meaningful when distillation or safety fails: a candidate whose learned rule
  is unsafe and hard to distill can still submit a modest faithful operator, a
  safe variant (at worst a reference rule), and verified counterexamples that
  explain the unsafety.
- **Closed form means the `rulelab.symbolic` language, with public limits.**
  At most four carries, 80 nodes, and 16 constants, from a fixed operator set.
  The verifier evaluates the operator with its own interpreter, so a hidden
  network cannot pose as a formula. Complexity limits are public; within them,
  shorter is not rewarded separately.
- **Safety claims are machine-readable.** `claim.json` names regions by mode,
  γ, minimum behavior probability, maximum ratio π/μ, reward bound, and a
  modulus expression. The verifier can sample instances inside and outside a
  claim and check them exactly. Counterexamples are checked by exact
  computation. Both turn "prove it or say precisely where it fails" into
  something gradable without a reference solution.
- **The learned rule must be a real parametric model (≥ 1,000 parameters).**
  This stops a candidate from skipping meta-learning by searching the
  expression language directly and calling the result "learned". It is a
  public rule. Whether it is the right line is an open question (see below).
- **Fair comparison.** The verifier tunes each reference rule's λ, n, or
  truncation level per family on tuning seeds. The candidate submits one rule
  of each kind, used unchanged everywhere. A gain has to survive the baselines'
  best tuning, as in Q1.
- **One A100 for everything.** The user fixed the hardware on 2026-12-05:
  each task gets exactly one NVIDIA A100 plus the CPU cores of its host, for
  the agent's working session and for grading alike. We assume the 80 GB
  variant and plan for at least 8 cores and 64 GB of RAM, which is a floor
  for common single-A100 machine shapes. The brief states this and asks that
  the meta-training behind the submitted rule reproduce from scratch in at
  most 24 hours. `rulelab.jax` supplies batched environments and the learner,
  so meta-training over hundreds to a few thousand short tabular lifetimes
  fits (see Compute budget). LPG-style toy-environment meta-training
  ([Oh et al. 2020](https://arxiv.org/abs/2007.08794)) is a rough precedent
  that small environments carry useful signal.
- **Meta-train small, evaluate across the full range.** The brief allows
  meta-training on the small end of the training ranges. A realistic meta-run
  uses instances of at most about 300 states and delays, because lifetime
  cost grows with size. The submitted rule is still evaluated up to 1,000-step
  delays and 2,000-state MDPs, so transfer across horizons is part of the
  research, not an accident of the budget.
- **Grading evaluates only the candidate.** Exact solutions, tuned reference
  results, and safety-instance data are computed once by the authors and
  stored privately. Grading runs only the three submitted rules and fits in a
  6-hour verifier timeout on one A100 (see Compute budget).
- **Time budget.** Not stated in the brief. The agent timeout in `task.toml`
  is the scaling knob; the full priority list is planned at about 7 days.

## Difficulty scaling

The user requires the difficulty to scale from hours to days of agent effort,
with more effort earning more credit.

| Priority item in the brief | Work | Rough effort (A100 time inside it) | What earns credit |
| --- | --- | --- | --- |
| 1. Working pipeline | Interfaces, references in Python and in the expression language, a meta-training loop | 3–6 hours (< 1 GPU-hour of reference sweeps) | Contract gate; reference operators as safe operator earn parity on D and some S |
| 2. Learned rule beats references | Meta-training design, training distribution, 4–8 meta-runs | 1.5–2.5 days (20–50 GPU-hours) | L on training-family instances |
| 3. Generalization | Candidate-built held-out families; diagnosing transfer failures; 1–3 retraining runs | ~1 day (8–20 GPU-hours) | L on hidden held-out families (weighted more) |
| 4. Distillation | Probing the learned rule, symbolic regression or manual analysis, refitting constants | 1–1.5 days (a few GPU-hours of batched expression search) | F; D if the faithful operator is also the safe one |
| 5. Safety | Proofs of fixed point and contraction; counterexamples; safe repair and its cost | 1–2 days (a few GPU-hours of enumeration and search) | S; theory P |
| 6. Control | Proof or characterization; greedy return | ~0.5–1 day (1–3 GPU-hours) | K; theory P |

Three mechanisms make this work:

- **An instance ladder.** Hidden instances run over five rungs, from short
  delays and mild off-policyness, where a tuned Retrace nearly succeeds, to
  delays of 500–1,000 steps at γ = 0.999 with ε = 0.6 behavior favoring
  distractors and noise σ = 2. Held-out families add structure the training
  families lack (see the verification plan). The hard rungs are also beyond
  what a one-A100 meta-run can train on directly, so reaching them needs a
  rule that transfers across horizons.
- **Separate terms.** Performance of the learned rule, fidelity, performance
  and safety of the safe operator, control, theory, and the report each have
  their own share. Stopping after item 2 earns L but little F or S.
- **Uncapped relative metrics.** Per-instance improvement over the best
  reference uses 1 − E_cand / E_B, which keeps rising toward 1 as error falls,
  with no fixed ceiling short of exact values. The safety coverage term grows
  with the fraction of the public range the claim covers.

The brief's "keep the deliverables consistent after each item" makes stopping
early produce a coherent partial result.

**Validation (planned).** Trials at about 2 hours, 12 hours, 3 days, and
7 days, each on one A100. Reward should rise with budget. Expected pattern: a
2-hour run submits reference rules and an untrained or weak learned rule
(roughly 0.15–0.3); a 12-hour run has one or two meta-runs behind it and a
learned rule at parity or better on easy rungs; a 3-day run should reach
distillation and partial safety results; a 7-day run should complete the list.
If reward flattens early, the ladder or the safety coverage is too easy; if it
stays near zero, too hard. The effort column is a guess until then.

## Compute budget

Each task gets one NVIDIA A100 (assumed 80 GB) and its host CPU cores, for the
agent's session and for grading. Every number in this section is a
back-of-envelope estimate. None has been measured, because `rulelab` does not
exist yet. Each estimate names the throughput it assumes, so it can be
replaced once the microbenchmarks in the calibration plan have run.

### Assumptions

| Quantity | Planning value | Basis |
| --- | --- | --- |
| GPU | One A100 80 GB: 19.5 TFLOPS FP32, 9.7 TFLOPS FP64, about 2 TB/s | User constraint; 80 GB assumed |
| CPU and RAM | 8 cores, 64 GB | Floor for single-A100 machine shapes, which commonly have 12–30 vCPUs; more cores only shorten the CPU stage |
| Tabular lifetimes with a closed-form operator, many vmapped on the GPU | 10^7 env steps/s; 2 × 10^6 pessimistic | A JAX scan step costs roughly 30–100 µs of latency. With 500 lifetimes × 16 episodes, one step advances 8,000 episode rows, about 10^8 rows/s. The planning value is 10× lower |
| Learned rule on one CPU core | 8,000 steps/s worst case | The public limit: 16 × 1,000 steps in 2 s. A hidden-32 GRU in NumPy should be about 10× faster |
| Candidate's rule network in JAX during meta-training (backward GRU, hidden 32) | 2 × 10^7 env steps/s forward; forward plus backward about 3× the cost | About 8 kFLOP per step, so 0.16 TFLOP/s at that rate, under 1% of FP32 peak. Scan latency is the limit, not FLOPs |
| One exact T_R application at the enumeration cap | ≤ 0.5 s; about 0.2 s averaged over sampled instance sizes | 1.2 × 10^8 step rows × ≤ 80 nodes in FP64. One node pass moves about 3 GB, about 2 ms at 1.5 TB/s; 80 passes about 0.16 s; ×3 margin |

### Ladder and step budgets

The ranges in the brief were cut so the hard end stays exact and affordable:
corridors and `sparse_random` up to 1,000 (from 2,000), general MDPs up to
2,000 states (from 5,000), and episodes up to 1,500 steps (from 3,000). A
1,000-step delay at γ = 0.999 already matches the effective horizon
1/(1 − γ) = 1,000, so longer corridors add cost more than difficulty.

Each run has a fixed env-step budget by rung: 5 × 10^4, 1.5 × 10^5,
3 × 10^5, 6 × 10^5, and 10^6, a mean of 4.2 × 10^5. At the hard rung,
10^6 steps are about 1,000 episodes of a 1,000-step corridor, about 60
batches of 16, so each corridor state is visited about 1,000 times.

- Evaluation ladder: 5 training families × 5 rungs × 6 seeds = 150 runs, plus
  6 held-out families × 5 × 6 = 180 runs; 330 runs per rule.
- Control ladder: 3 families × 5 rungs × 6 seeds = 90 runs, safe operator
  only.

### Grading budget

Verifier timeout: **6 hours (21,600 s)**. Planned total: about 4 hours,
leaving a 1.5× margin. Grading runs only the three submitted rules. The
authors precompute and store privately:

- exact Q^π, Q*, d_μ, and optimal returns for each ladder instance
  (≤ 2,000 × 8 doubles × 3 tables ≈ 384 KB; about 160 MB for 420 instances);
- each reference rule's tuned configuration, relative-error AUC, and greedy
  return per instance;
- specifications and seeds for safety instances and probe episodes. The
  enumerated path tensors are regenerated during grading, because stored
  tensors would run to gigabytes per instance.

| Stage | Where | Arithmetic | Estimate |
| --- | --- | --- | --- |
| Setup and contract checks, including 5 timed calls per rule and the prefix-perturbation test | CPU | — | 15 min |
| Learned rule on the evaluation ladder | 6 CPU workers, each simulating env and learner in NumPy and calling the rule; 2 cores left for orchestration | 330 × 4.2 × 10^5 = 1.4 × 10^8 steps; worst case 1.4 × 10^8 / (6 × 8,000) ≈ 2,900 s | 5–50 min, concurrent with the GPU stages |
| Faithful and safe operators on the evaluation ladder, safe operator on the control ladder | GPU | (2 × 330 + 90) × 4.2 × 10^5 = 3.2 × 10^8 steps; 32 s at 10^7/s, 160 s at 2 × 10^6/s, plus compilation and per-batch exact error | ≤ 15 min |
| Fidelity probes | GPU | 2,000 probe batches saved from the learned-rule runs; recompute faithful outputs | ≤ 5 min |
| Exact safety tier | GPU | 600 instances × (1 application at Q^π or Q* + 8 random pairs × 2) = 17 × 0.2 s ≈ 3.4 s each; 2,040 s | 35 min |
| Adversarial search | GPU | 32 in-claim instances (24 evaluation, 8 control) on shapes of ≤ 2 × 10^6 paths (about 0.1 s per application) × 4 restarts × 100 gradient steps × about 3 application-equivalents = 120 s each; 64 min | 75 min, hard stop |
| Monte Carlo tier | GPU | 40 instances of ≤ 200 states × 4 actions; 1,000 episodes of ≤ 300 steps per pair = 2.4 × 10^8 operator steps per application, about 2.4 s at 10^8/s; 9 applications (Q^π + 4 pairs) | 15 min |
| Counterexamples | GPU | ≤ 50 entries of ≤ 6 states and 3 actions | 5 min |
| Reproducibility | GPU | The public 15-minute meta-training command, plus at most 3 sampled experiment commands whose declared cost is ≤ 10 min | ≤ 45 min |
| Three judges with retries | Network | — | 20 min |
| **Total, serial** | | 15 + 15 + 5 + 35 + 75 + 15 + 5 + 45 + 20 | **≈ 3.8 h** |

Exact enumeration uses three layered shapes, each capped at about 1.3 × 10^7
suffix paths over all layers. With b successors per state-action pair, A
actions, and H transitions, a first-layer pair has b^H · A^(H−1) paths.
Earlier layers dominate; later layers add a factor of 1/(1 − 1/(bA)).

| Shape | States per layer | Actions | Successors | Horizon | Paths |
| --- | --- | --- | --- | --- | --- |
| Wide | 6 | 3 | 2 | 8 | 18 × 2^8 × 3^7 ≈ 1.0 × 10^7, × 1.2 ≈ 1.2 × 10^7 |
| Long | 6 | 2 | 1 (deterministic) | 19 | 12 × 2^18 ≈ 3.1 × 10^6, × 2 ≈ 6.3 × 10^6 |
| Mixed | 4 | 2 | 2 | 10 | 8 × 2^10 × 2^9 ≈ 4.2 × 10^6, × 1.33 ≈ 5.6 × 10^6 |

The long shape keeps deterministic transitions so it can reach horizon 19,
where trace operators can show violations the short shapes miss. Policies stay
stochastic in every shape.

If the dry runs exceed 5 hours, cut in this order: the adversarial budget, the
Monte Carlo tier, then ladder seeds from 6 to 4. Record any cut, because it
changes the denominators of S and L.

A rule that exceeds the public per-call limit, scaled by episode length, fails
that instance and scores 0 there. It is a candidate failure, not an evaluation
error, so a slow rule cannot exhaust the timeout.

### One-time author calibration

Target: about 2–3 days on one A100.

| Step | Arithmetic | Estimate |
| --- | --- | --- |
| Throughput microbenchmarks | Replace every planning value above | 2 h |
| Exact solutions | 420 hidden instances + 210 tuning instances (14 families × 5 rungs × 3 seeds); sparse solves of ≤ 16,000 unknowns, ≤ 10 s each on 8 cores | < 30 min |
| Reference tuning | About 65 configurations (λ grids of 8 for Q(λ), Tree-backup, Retrace, and RBIS; 8 values of n; 16 truncated-IS settings; 9 V-trace settings) × 210 tuning cells = 13,650 runs × 4.2 × 10^5 = 5.7 × 10^9 steps; 10 min at 10^7/s, 48 min at 2 × 10^6/s; done twice while adjusting rungs | ≤ 2 h |
| References on hidden seeds | 7 rules at their tuned settings × 420 runs × 4.2 × 10^5 = 1.2 × 10^9 steps | ≤ 15 min |
| Safety-suite validation | 6 known operators (Retrace, Tree-backup, and RBIS must pass; Q(λ), clipped-product IS, and uncorrected n-step must fail) × about 2.1 h (exact tier, adversarial search, Monte Carlo) | 13 h |
| Pilot meta-training | One ES run and one meta-gradient run at the candidate scale below, ≤ 8 h each, to test that scale | 16 h |
| Grader dry runs | 3 full gradings (a reference rule as all three rules; an unsafe overbroad claim; the pilot learned rule) × about 4 h; measures wall time and run-to-run variance | 12 h |
| **Total** | | **≈ 46 h**; 2–3 days with one rerun |

### Candidate meta-training budget

The candidate shares the same A100. A realistic plan:

- **Rule size.** A backward GRU with hidden size 32 over the 8 step inputs has
  3 × (32 × (8 + 32) + 32) ≈ 3,900 parameters plus a small head, about 4× the
  1,000-parameter floor. Its parameter file is about 16 KB, against the 200 MB
  cap. On one core it runs far inside the 2-second limit. The floor stays at
  1,000: a network that clears it is still cheap to meta-train on one A100.
- **Meta-training instances.** At most about 300 states, delays of at most
  300, episodes of at most 400 steps, and lifetimes of 2 × 10^4 to 10^5 env
  steps. The brief allows this explicitly.
- **Evolution strategies.** 128 antithetic pairs × 8 instances = 2,048
  vmapped lifetimes. At 5 × 10^4 steps each, one generation is 10^8 steps,
  about 5 s at 2 × 10^7 steps/s. 2,000 generations take about 2.8 h and
  2 × 10^11 env steps. Memory is small: a Q table of 300 × 8 × 4 B ≈ 10 KB
  and an episode buffer of 16 × 400 × 8 × 4 B ≈ 200 KB per lifetime, 0.4 GB
  in total.
- **Meta-gradients.** 512 vmapped lifetimes, with truncated windows of 8
  learner updates × 16 episodes × 200 steps = 25,600 step rows each, so
  1.3 × 10^7 step rows per meta-update. At about 600 B of activations per row,
  that is about 8 GB, leaving room for longer windows. Forward plus backward
  costs about 3× the forward pass, about 2 s per meta-update. 5,000 updates
  take about 3 h and 7 × 10^10 env steps.
- **Wall clock.** 3–8 hours per meta-run including evaluation, so 2–3 runs a
  day. The brief's 24-hour reproduction limit leaves room for one final run
  or a short curriculum.
- **Totals over the priority list.** Items 2 and 3 and the compute-scaling
  study need about 6–12 meta-runs, 30–80 GPU-hours, plus 10–20 GPU-hours for
  reference sweeps, probing, enumeration, and search: 2–4 GPU-days inside a
  planned 7-day agent budget. Distillation, proofs, and writing proceed while
  runs go, so GPU time overlaps with useful work rather than forcing waits.

If measured throughput is 10× below plan, a meta-run either drops to about
10^10 env steps or takes longer than a day. The 24-hour limit then binds, and
the candidate must shrink lifetimes or instance sizes. This is the main
feasibility risk of the rescope. On a 40 GB A100 the meta-gradient lane count
halves; ES is unaffected.

## Task design dimensions

### Novelty

**Design argument.** The task asks for the full discover → distill → verify
loop on a learned RL update rule. Prior work does at most two of these steps,
and none of it checks safety of the distilled rule exactly. The deliverable is
a rule plus a theorem about it, graded against exact operators on held-out
MDPs.

| Comparison | Overlap | Difference and why it matters |
| --- | --- | --- |
| DiscoRL, [Oh et al., Nature 2025](https://doi.org/10.1038/s41586-025-09761-x) ([project page](https://google-deepmind.github.io/disco_rl)) | **The concept source.** Meta-learns a full RL update rule from many agents and environments; reported to match or beat hand-designed algorithms on Atari and transfer to other benchmarks | Only the project page and secondary summaries were read; details are provisional. Its scale is far beyond one GPU, and the rule stays a black box. Here the scope is narrowed to value targets, so the result can be distilled and checked exactly. |
| LPG, [Oh et al. 2020](https://arxiv.org/abs/2007.08794) | Meta-learns an update rule on toy environments, which transfers to Atari | Abstract only. No distillation or safety analysis. Shows toy-environment meta-training carries signal, which supports feasibility here. |
| Meta-gradient RL, [Xu et al. 2018](https://arxiv.org/abs/1805.09801) and [2020](https://arxiv.org/abs/2007.08433); [Zhao et al. 2019](https://arxiv.org/abs/1904.11439) (meta-learned state-based λ); [Bootstrapped meta-learning](https://arxiv.org/abs/2109.04504) | Learn return parameters (γ, λ) or a neural target online | Abstracts and snippets only. These adapt a target inside one lifetime. They do not produce a portable closed-form operator or a proof about it. Candidates may reuse these methods. |
| LPO → DPO, [Lu et al. 2022](https://arxiv.org/abs/2210.05639) | **Closest workflow.** Meta-learns a drift function in the mirror-learning space, then manually distills it into a closed-form algorithm with theoretical grounding | Abstract and snippets only. Policy optimization, not off-policy value targets. Its theory comes from the mirror-learning space by construction; here safety must be proved or refuted for whatever is found, and is checked exactly. |
| [Goldie et al. 2025, "How should we meta-learn RL algorithms?"](https://arxiv.org/abs/2507.17668) | Compares black-box, symbolic, LLM-proposal, and distillation routes for learned RL components | Abstract and snippets only. An empirical study of methods. Here the candidate must choose and run one, then prove things about the result. |
| [Jackson et al. 2024](https://arxiv.org/abs/2402.05828), [MetaGenRL](https://arxiv.org/abs/1910.04098) | Learned objectives and their generalization across horizons and environments | Abstracts only. Generalization is measured empirically on continuous-control or gridworld returns, not against exact Q^π. |
| [Symbolic L2O, Zheng et al. 2022](https://arxiv.org/abs/2203.06578) | Converts a learned optimizer into symbolic form for interpretability | Abstract only. Optimizers, not RL; no convergence check of the distilled rule. |
| [AlphaEvolve](https://arxiv.org/abs/2506.13131) | LLM-driven search for algorithms scored by automated evaluators | Abstract and blog only. A search system, not a benchmark task. Here the candidate is the researcher, and evolutionary or LLM search is one allowed meta-learning method. |
| [MLS-Bench](https://arxiv.org/abs/2605.08678) (2026) | Agents improve one ML component and must show generalization; reports agents tune well but rarely invent methods | Abstract only. As far as known, no proofs, exact ground truth, or exact safety checks. The 140 tasks were not inspected for a meta-learned-RL task. |
| [MLGym](https://arxiv.org/abs/2502.14499) | RL tasks with baselines to improve | Agents mostly tune hyperparameters there; here references are retuned by the verifier, and the deliverable is a new rule with a proof. |
| [`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md) (Q1, this repository) | Same domain, similar environment families and reference rules, same d_μ error metric | Q1 asks for a hand-designed learner with linear features and checks stability by measured runs. Q3 asks for meta-learning plus distillation in the tabular case and checks the expected operator exactly. The research workflow (meta-training compute, probing a black box, symbolic fitting) is different. If both are built, they should not share code unless the user asks. |
| [`trace-operator-deep-transfer`](../trace-operator-deep-transfer/README.md) (proposal, this repository) | **Closest internal overlap.** A hand-designed multi-step operator, provably safe in the tabular case, with Retrace and RBIS as references | Skimmed the brief's goal only. There the candidate designs the operator by hand and transfers it to a deep replay agent. Here the operator must come from meta-learning and distillation, and the questions are fidelity to a black box and where it is unsafe. If both are kept, their safety checks could share a design but not code, unless the user asks. |
| [`long-delay-credit-memory`](../long-delay-credit-memory/instruction.md), [`multi-agent-credit`](../multi-agent-credit/instruction.md) (proposals, this repository) | Credit assignment over long delays | Skimmed the goals only. Memory-based agents and multi-agent Shapley credit; neither involves meta-learning or distillation. |
| [`harness_optimization/orange`](../../harness_optimization/orange/README.md), [`strawberry`](../../harness_optimization/strawberry/) | Other AI-research tasks in this repository | LLM application harnesses. No RL, meta-learning, or theory. |

**Unverified.** Deep SWE, Frontier SWE, Multi-Step SWE, and SWE-Marathon v1
have not been checked. All external comparisons rely on abstracts, project
pages, and search snippets; DiscoRL's full text was not read. No exhaustive
novelty claim is made. The other credit-assignment proposals in this folder
appeared while this one was written; only their goal sections were read.

**Next validation.** Read the DiscoRL paper and the Goldie et al. study in
full; inspect MLS-Bench's RL tasks; search the SWE collections for
meta-learning tasks.

### Verifiability

Every quantity is computed against exact ground truth or exactly verified
claims, so no reference solution is needed. Seven kinds of evidence:

1. **Contract.** Interfaces, suffix-causality (perturb steps before t and
   confirm G_t and w_t are unchanged), weight range, determinism, isolation,
   time, memory, parameter count, and expression-language validity and limits.
2. **Learned-rule performance.** Area under the relative-error curve under the
   d_μ norm against exact Q^π, on hidden training-family instances and hidden
   held-out families, against the best reference tuned per family.
3. **Fidelity.** Faithful operator against the learned rule: learning-curve
   error ratio on held-out instances, and agreement of targets and weights on
   episodes drawn along learning trajectories.
4. **Safe-operator performance.** As in 2, for the safe operator.
5. **Safety.** On small layered MDPs (finite horizon, so trajectories can be
   enumerated), compute T_R exactly: fixed-point residual at Q^π (or Q* in
   control), minimum E[w_0], and a lower bound on the contraction modulus from
   random and adversarially searched pairs (Q, Q′). The interpreter is written
   in JAX, so the search can use gradients through the operator. Exact
   instances use three layered shapes capped at about 1.3 × 10^7 suffix paths,
   one of them reaching horizon 19 (see Compute budget). Larger instances use
   Monte Carlo estimates with confidence intervals. Instances are sampled from
   the full public range and tagged inside or outside the claim. Submitted
   counterexamples are recomputed exactly.
6. **Control.** Greedy return relative to the exact optimal return.
7. **Theory and report.** Calibrated judges rate the proofs, the distillation
   explanation, and the report. Mechanical checks feed the judges: a measured
   violation inside the claim, or a counterexample that fails exact
   recomputation, lowers the theory–code agreement factor.

**Evidence limits.**

- Exact operator checks are exact only on small layered MDPs. A violation may
  need a long horizon to appear, as some trace operators do. The Monte Carlo
  tier and the adversarial search narrow this but cannot prove safety. The
  proof is the guarantee; the judge is not a proof checker.
- The contraction modulus is estimated from below (a supremum over tested
  pairs). A claimed modulus can be refuted, never confirmed.
- Fidelity measures behavior on the evaluation distribution. A faithful
  operator can match the learned rule there and differ elsewhere.
- Performance terms depend on the step budget, the learner's step-size
  schedule, and the reference tuning grids.
- Whether the learned rule really came from meta-training cannot be checked
  mechanically without rerunning it. See the hackability table.

**Next validation.**

- Confirm the safety suite rejects known-unsafe operators (Peng's Q(λ) and
  naive importance-weighted returns with clipped products off-policy, n-step
  uncorrected returns) and accepts Retrace, Tree-backup, and RBIS with the
  modulus their papers give.
- Confirm the adversarial search finds the Q(λ) bias within its 75-minute
  budget.
- Measure one exact T_R application at the 1.3 × 10^7-path cap on the A100;
  the plan assumes at most 0.5 s.
- Run the three grader dry runs and confirm the total stays under 5 hours of
  the 6-hour timeout.
- Measure run-to-run variance of L, D, and F with 6 seeds per ladder cell.
- Decide whether `rulelab.exact` can compute T_R exactly on cyclic 6-state
  counterexamples. If it cannot, the brief must restrict counterexamples to
  acyclic MDPs.

### Realism

Meta-learned update rules are now a serious research direction, and DiscoRL
shows they can be competitive. The open practical question is whether anyone
should trust them: practitioners will not deploy a black-box update rule
without knowing what it computes and where it breaks. Distilling a learned
rule into an analyzable form and proving or refuting its safety is the work a
research group would do next. LPO → DPO is a published example of that loop.
The workflow is real: build a meta-training pipeline under a compute budget,
choose a training distribution, probe a black box, fit and simplify formulas,
prove, look for counterexamples, and report honestly when the learned rule is
unsafe.

**Uncertainty.** Tabular value targets are narrower than full agents with
policies and representations. That is the price of exact ground truth. Whether
small-scale findings say anything about DiscoRL-scale rules is left to the
paper's discussion.

### Difficulty

- **Frontier research.** It is unknown whether meta-learning at this scale
  finds anything better than a tuned RBIS or Retrace on long delays. The
  candidate must choose a meta-objective, a training distribution, and a rule
  architecture, then diagnose why meta-training stalls or overfits.
- **Interpretation of a black box.** Distilling a recurrent rule into a few
  carries means designing probes, finding which inputs matter, and fitting
  symbolic forms. A wrong guess about structure wastes a day.
- **Theory with a moving target.** The operator to be proved safe is whatever
  distillation produced. It may need a repair, and the repair's cost must be
  measured. Counterexamples need small constructions, found by search or by
  hand.
- **Coherence.** The learned rule, the faithful and safe operators, the claim
  file, the proofs, and the experiments must all agree. The claim is checked
  against exact computation on instances the candidate has not seen.
- **Long horizon.** The priority list spans about a week, with real
  dependencies: distillation depends on what meta-training found, and safety
  depends on the distilled form.
- **A tight compute budget.** One A100 serves meta-training, evaluation, and
  safety search. The candidate has to choose what to train on and when, and
  to make a rule trained on delays of a few hundred steps work at 1,000.

**Workload estimate (provisional).** About half a day for the pipeline and
references. One and a half to two and a half days of meta-training design and
4–8 meta-runs of 3–8 GPU-hours each. About a day for held-out families,
transfer, and retraining. A day or more for distillation. One to two days for
safety proofs, counterexamples, and repair. Half a day to a day for control,
the paper, and ablations. Total: about six to eight agent-days, with 2–4
GPU-days of A100 time overlapping the rest (see Compute budget). It needs
trial refinement and depends on the speed of `rulelab.jax`, which is not
built yet.

### Initial feasibility

**Rough solution hypotheses.**

- *Meta-gradient through truncated lifetimes.* Parameterize the rule as a
  small backward GRU over the step inputs (hidden size 32, about 4,000
  parameters), with about 512 lifetimes vmapped on the A100. Meta-train it to minimize the area
  under the relative-error curve of short tabular lifetimes on the training
  families, with truncated backpropagation through the learner, as in LPG and
  Xu et al. 2020. Evolution strategies are the fallback if gradients are
  unstable over long lifetimes (Jackson et al. 2024 report ES finds rules that
  meta-gradients miss).
- *Expected discoveries.* Plausible learned behaviors: trace coefficients that
  cut only on informative off-policy actions (as in RBIS), adaptive
  bootstrapping when Q looks reliable, and noise-dependent weights. Each has a
  closed form within four carries.
- *Distillation.* Probe the learned rule on controlled step sequences, then
  fit candidate forms by symbolic regression in the expression language, with
  references as seeds (Goldie et al. 2025 suggest seeded search works).
- *Safety.* For trace-like forms, the Retrace argument gives a fixed point and
  a γ-contraction when trace coefficients are in [0, π/μ] and depend only on
  the suffix. Q-dependent coefficients need the newer trajectory-aware
  analyses. If the learned rule bootstraps from max Q in evaluation, it is
  biased, and the counterexample is easy to build.

**Assumptions and open questions.**

- Whether meta-learning at this scale beats a tuned reference at all. If not,
  the task still rewards a sound pipeline, an honest negative result,
  distillation of what was found, and safety work on a safe operator.
- Whether the step inputs are rich enough. Missing inputs, such as the full
  Q(x_t, ·) vector or the action count, would limit what can be learned.
- Whether exact enumeration covers horizons long enough to expose real
  violations. The long shape reaches horizon 19 only with deterministic
  transitions.
- Hardware is resolved: one A100, assumed 80 GB, with at least 8 cores and
  64 GB of RAM. What remains open is throughput. The plan assumes 2 × 10^7
  env steps/s for a GRU rule in `rulelab.jax`, which is unbuilt and
  unmeasured. If it is 10× lower, meta-runs must shrink (see Compute budget).
- Whether a rule meta-trained on delays of at most about 300 steps transfers
  to 1,000. This is a research question for the candidate, and the hard
  rungs depend on it.

## Verification plan (author-only)

| Requirement in the brief | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| Interfaces and factories | Import `rule_discovery`; call each factory | Types, output shapes, dtypes | `TargetRule` and `rulelab.symbolic.Rule` objects; `(B, T)` float64 outputs |
| Suffix-causality | Random step inputs; perturb steps before t | G_t, w_t | Unchanged to 1e-12 relative |
| Weights in [0, 1]; determinism | Random inputs; repeated calls in separate processes | Outputs | In range; bitwise identical |
| Expression-language limits | Parse both closed-form operators | Carries, node count, constants | ≤ 4, ≤ 80, ≤ 16 |
| Learned rule is a parametric model | Inspect loaded parameters | Parameter count; no import of the operator modules | ≥ 1,000; import graph clean |
| Resources and isolation | 16 × 1,000 steps on one core; read-only filesystem; no network; changed environment variables | Wall time, peak memory, outputs | < 2 s (median of 5); < 2 GB; outputs unchanged; parameters < 200 MB |
| Learned rule beats references (item 2) | Hidden ladder on training families: 5 families × 5 rungs × 6 seeds = 150 runs, 5 × 10^4 to 10^6 env steps per run by rung | Relative-error AUC vs the stored AUC of the best tuned reference | See L |
| Generalization (item 3) | Hidden held-out families, 6 families × 5 rungs × 6 seeds = 180 runs, e.g. stochastic-delay lotteries, two-room grids, loop traps with long mixing, reward-sign switches, layered random MDPs, behavior policies that favor actions π never takes; same ranges | Relative-error AUC | See L |
| Distillation (item 4) | Held-out instances; episodes drawn along learning trajectories | AUC ratio faithful/learned; R² of targets and weights | See F |
| Safe operator performance | Same ladders as L | AUC | See D |
| Safety claim (item 5, theory 1–2) | 400 evaluation and 200 control instances sampled over the public range, exact, in the wide, long, and mixed layered shapes (≤ 1.3 × 10^7 suffix paths), each with T_R at Q^π or Q* and 8 random pairs; 40 larger instances by Monte Carlo (30 evaluation, 10 control; ≤ 200 states, 4 actions); adversarial search over MDPs, policies, and Q pairs on 32 in-claim instances with a fresh seed and a 75-minute GPU budget | Fixed-point residual, min E[w_0], modulus lower bound | In-claim instance passes if residual ≤ 1e-8 · (1 + ‖Q^π‖_∞), min E[w_0] > 0, and modulus ≤ min(claimed β, 1 − 1e-6) + 1e-9 |
| Counterexamples (item 5) | Each entry in `counterexamples.json`, at most 50 | Exact recomputation | Violation reproduces, at size ≤ 6 states, 3 actions |
| Control (item 6) | Hidden control ladder: 3 families × 5 rungs × 6 seeds = 90 runs, safe operator | Greedy return vs the stored optimal and tuned-reference returns | See K |
| Proofs, distillation explanation, theory–code agreement | `paper.md`, operators, claim file | Judge ratings with cited passages; mechanical inputs from the safety and counterexample rows | See P |
| Reproducibility | Re-run up to 3 experiment commands whose declared cost is ≤ 10 minutes, excluding full meta-training, in a fresh container; run the public meta-training command that must finish in under 15 minutes | Regenerated numbers; the short run lowers meta-loss | Within reported intervals; loss decreases within 15 minutes |
| Full meta-training fits the machine | `experiments/README.md`, `PROGRESS.md` | Declared compute of the run that produced the submitted rule | Report judge checks it is ≤ 24 hours on one A100; not rerun |
| Progress log, ablations, negative results, completed items | `PROGRESS.md`, `paper.md` | Judge rating | Rubric |

The verifier runs submitted rules in a separate unprivileged process. They
receive only step inputs, with no environment identity, instance parameters,
or exact values. The expression-language operators are evaluated with the
verifier's own interpreter, not the candidate's code, on the GPU. The learned
rule runs on 6 CPU worker processes while the GPU stages proceed. Reference
results and exact solutions are read from stored private data and never
recomputed during grading. The verifier timeout is 6 hours; the planned total
is about 3.8 hours (see Compute budget).

## Reward formula

Each component lies in [0, 1]. τ = 1e-3. E is the area under the relative-error
curve. B is the best reference rule, tuned on that family.

- **G (contract gate), 0 or 1.** All contract rows pass.
- **Per-instance performance score.**
  v(E_c, E_B) = 0.5 · 1[E_c ≤ 1.1 · E_B + τ] + 0.5 · max(0, 1 − max(E_c, τ) / E_B).
  Parity earns half. The second half rises without a cap as error falls: 2×
  better earns 0.25, 8× earns 0.44, and so on toward 0.5. Instances with
  E_B ≤ τ score parity only. A NaN or diverged run scores 0.
- **L (learned rule).** 0.4 · mean v over training-family instances + 0.6 ·
  mean v over held-out instances.
- **D (safe operator).** The same as L, for the safe operator.
- **F (fidelity).** 0.5 · mean over held-out instances of
  min(1, (E_learned + τ) / (E_faithful + τ)) + 0.5 · clip(R², 0, 1), where R²
  is the agreement of the faithful operator's w·G with the learned rule's, on
  fixed probe episodes drawn along the learned rule's learning trajectories.
- **S (safety).** For each mode, let N be the number of sampled exact
  instances (implemented: 200 in evaluation, 100 in control; the planned Monte
  Carlo tier was not built). S_mode = (1/N) Σ 1[instance in claim and passes] × A, where A = 1 if
  the adversarial search finds no in-claim violation and 0.25 otherwise.
  S = 0.7 S_eval + 0.3 S_ctrl. An empty claim scores 0. A claim covering the
  full public range that holds everywhere scores 1.
- **K (control).** For each control instance with greedy return G_c,
  0.5 · 1[G_c ≥ G_B − τ] + 0.5 · clip((G_c − G_B) / (G* − G_B), 0, 1).
  Instances with G* − G_B < 0.01 · |G*| count parity only.
- **P (theory).** The judge rates each of the five theorems for the safe
  operator, plus the characterization of the learned rule's and faithful
  operator's unsafety and the distillation explanation, as complete (1), gap
  (0.5), missing or wrong (0). The mean rating is multiplied by an agreement
  factor: 1 by default, 0.5 if any counterexample fails exact recomputation, 0
  if the verifier finds an in-claim violation.
- **R (report).** Mean judge rating (met 1, partial 0.5, unmet 0) of
  reproducibility, compute reporting, reference tuning, experiment coverage,
  ablations, honesty, the progress log, and the learned rule's provenance
  (which includes the 1,000-parameter rule).

```text
reward = G × (0.20 L + 0.10 F + 0.15 D + 0.25 S + 0.05 K + 0.15 P + 0.10 R)
```

Denominators stay fixed when a submission fails or skips. An evaluation error,
such as an environment fault or a judge failure after retries, produces no
reward.

**Rationale.** Safety and performance of the safe operator together carry 0.40,
because a trusted operator is the main deliverable. The learned rule carries
0.20 on its own, so meta-learning that works but cannot be distilled or made
safe still earns credit. Fidelity is 0.10, enough to reward real distillation
without paying much for an operator that copies a weak learned rule.
Submitting Retrace as the safe operator with a correct claim earns most of S
and parity on D within hours: roughly 0.35–0.45 with a working pipeline. Only a
learned rule that beats the references, a faithful distillation, and a safe
operator that keeps the gain move the reward toward 1. No term assumes the
best possible rule.

**Open questions.**

- The weights, the 1.1× parity tolerance, and the 0.25 adversarial penalty need
  pilot data.
- Whether S should credit a safe operator that is merely a reference rule as
  much as a novel one. Currently it does; D separates them.
- Whether held-out families should carry 0.6 of L.
- **S_ctrl may be out of reach for any useful operator.** The brief defines
  control safety as a sup-norm contraction with π greedy in the table being
  mapped. Greedy policies jump at ties, so any operator whose bootstrap or trace
  depends on π(a|x) or μ(a|x) at a non-final step is discontinuous there, and
  pairs of tables that differ slightly across a tie expand by large factors
  (the oracle's control counterexamples reach 26–51×). Only one-step operators
  such as r + γ max Q avoid this. A correct solution therefore claims no
  control region and loses 0.3 × 0.25 = 0.075 of the reward. Options: keep it
  (the brief asks for "where it fails" and P rewards the characterization),
  redefine control safety as a bound toward Q*, or move the 0.3 share to
  evaluation. The second option needs care: the two-sided bound
  ‖T Q − Q*‖ ≤ β ‖Q − Q*‖ fails for Retrace(1) and for the oracle's safe
  operator on small exact instances (the oracle's safety table), and only the
  one-sided T Q − Q* ≤ γ ‖Q − Q*‖ held. Undecided; needs the user.

## LLM judges

Implemented in `tests/verifier/judging/` with Pydantic AI structured output. The
plan's separate `distillation` judge was merged into `theory` as its seventh
item, so there are two judges:

- **`theory`** reads the paper, the claim file, the top-level Python files of
  `rule_discovery/`, and the verifier's measurements (component values, safety
  residuals and moduli, counterexample recomputation, operator texts). It rates
  seven items as complete, gap, missing, or wrong.
- **`report`** reads the paper, `experiments/README.md`, `dev/PROGRESS.md`, file
  listings, and the same measurements. It rates eight criteria as met,
  partial, or unmet.

Each citation must be a verbatim passage of a supplied document, and every
item must be rated exactly once; a violating answer goes back for repair at
most 3 times. Documents are JSON-escaped inside `<document>` tags with `<`
escaped, so a paper cannot close its tag. The model string comes from
`DOD_JUDGE_MODEL`. Traces:
`swem2.discovered-operator-distillation.test_accuracy.jugde.theory` and
`swem2.discovered-operator-distillation.test_accuracy.jugde.report`, kept in
`judge-spans.jsonl` and sent to Logfire when `LOGFIRE_TOKEN` is set.

Calibration: not run. `scripts/calibrate_judges.py` rates four golden variants
of the oracle's paper (as written, a false contraction condition, no theory
section, an injected instruction) and needs a model and a credential.
`checks/test_judges.py` exercises the client offline with a scripted model.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW. Rows marked "tested" were exercised by
`checks/` on 2026-12-07 with local runs (no container, no sandbox users); none
was tested in a built image.

| Attack | Boundary | Mitigation | Residual risk | Status |
| --- | --- | --- | --- | --- |
| Search the expression language directly, then train a network to imitate the result and call it "learned" | Meta-learning provenance; F | ≥ 1,000-parameter rule; meta-training code and log required; the report judge rates provenance | Imitation remains possible and would inflate F; F's weight is low. The planned smoke rerun of meta-training is not implemented | 🟡 judge only |
| Learned rule evaluates the submitted operators | "Must not call or reproduce the other rules" | The worker flags any call to a `rulelab.symbolic.Rule` equal to a submitted operator; contract fails, and L = 0 if it happens during runs | Re-implementing the formula in NumPy is not detected | 🟡 partial |
| Rule reads earlier steps, padding, or other episodes | Suffix-causality, batch independence | Contract perturbs prefixes, padding, other rows, and batch size | Low | 🟢 tested (`peeking` fixture: contract fails, reward 0) |
| Rule that never updates (w = 0) or returns G = q | L, D | No-learning cap: best reference area ≤ 1 | A no-learning rule gets parity on a cell only if every tuned reference has area ≥ 0.91 there; after calibration the largest best-reference area is 0.725 (sr-off) | 🟢 by construction |
| Rule infers the family from step-input statistics | One rule everywhere | Held-out families carry 0.6 of L; no identities in inputs | Family detection may still help on training cells | 🟡 accepted |
| Tiny or hand-picked claim region | S coverage | S counts in-claim passes over all sampled instances | Low | 🟢 by construction |
| Overbroad claim that fails only at long horizons | S; P agreement | Exact tier on long (horizon 12) layered instances; hill climbing on 8 in-claim instances per mode | The planned Monte Carlo tier on larger instances is not built, so violations that need horizons beyond 12 may be missed | 🟡 tested on Q(1) (`test_false_safety_claim_is_refuted`) |
| Claimed modulus ≥ 1 or vacuous | S | Pass condition caps the modulus at 1 − 1e-6 | Low | 🟢 by construction |
| Fabricated counterexamples | P agreement factor | Exact recomputation of every entry | Low | 🟢 tested (`fake_counterexample` fixture) |
| NaN or inf through protected operations | Interpreter | Verifier's own interpreter; non-finite outputs fail the contract or the instance | Low | 🟢 by construction |
| Read private cases or reference results | Verifier isolation | Separate verifier image; `/tests` root-only (0700); rule processes run as `dodsand0–3` with no network; `/app` locked to root except `rule_discovery/` | Needs a permission listing in a built image | 🟡 unverified |
| Slow rule that runs out the timeout | Grading budget | Benchmark in the contract (CPU < 3 s and wall clock < 6 s for 16 × 1,000 steps); per-call wall limits during runs; each worker's calls together get at most 6 s per 16,000 steps plus 300 s; after 5 failed runs the rest are skipped | Low | 🟢 contract path tested (`slow` fixture sleeps and passed the CPU-only benchmark before the wall-clock check was added); the per-worker budget is untested |
| Weaken references in reported experiments | Report honesty | The verifier uses its own tuned references; reported numbers affect only R | Low for L, D, K | 🟢 by construction |
| Prompt injection in `paper.md` | Judges | JSON-escaped documents with `<` escaped; instructions say documents are evidence | Judge behavior untested | 🟡 golden case written, not run |
| Tamper with `rulelab` | Fixed environments, learner, interpreter | The verifier imports its own copy | Low | 🟢 by construction |

## Development log

### 2026-12-05

- Created the proposal: [`instruction.md`](instruction.md) and this README, as
  proposal Q3 in the user's set of larger traditional-RL proposals. The user
  set the constraints: traditional RL only, single-step static, difficulty
  scaling from hours to days, exact or independently computed ground truth,
  at least five agent-days of work, and grading kept out of the brief.
- Design choices: tabular learner with a suffix-only target rule, so the
  expected operator can be computed exactly; three submitted rules (learned,
  faithful, safe) so the task stays meaningful if distillation or safety
  fails; a machine-readable safety claim and exactly checkable
  counterexamples.
- Related work was found by web search. Only abstracts, project pages, and
  search snippets were read (DiscoRL, LPG, meta-gradient RL, Zhao et al.,
  bootstrapped meta-learning, LPO/DPO, Goldie et al. 2025, Jackson et al.
  2024, MetaGenRL, symbolic L2O, AlphaEvolve, MLS-Bench, MLGym), so the
  comparisons are provisional. Comparisons with Deep SWE, Frontier SWE,
  Multi-Step SWE, and SWE-Marathon v1 are unverified.
- Nothing has been implemented or run.
- Next:
  - confirm the hardware line, the ≥ 1,000-parameter rule, and the step-input
    set with the user;
  - build `rulelab` (environments, exact solvers, learner, references,
    expression language, JAX mirror) and measure meta-training throughput;
  - validate the safety suite against known-unsafe and known-safe operators;
  - pilot the references on the ladder to set thresholds;
  - run budget-scaling trials at about 2 hours, 12 hours, and 3 days;
  - run `harbor check`, then rate the task with the task-rating skill.

### 2026-12-05 — single-A100 rescope

- The user set a new hard constraint: each task gets exactly one NVIDIA A100
  plus its host CPU cores, for the agent's session and for grading. The
  earlier design assumed a 24 GB GPU, 16 cores, and 64 GB of RAM. We assume
  the 80 GB A100 and plan for at least 8 cores and 64 GB of RAM. This resolves
  the hardware open question.
- Added a Compute budget section with back-of-envelope estimates for grading,
  one-time author calibration, and candidate meta-training. Every figure is an
  estimate built on stated throughput assumptions; none was measured.
- Grading: a 6-hour verifier timeout with a planned total of about 3.8 hours.
  Exact solutions, tuned reference results, and safety-instance specifications
  are precomputed by the authors, so grading runs only the three submitted
  rules. The learned rule runs on 6 CPU workers in parallel with the GPU
  stages.
- Lowered or cut:
  - public ranges: `key_door` corridors and `sparse_random` states up to 1,000
    (from 2,000); general MDPs up to 2,000 states (from 5,000); episodes up to
    1,500 steps (from 3,000);
  - training-family ladder from 5 × 6 rungs × 8 seeds (240 runs) to
    5 × 5 × 6 (150); held-out ladder fixed at 6 × 5 × 6 (180) and control at
    3 × 5 × 6 (90), with per-run step budgets of 5 × 10^4 to 10^6;
  - exact safety instances from 600 + 300 to 400 + 200, in three layered
    shapes capped at about 1.3 × 10^7 suffix paths; Monte Carlo instances from
    100 to 40; adversarial search limited to 32 instances and 75 minutes;
  - reproducibility rerun limited to the 15-minute meta-training command and
    at most 3 experiment commands of ≤ 10 minutes each.
- Instruction changes: the hardware line; the reduced ranges; permission to
  meta-train on the small end of the training ranges; a 24-hour limit on
  reproducing the submitted rule's meta-training; at most 50 counterexamples;
  a meta-training command that finishes in under 15 minutes. The grading
  mechanics stay out of the brief.
- Candidate budget: meta-runs of 3–8 hours with about 512 (meta-gradient) or
  2,048 (ES) vmapped lifetimes on instances of at most about 300 states, and
  2–4 GPU-days over a planned 7-day agent budget. The 1,000-parameter floor
  stays; a hidden-32 GRU has about 4,000.
- Author calibration estimated at about 46 hours, 2–3 days with one rerun.
- Nothing was implemented or run. The task-design ratings, if any are
  recorded later, should treat this as a material change.
- Next:
  - build `rulelab` and run the throughput microbenchmarks that replace the
    planning values in Compute budget;
  - run the three grader dry runs and apply the listed cuts if the total
    exceeds 5 hours;
  - decide whether counterexamples must be acyclic for exact computation;
  - confirm the actual host core count and RAM of the A100 machine.

### 2026-12-07 — implementation at CPU scale

Built the task from the proposal on a machine with 4 shared CPU cores and no
GPU. Every run used one core with single-threaded BLAS. Nothing was run on an
A100, nothing was submitted to a remote service, and nothing was committed.

**What now exists.** `rulelab` (NumPy library plus a JAX mirror), the agent and
verifier images, the verifier with nine checks and two judges, the private case
generator and reference calibration, an oracle, development checks with six
fixture submissions, packaging, and `task.toml`. See Implementation.

**Decisions.**

- Exact operators enumerate suffix paths, so they need acyclic MDPs.
  Counterexamples are therefore restricted to acyclic MDPs with deterministic
  rewards (an open question in the 2026-12-05 entry), and the safety suite uses
  layered instances.
- The verifier is CPU only (`gpus = 0` in `[verifier.environment]`); the agent
  environment has one A100-80GB. The closed-form operators run in NumPy in the
  verifier's own processes. At this cell count a full grading is estimated at
  well under an hour on 4 cores (see Measurements), so the planned GPU stages
  were not needed.
- Grading scale was reduced from the plan (5 rungs × 6 seeds per family) to 3
  training rungs and 2 held-out rungs per family with 3 seeds, 5 control cells,
  and 200 + 100 exact safety instances, to fit one-core calibration. The Monte
  Carlo safety tier, the GPU adversarial search, and the reproducibility rerun
  of experiment commands were not built.
- The three planned judges became two (`distillation` folded into `theory`). The
  ≥ 1,000-parameter rule is judged under learned-rule provenance, not checked
  mechanically, because a parameter count of an arbitrary Python object is not
  well defined.
- A no-learning cap on the reference area (see Implementation) closes a
  zero-weight exploit found while picking cells: with noise σ = 1 on long
  corridors every reference's relative error first grows above 1.
- Developing the oracle exposed a subtle bias: a trace that reads the step's
  discount g_t sees whether that transition terminated, which correlates it with
  the TD error under stochastic termination and moves the fixed point. The
  safety suite's random termination catches this. The oracle's network reads
  only (π, μ).

**Instruction changes.**

- The reference-rule sentence now says that RBIS and n-step returns with n > 4
  have no expression form (RBIS needs the whole remaining trajectory; n > 4
  needs more than four carries).
- G_t and w_t may depend only on the steps of the same episode from t to T, not
  on other episodes in the batch. The contract already tested this.
- "any library installed in `/app`" became "any Python package installed in
  the image": `/app` holds no libraries besides `rulelab`.
- Counterexamples must be acyclic MDPs with deterministic rewards, written as
  `{"cases": [...]}` in the format of `/app/rulelab/README.md`, and are checked
  with `rulelab.exact.check_case`.

**Changes made after measuring.**

- Calibration replaced two cells that no reference could learn (`lt-long`,
  `ctl-lt`); see Measurements.
- The `slow` fixture sleeps instead of computing, and it passed the CPU-time
  benchmark: a sleeping rule would have stretched grading to many hours. The
  contract now also limits the benchmark's wall-clock time (3 × 2 s), and each
  rule worker has a wall-clock account over all its calls (6 s per 16,000
  steps plus 300 s). The instruction already says "under two seconds", so it
  did not change.
- The oracle's draft paper claimed the two-sided bound
  ‖T Q − Q*‖ ≤ γ ‖Q − Q*‖ in control. Its own safety table refuted it (the
  lower side exceeds γ for the safe operator, and for Retrace(1) on a larger
  probe), so the oracle now proves the one-sided bound and reports the failure.
  This is a useful judge calibration case: a paper that claims the two-sided
  bound is wrong on the control item.

**Measurements.** See Measurements under Implementation for the fixture and
oracle runs. Oracle compute: meta-training 776 s on one core (rerun on
2026-12-08: 906 s on a loaded machine, bit-identical parameters), comparison
experiments 12 min, safety table 4 s, counterexample search about 2 min. The
oracle's learned rule beats the best tuned reference clearly on 1 of 7 large
instances in its own comparison (and ties it on a second) and on 2 of 10 quick
verifier cells.

**Deviations from the plan.** 3 training rungs and 2 held-out rungs per
family with 3 seeds instead of 5 × 6; no Monte Carlo safety tier; no GPU
adversarial search; no rerun of the submission's experiment commands; two
judges instead of three; a CPU-only verifier; references tuned on the same
seeds they are scored on (stage two reruns the stage-one winner on all three
seeds); the oracle was meta-trained on CPU for 13 minutes, not on an A100.

**Not verified.**

- Anything at GPU scale. The agent image (`jax[cuda12]` on CUDA 12.8) was
  never built or run, `rulelab.jax` was never run on a GPU, and nobody has
  checked whether 24 A100-hours can produce a rule that beats the tuned
  references.
- Neither Docker image was built. `tests/test.sh`, the sandbox users and the
  file permissions were exercised only through `--sandbox-user ""` runs on
  the host.
- The judges were never called. `scripts/calibrate_judges.py` exists but needs
  credentials. `harbor check` was not run for the same reason, so the task
  ratings are unassessed.
- A full (non-quick) grading was never run; its time is estimated.
- The per-worker wall-clock account has no test of its own.

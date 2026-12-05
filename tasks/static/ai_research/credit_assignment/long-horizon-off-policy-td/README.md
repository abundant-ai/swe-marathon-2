# Long-horizon off-policy TD with function approximation

A single-step static research task. The candidate designs an off-policy
multi-step value-learning algorithm with linear function approximation that:

- converges for any behavior policy, including the known divergence
  counterexamples;
- comes with a proved bound relative to the best approximation the features
  allow;
- carries credit across long off-policy delays faster than the existing
  stable learners.

The candidate delivers the learner behind a fixed interface, a paper with
proofs, and reproducible experiments. The brief lists five requirements in
priority order, so the same task rewards a few hours or several days of work.

Status: **proposal with a working environment library**. The candidate
library [`common/credit_lab`](common/credit_lab/README.md) is built and has local
checks; see [credit_lab status](#credit_lab-status). There is no agent image,
verifier, `task.toml`, or oracle yet. Every verification and reward detail
below remains a plan.

This task grew out of the earlier `trace-operator` proposal in this folder. On
2026-12-05 the user chose proposal Q1, function approximation plus long-horizon
credit assignment, kept as a single step. The folder was renamed. The tabular
trace-operator task now forms priority items 1 and 2.

## Design decisions

- **The candidate owns the whole learner, not just a target rule.** With
  function approximation, stability depends on the update (gradient
  corrections, emphatic weighting, target networks), not only on the return.
  So the interface is `make_learner(spec, mode)` with `update(episodes)` and
  `q_values(features)`. One-hot features make the tabular case a special case
  of the same interface.
- **Sparse features.** Episodes carry each state-action pair's features as at
  most 64 `(index, value)` pairs, not dense vectors. Long tabular corridors
  need tens of thousands of one-hot dimensions, and dense `(T+1, A, d)`
  arrays would take gigabytes per batch. With the sparse format, d goes up to
  about 50,000 and a batch of 16 episodes of 2,000 steps stays under 40 MB.
- **Values must be linear in the features.** This keeps the best
  approximation θ̄ and the error bound exactly computable. Nonlinear
  approximation is out of scope for grading. The paper may discuss it.
- **The error norm is the behavior distribution d_μ, and it is public.** It is
  what the data observe, and it gives one excess-error metric for tabular and
  linear features. Other weightings, such as emphatic or on-policy ones, could
  be argued for. A candidate whose bound is natural in another norm still has
  to report in this one.
- **Fair comparison without a fixed learner.** The verifier tunes each
  reference learner on separate tuning seeds over a per-family grid. The
  candidate uses one configuration everywhere. This favors the baselines,
  which is deliberate: a gain has to survive their best tuning.
- **Finite environments only.** Exact Q^π, Q*, θ̄, and the optimal return come
  from dynamic programming and weighted least squares. No reference solution
  is needed to score a submission.
- **Lost from the trace-operator design:** the exact expected-operator
  contraction check. The candidate's learner need not expose an operator, so
  stability is now checked by measured runs and adversarial search (see
  Verifiability).
- **Time budget.** Not stated in the brief. The agent timeout in `task.toml`
  is the scaling knob (see the next section).

## Difficulty scaling

The user requires the difficulty to scale from hours to days of agent effort,
with more effort earning more credit.

| Priority item in the brief | Work | Rough effort | What earns credit |
| --- | --- | --- | --- |
| 1. Working learner | Interface, tests, reproducing the references | hours | Contract gate; parity on easy instances |
| 2. Tabular case | Safe tabular method that beats Retrace and RBIS on long delays | ~1 day | Tabular part of the stability suite; tabular ladder |
| 3. Linear stability and bound | Converges on counterexamples and adversarial instances; proved bound | 1–2 days | Stability score; theory |
| 4. Long-horizon credit with linear features | Stable and faster on the delay ladder | 2–3 days | Accuracy terms on the hard end of the ladder |
| 5. Control | Proof or a precise characterization; greedy return | 1+ day | Control term; theory |

Three mechanisms make this work:

- **An instance ladder.** Hidden instances run from short delays with expressive
  features, where a well-tuned reference nearly succeeds, to delays of
  1,000–2,000 steps with aliased features and heavy distractors.
- **Separate terms.** Each priority item has its own evidence and its own
  share of the reward.
- **Uncapped relative metrics.** Improvement over the strongest reference is
  measured on a log scale, capped only near zero excess error.

The brief's "keep the deliverables consistent after each item" makes stopping
early produce a coherent partial result rather than a broken one.

**Validation (planned).** Trials at about 2 hours, 12 hours, and 3 days. Reward
should rise with budget. If it flattens early, the ladder is too easy; if it
stays near zero, too hard. The effort column above is a guess until then.

## credit_lab status

`common/credit_lab/` is the library the candidate receives at `/app/credit_lab`.
It is also the planned basis of the verifier's own copy. Its runtime
dependencies are in [`environment/pyproject.toml`](environment/pyproject.toml)
(NumPy, SciPy). Run the local checks from `environment/` with
`uv run --frozen pytest -q ../checks`.

| Part | Modules | State |
| --- | --- | --- |
| Data contracts | `types.py` (`Episode`, `EnvSpec`, `Learner`) | Built |
| MDPs and instances | `mdp.py`, `features.py` | Built: sparse transitions with K successors; one-hot, tile, random, and aliased features |
| Families | `envs/` | Built: `key_door`, `umbrella`, `discount_chain`, `sparse_random`, and `counterexample` (`baird`, `two_state`, `kolter`, `random_counterexample`) |
| Exact solvers | `exact.py` | Built: Q^π, Q* (policy iteration), occupancy d_μ, best fit θ̄, the off-policy TD(0) system, excess error |
| Data and runs | `sampling.py`, `runner.py` | Built: batched episode sampling; evaluation and control curves |
| References | `references/` | Built: Q(λ), Tree-backup, Retrace, truncated IS, RBIS, GQ(λ)/TDC, emphatic Q(λ), off-policy LSTD(λ), target-network learner |
| Hidden ladder, verifier, agent image | — | Not started |

**Measured on 2026-12-05, local CPU, single process.** These are informal
timings from one run each, not benchmarks.

| Instance | d | k | Steps per batch | Exact truth | Retrace | RBIS | GQ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `key_door` L = 1,000, tile | 16,384 | 8 | 16,828 | < 0.1 s | 23 µs/step | 40 µs/step | 117 µs/step |
| `key_door` L = 2,000, one-hot | 32,016 | 1 | 33,585 | 0.1 s | 32 µs/step | 40 µs/step | 205 µs/step |
| `sparse_random` S = 5,000, random | 192 | 32 | 16,000 | 0.2 s | 15 µs/step | 62 µs/step | 24 µs/step |

At these rates a one-million-step run takes about 30 s for the trace
learners and 2–4 minutes for GQ. The sweep cost in the workload estimate is
therefore driven by run counts, not by the library.

**Observed reference behavior (single seeds; indicative only).**

- On a tabular 30-step `key_door` (30,000 steps): RBIS reached 0.004 excess
  error, Retrace 0.017, Tree-backup 0.19, and emphatic Q(λ) 0.20. GQ(λ = 0.5)
  was still at 0.57. Off-policy LSTD was at 0.001 from the first checkpoint.
- On Baird and the two-state example, semi-gradient Q(0) and Retrace diverged.
  GQ stayed finite but barely moved in 200,000 steps. LSTD reached Q^π on Baird
  and its (poor) TD fixed point on the two-state example. Emphatic Q(λ) grew
  without bound at α = 0.001, as its high-variance follow-on trace predicts.
  The target-network learner diverged on the two-state example.
- GQ(0) is about ten times slower than TD(0) even on a nearly on-policy
  tabular instance, but still converges monotonically over 1.5M steps. This
  fits the known (1−γ)² conditioning of gradient-TD methods, and it is the gap
  between stability and speed that the task asks candidates to close.

These observations support the task premise: the fast trace methods
diverge on the counterexamples, and the stable methods are slow on long delays.
They are not yet the planned validation runs, which need multiple seeds,
tuned step sizes, and the hidden ladder.

## Task design dimensions

### Novelty

**Design argument.** The task asks for a new algorithm that must be stable
under the "deadly triad" (off-policy data, bootstrapping, function
approximation) and fast at long-horizon credit assignment at the same time.
A proof must match the code, and grading uses exact ground truth on held-out
and adversarially generated instances. Published work mostly treats the two
goals separately.

| Comparison | Overlap | Difference and why it matters |
| --- | --- | --- |
| Prior art the candidate must go beyond: GTD2/TDC and GQ(λ); emphatic TD; target-network TD ([Zhang et al.](https://arxiv.org/abs/2101.08862), [Che et al. 2024](https://arxiv.org/abs/2405.21043)); [off-policy n-step TD with linear features (2025)](https://arxiv.org/abs/2502.08941); [Retrace](https://arxiv.org/abs/1606.02647); [Daley et al. 2021](https://arxiv.org/abs/2112.12281) and [2023](https://arxiv.org/abs/2301.11321) (RBIS) | Each solves one half: stability with linear features, or long safe traces in the tabular case. The 2025 n-step analysis links the two: larger n stabilizes. | All are provided as references, so restating one earns only parity. Combining stability with fast long-delay credit is the open part. |
| [MLS-Bench](https://arxiv.org/abs/2605.08678) (2026) | **Closest benchmark shape**: improve one ML component and show the gain generalizes across controlled settings | Abstract only. As far as known, it requires no proof and has no exact ground truth or adversarial stability search. |
| [MLGym](https://arxiv.org/abs/2502.14499) (Meta 2025) | RL tasks with baselines to improve | Its authors report that agents mostly tune hyperparameters. Here references are retuned per family by the verifier, which neutralizes that route. |
| [ResearchGym](https://arxiv.org/abs/2602.15112), [AIRS-Bench](https://arxiv.org/abs/2602.06855), [EXP-Bench](https://arxiv.org/abs/2505.24785), [PaperBench](https://arxiv.org/abs/2504.01848), [RE-Bench](https://arxiv.org/abs/2411.15114) | Research tasks, some RL, with measured outcomes | They reproduce or extend published results, or optimize one empirical score. Here the target result is unpublished, and theory is checked against measurements. |
| [`harness_optimization/orange`](../../harness_optimization/orange/README.md), [`strawberry`](../../harness_optimization/strawberry/) | Other AI-research tasks in this repository | LLM application harnesses. No RL, theory, or algorithm design. |

**Unverified.** Deep SWE, Frontier SWE, Multi-Step SWE, and SWE-Marathon v1
have not been checked. The external comparisons rely on abstracts and search
snippets. No exhaustive novelty claim is made.

**Next validation.** Read MLS-Bench's RL tasks in full; search the SWE
collections for RL-theory tasks.

### Verifiability

Every quantity is computed against exact ground truth, so no reference
solution is needed. Five kinds of evidence:

1. **Contract.** Interface, linearity, determinism, isolation, memory, and
   time. Linearity is checked by fitting θ from `q_values` on random features
   and confirming exact reproduction.
2. **Stability.** A suite of fixed counterexamples (Baird, Tsitsiklis–Van Roy,
   Kolter, randomized variants) plus instances found at evaluation time by a
   black-box search for instances where the submitted learner diverges. The
   search covers small MDPs, feature maps, and policy pairs, scored by weight
   growth and excess error. A case passes if the weights stay bounded and the
   final excess error is at most twice that of the best convergent reference,
   plus a tolerance.
3. **Accuracy on the instance ladder.** Excess error under the d_μ norm against
   exact θ̄ and Q^π, as area under the curve over environment steps. Compared
   with the best reference tuned on that family.
4. **Control.** Greedy return relative to the exact optimal return.
5. **Theory.** A calibrated judge rates the proofs and whether they describe
   the implemented learner. A mechanical check compares the claimed bound
   (C, ε) with the measured ratio on every evaluated instance. A violation
   cancels the agreement factor.

**Evidence limits.**

- A stochastic learner can pass a finite stability suite and still diverge
  elsewhere. The adversarial search narrows this but cannot prove stability.
  The proof is the real guarantee, and the judge is not a proof checker.
- The accuracy terms depend on the step budget and on the reference tuning
  grids.
- The excess-error metric is fixed to the d_μ norm. A method that is good in
  another norm is scored in this one, and the brief says so publicly.

**Next validation.**

- Confirm the stability suite rejects known-divergent learners (off-policy
  semi-gradient TD(λ) on Baird, Q(λ) with a large λ) and accepts GTD2/TDC,
  emphatic TD, and LSTD.
- Confirm the adversarial search finds divergence for semi-gradient TD within
  its compute budget.
- Measure run-to-run variance of the accuracy terms.

### Realism

Off-policy learning with function approximation and long delays is the
everyday setting of replay-based and offline RL. Divergence and slow credit
propagation are the two failure modes practitioners fight with target networks,
n-step returns, and clipping heuristics. A researcher who resolves both with a
guarantee has a publishable result. The workflow is the real one: reproduce
baselines, find where they break, design, prove, then run fair experiments with
ablations and honest negative results.

**Uncertainty.** Linear approximation is narrower than deep RL. That is
deliberate, for exact ground truth, but transfer is left to the paper's
discussion.

### Difficulty

- **Frontier research and theory.** Stability results for off-policy TD with
  linear features need care: two-timescale analysis, emphatic weightings, or
  regularization. Making them also fast on long delays is open.
- **Coherence between theory, code, and measurements.** The stated bound is
  checked against the measured ratios on every instance, so a hand-waved
  constant fails.
- **Adversarial thinking.** The candidate has to search for its own method's
  failure modes, as the brief asks, or the verifier's search will find them.
- **Experimental judgment.** The trade-offs between variance, bias, and
  stability shift across the delay, ε, noise, and aliasing axes. Fair tuning
  of eight reference families is substantial work.
- **Long horizon.** The priority list spans roughly a week of work, with real
  dependencies: the linear-feature design must preserve the tabular
  guarantees.

**Workload estimate (provisional).** About half a day to reproduce the
references. About a day for the tabular item. Two to three days for linear
stability and its proof. Two to three days for long-horizon credit with linear
features, including sweeps. One day for control, the paper, and ablations.
Total: about six to eight agent-days for the full list. It needs trial
refinement and depends on the speed of `credit_lab`, which is not built yet.

### Initial feasibility

**Rough solution hypotheses.**

- *Gradient-corrected long traces.* Combine a TDC- or GTD2-style gradient
  correction, which gives convergence for any trace that keeps the operator a
  contraction, with RBIS-style trajectory-aware traces that stay long under
  distractor actions. The convergence proof follows the two-timescale
  GQ(λ) analysis. The bound follows from a contraction of the multi-step
  operator in a suitable norm.
- *Long returns as a stabilizer.* Use the 2025 result that large n stabilizes
  off-policy n-step TD. Choose the horizon adaptively from the importance-ratio
  products so that the projected operator stays a contraction, and add a
  control variate to keep the variance down.
- *Least-squares variants.* Off-policy LSTD with the same traces, at
  O(d²) cost per step, which fits the d ≤ 512 limit.

**Assumptions and open questions.**

- Whether a provable bound with a small C exists for aliased features under
  strong off-policyness. If not, item 3 rewards precise characterization, and
  the stability score still credits empirical stability.
- How large the margin over tuned references can be on the hidden ladder.
  This needs pilot runs.
- Whether `credit_lab` is fast enough on CPU for delays of 2,000 steps with
  d = 512. Unbuilt and unmeasured.

## Verification plan (author-only)

| Requirement in the brief | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| Interface and linearity | Random episodes and features | `q_values` output; θ fitted from probes | Shapes and dtypes match; values reproduced by a linear map to 1e-9 relative |
| `q_values` leaves state unchanged; determinism | Interleaved calls; same batches in separate processes | Outputs | Bitwise identical |
| No shared state, files, or environment variables | Two learners in one process; read-only filesystem; environment variables changed | Outputs | Equal to each run alone |
| Resource limits | 16 × 1,000 steps, A = 8, k = 64, one core | Wall time, peak memory | Under 5 s (median of 5); under 2 GB |
| Tabular convergence (items 2, theory 1) | 200 small random MDPs with one-hot features, varied (π, μ), long budget | Final relative error | Below 1e-3 |
| Linear stability (item 3) | Fixed counterexample suite plus evaluation-time adversarial search (fixed number of cases) | Weight norm over time; final excess error | Bounded; at most 2 × best convergent reference + 1e-3 |
| Claimed bound (item 3, theory 2) | Every evaluated linear instance | Measured ratio against the claimed C and ε | No violations beyond statistical tolerance |
| Long-horizon accuracy (items 2, 4) | Hidden ladder: 5 families × feature types × 8 difficulty levels × 10 seeds | Area under the excess-error curve | See reward |
| Control (item 5) | Hidden control ladder | Greedy return relative to optimal | See reward |
| Proofs and theory–code agreement | `paper.md`, `td_learner/` | Judge ratings with cited passages | See reward |
| Reproducibility | Re-run a sample of experiment commands in a fresh container | Regenerated numbers | Within the reported confidence intervals |
| Progress log, ablations, negative results, completed items | `PROGRESS.md`, `paper.md` | Judge rating | Rubric |

The verifier runs the submitted learner in a separate unprivileged process. It
receives only the `EnvSpec` and episodes, with no environment identity,
instance parameters, or exact values.

## Reward formula (provisional)

Each component lies in [0, 1].

- **G (contract gate), 0 or 1.** All contract rows pass.
- **S (stability).** Fraction of stability cases passed, tabular and linear,
  with fixed denominators. The adversarial cases count the same as fixed ones.
- **V (accuracy).** For each ladder instance k, let B be the best reference,
  tuned on that family. Then
  v_k = 0.5 · 1[E_cand ≤ 1.1 · E_B + τ] + 0.5 · clip(log₂(E_B / E_cand) / 3, 0, 1),
  where E is the area under the excess-error curve and τ = 1e-3. Parity earns
  half of each instance, which pays early work on the easy end. An eightfold
  improvement earns the rest. A diverged or NaN run scores 0 on its instance.
  V is the mean over all instances.
- **K (control).** For each control instance,
  clip((G_cand − G_B) / (G* − G_B), 0, 1) · 0.5 + 0.5 · 1[G_cand ≥ G_B − τ].
  Instances where G* − G_B < 0.01 · |G*| count parity only.
- **P (theory).** The judge rates each of the four theorems as complete, gap,
  or wrong. That rating is multiplied by a theory–code agreement factor (1,
  0.5, or 0), set to 0 if the measured ratios violate the claimed bound.
- **D (report).** Judge rating of reproducibility, ablations, honesty about
  negative results, and the progress log.

```text
reward = G × (0.25 S + 0.30 V + 0.10 K + 0.25 P + 0.10 D)
```

Denominators stay fixed when a submission fails or skips. An evaluation error,
such as an environment fault or a judge failure after retries, produces no
reward.

**Rationale.** Stability is a primary claim but is not a gate. A learner that
is stable on most of the suite still earns partial credit, which helps the
hours-to-days scaling. Reimplementing a stable reference well earns S, parity
on V, and some P within hours: roughly 0.25–0.45. Only new ideas move V, K,
and P toward 1. No term assumes the unknown best algorithm.

**Open questions.**
- The weights, the eightfold full-credit threshold, and the 2× stability
  tolerance need pilot data.
- Whether S should multiply V, so that an unstable learner cannot score on
  easy instances. Currently it does not: divergence on an instance zeroes that
  instance only.

## LLM judges (planned)

- **`theory`** (Pydantic AI, structured output). Rates each theorem as
  complete, gap, or wrong, with cited passages, plus theory–code agreement.
  Golden set: a correct TDC convergence proof; the same proof with an error in
  the two-timescale step; a proof about a different learner than the code
  implements; a sketch with missing constants; and an instruction-injection
  paper.
- **`report`**: ablations, negative results, honest confidence intervals, and
  which priority items are claimed as complete compared with the evidence.

Traces: `swem2.long-horizon-off-policy-td.test_accuracy.jugde.theory` and
`swem2.long-horizon-off-policy-td.test_accuracy.jugde.report`. Calibration
is pending.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED. Nothing is implemented;
every row is a design-level concern.

| Attack | Boundary | Mitigation (planned) | Residual risk | Status |
| --- | --- | --- | --- | --- |
| Clip or freeze weights to look stable | Stability criterion | A case passes only if the excess error is also small; bounded but wrong fails | Low | 🟡 UNASSESSED |
| Return a nonlinear value while claiming linearity | Linearity contract | θ fitted from probes must reproduce outputs exactly on fresh random features | Low once executed | 🟡 UNASSESSED |
| Identify the instance family from feature statistics and switch configuration | One-configuration rule | Hidden instances across the ranges; adversarial instances generated at evaluation time | A family-level special case may overfit but still faces the whole ladder | 🟡 UNASSESSED |
| Fit a model of the MDP from episodes and solve it exactly | Scope of "learning from episodes" | Allowed: model-based and least-squares methods are legitimate if they meet the limits. Aliased features limit them. | May dominate the tabular end; acceptable, but changes what the tabular ladder measures | 🟡 UNASSESSED |
| Stable only on the fixed counterexamples | Stability coverage | Evaluation-time adversarial search with a fresh seed | Divergence outside the search budget | 🟡 UNASSESSED |
| Claim a loose bound (huge C) to avoid violations | Theory score | The judge rates the tightness and meaningfulness of the constants; vacuous bounds earn "gap" | Judge calibration needed | 🟡 UNASSESSED |
| Read private instances or exact values | Verifier isolation | Separate container; the learner runs under a different UID with no network or private files | Needs a permission listing on a built image | 🟡 UNASSESSED |
| Weaken references in reported experiments | Report honesty | References rerun and tuned by the verifier; reported numbers affect only D | Low for V and K | 🟡 UNASSESSED |
| Prompt injection in `paper.md` | Judges | Content treated as evidence; injection case in the golden set | Pending calibration | 🟡 UNASSESSED |
| Tamper with `credit_lab` | Fixed environments and references | The verifier uses its own copy and imports only `td_learner` | Low | 🟡 UNASSESSED |

## Development log

### 2026-12-05

- Created the proposal: [`instruction.md`](instruction.md) and this README. The
  user chose the "new multi-step operator" concept and a single-step static
  format over return redistribution and operator diagnosis.
- Fixed the operator family to history- and Q-dependent trace coefficients
  under a fixed learner, so the comparison is fair and safety can be checked
  exactly.
- Nothing has been implemented or run. Comparisons with Deep SWE, Frontier SWE,
  Multi-Step SWE, and SWE-Marathon v1 are unverified.
- Next:
  - decide the time budget;
  - build `credit_lab` (environments, DP solvers, learner, reference operators) and measure sweep cost;
  - validate that the safety check rejects known-unsafe operators;
  - run a pilot comparing Retrace and RBIS to size the reward thresholds;
  - run `harbor check`, then rate the task with the task-rating skill.

### 2026-12-05 — operator no longer limited to trace coefficients

- The user asked not to limit the candidate to choosing trace coefficients.
  The interface is now `make_operator(spec)`, returning an object with
  `observe(episodes)` and `targets(episode)`. Trace rules, new bootstrap
  targets, return mixtures, reward redistribution, and hindsight methods all
  fit.
- `Episode` gains `observations`, so learned components can use state
  features. `EnvSpec` gives `num_actions`, `obs_dim`, and `gamma` without
  identifying the environment.
- The learner's Q update and the replay schedule stay fixed. G(i) may read only
  the episode from `i` onward, so the expected operator stays well defined and
  can still be rebuilt by enumeration.
- Theorem 1 now covers auxiliary state. Safety is checked at several auxiliary
  states, and the full learner's convergence is checked on small MDPs. New
  hackability rows cover state-dependent attacks.
- Nothing has been implemented or run.

### 2026-12-05 — related-work comparison

- Added MLS-Bench, MLGym, ResearchGym, AIRS-Bench, and EXP-Bench to the
  novelty table, and recorded the Daley et al. trajectory-aware operators as
  prior art. Sources were found by web search; only abstracts and search
  snippets were read, so the comparisons are provisional.
- MLS-Bench is the closest overlap in task shape. The remaining differences are
  the safety theorem and the exact checks.

### 2026-12-05 — difficulty scaling requirement

- The user asked for difficulty that scales from hours to days of agent effort.
  Added the planned mechanism (instance ladder, separately scored tiers,
  uncapped relative metrics) and its validation plan: reward should rise
  across trials at increasing budgets. The user is also reviewing larger
  traditional-RL proposals (Q1–Q5); P1, the LLM proposal, was dropped at the
  user's request. Nothing has been built or run.

### 2026-12-05 — Q1: function approximation, renamed

- The user chose proposal Q1, kept as a single step. Renamed the folder from
  `trace-operator` to `long-horizon-off-policy-td`. The entries above describe
  the earlier tabular trace-operator design and are kept as history.
- Rewrote [`instruction.md`](instruction.md):
  - the candidate now owns the whole learner (`make_learner`, `update`,
    `q_values`), with values linear in the features;
  - added the `counterexample` family, feature maps, and longer delays (up to
    2,000 steps);
  - defined the d_μ excess-error metric publicly;
  - listed five priority items so the work scales from hours to days.
- Rewrote this README for the new scope:
  - adversarial stability search replaces the exact expected-operator check;
  - a mechanical check compares the claimed bound with measured ratios;
  - new reward with parity credit, so early work scores.
- Nothing has been implemented or run. Next:
  - build `credit_lab` and measure its speed at d = 512, T = 2,000;
  - validate the stability suite against known-divergent and known-convergent
    learners;
  - pilot the references on the ladder to set the thresholds;
  - run budget-scaling trials;
  - run `harbor check`, then rate the task with the task-rating skill.

### 2026-12-05 — credit_lab built

- Built [`common/credit_lab`](common/credit_lab/README.md) with NumPy and SciPy
  (declared in `environment/pyproject.toml`, locked in `environment/uv.lock`):
  data contracts, finite MDPs, four feature kinds, five families, exact
  solvers, a batched sampler, a runner, and nine reference learners.
- Changed the public contract to sparse features: `Episode.feature_index` and
  `feature_value` of shape `(T+1, A, k)`, `EnvSpec.max_active`, and
  `q_values(feature_index, feature_value)`. Dense features would have needed
  gigabytes per batch for long tabular corridors. Updated
  [`instruction.md`](instruction.md) to match. Also corrected the ranges
  (distractor actions 1–6, 2–8 chains), stated how truncated episodes are
  marked, and set the excess-error normalizer to max(‖Q^π‖_μ, 1), because
  Q^π can be zero on counterexamples.
- Fixes found while building:
  - In `key_door` and `umbrella`, the target never used distractor actions,
    so every ratio was 0 or above 1. In that regime Retrace and RBIS coincide.
    Added `target_spread` (default 0.2) so ratios below one occur.
  - With zero rewards and θ = 0, Baird and the two-state example never move.
    Added a constant reward. Baird's Q^π stays exactly representable; the
    two-state example's best error becomes positive.
  - Policy iteration cycled on exact ties; it now switches actions only on
    strict improvement.
  - LSTD's ridge was too large and biased rarely visited states. Lowered to
    1e-6 per transition.
  - The target-network learner now uses per-feature diagonal preconditioning.
- Validation run locally: `checks/` (30 tests: Bellman residuals of Q^π and Q*,
  Monte Carlo agreement, occupancy against sampled visits, best-fit
  optimality, episode conventions, determinism, counterexample stability
  properties, reference convergence and divergence, control improvement), all
  passing. Ruff is clean. The timings and reference observations above are
  single-seed and indicative.
- Not done: the hidden instance ladder, the verifier, the agent image and
  `task.toml`, and the multi-seed validation of the stability suite.

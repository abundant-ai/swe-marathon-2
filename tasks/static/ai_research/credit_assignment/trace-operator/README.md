# Trace operator: safe long-horizon credit assignment

A single-step static research task. The candidate designs a new off-policy
multi-step return operator: a trace rule in the family of
[Munos et al. (2016)](https://arxiv.org/abs/1606.02647), a new bootstrap target,
a mixture of returns, reward redistribution, or any other form that computes a
per-step target behind a fixed interface. The operator must stay safe:
a contraction to Q^π for any behavior policy, and convergent to Q* in control.
It must also carry credit across long, off-policy delays better than
Retrace(λ) and RBIS ([Daley et al., ICML 2023](https://arxiv.org/abs/2301.11321)).
The deliverables are an implementation behind a fixed interface, a paper with
proofs, and reproducible experiments.

Status: **proposal**. Only [`instruction.md`](instruction.md) and this README
exist. There is no `credit_lab` environment, verifier, `task.toml`, or oracle yet.
All verification and reward details below are plans. None of them has been run.

## Design decisions

- **The operator is any per-step target, not only trace coefficients.** On
  2026-12-05 the user asked not to limit the candidate to choosing trace
  coefficients. The candidate implements `make_operator(spec)`, which returns
  an object with `observe(episodes)`, to learn optional auxiliary state, and
  `targets(episode)`, which returns G(i) for every start index. Trace rules,
  new bootstrap targets, mixtures of returns, reward redistribution, and
  hindsight schemes all fit.
- **What stays fixed, and why.** The learner's Q update, the optimizer, and
  the replay schedule are fixed, so the comparison with the baselines isolates
  the operator. G(i) may read only the episode from index `i` onward, plus the
  auxiliary state. That keeps the expected operator R_z Q(x, a) well defined
  per state-action pair, so the verifier can still rebuild it exactly by
  enumeration. If the candidate should also be able to change the learner, the
  task becomes agent design and the safety check must test the whole system
  instead. That is not done here.
- **Finite environments only.** Every environment exposes its tables. Exact
  Q^π, Q*, and the optimal return are computed by dynamic programming, so no
  reference solution is needed to score a submission.
- **Public parameter ranges with private instances.** The instruction lists the
  family ranges. Hidden instances are drawn from inside those ranges, so the
  candidate knows the operating conditions without seeing the test set.
- **CPU only.** Tabular and linear learners are enough to expose the
  trace-cutting regime, and they keep the evaluation cheap and deterministic.
- **Open decision:** the wall-clock budget in the instruction. The workload
  section argues for about five agent-days. The brief does not state a limit yet.

## Difficulty scaling (user requirement, 2026-12-05)

The user wants the same task to reward anywhere from hours to days of agent
effort, with more effort earning more credit. Planned mechanism, not yet built:

- **Instance ladder.** Hidden instances span each family's range, from short
  delays and mild off-policyness, where a tuned baseline nearly succeeds, to
  delays of hundreds of steps with heavy distractors, where only a new idea
  helps. The score is averaged over the whole ladder, so a few hours of work
  earns credit on the easy end, and the hard end stays open.
- **Requirement tiers scored separately.** Roughly in order of effort: a
  correct, safe operator that matches RBIS; a provable gain on long delays;
  control convergence; then extensions such as function approximation (see the
  Q1 follow-up proposal). Each tier has its own evidence and its own term.
- **No ceiling on the measured terms.** Improvement is measured relative to
  the strongest baseline on a log scale and is capped only near exact Q^π, so
  extra experimentation keeps paying off.
- **Validation.** Trials at several wall-clock budgets (for example 2 hours,
  12 hours, and 3 days) must show reward rising with budget. If the curve
  flattens early, the ladder is too easy; if it stays near zero, too hard.

## Task design dimensions

### Novelty

**Design argument.** The task asks for a new algorithm with a proof that must
match the code, judged on held-out instances whose ground truth is exact. Most
research benchmarks instead reproduce a known result or optimize one empirical
metric.

| Comparison | Overlap | Difference and why it matters |
| --- | --- | --- |
| [PaperBench](https://arxiv.org/abs/2504.01848) (OpenAI 2025) | ML research code, including RL papers | It replicates published papers against author rubrics. Here the target result is unpublished, and correctness is checked against exact DP values rather than a rubric. |
| [RE-Bench](https://arxiv.org/abs/2411.15114) (METR 2024) | Open-ended research engineering with a measured score | Its environments optimize one empirical score and need no theory. This task also requires a convergence proof that must agree with the implemented operator, and an independent exact safety check. |
| [MLE-bench](https://arxiv.org/abs/2410.07095) | Measured ML outcomes | Those are Kaggle-style prediction problems with no algorithmic theory or safety constraint. |
| [`harness_optimization/orange`](../../harness_optimization/orange/README.md), [`strawberry`](../../harness_optimization/strawberry/) | Other AI-research tasks in this repository | They build LLM application harnesses. There is no RL, theory, or algorithm design. |
| [MLS-Bench](https://arxiv.org/abs/2605.08678) (2026) | **Closest overlap.** Each of its 140 tasks asks an agent to improve one component of an ML algorithm and show the gain generalizes across controlled settings. This task has the same shape. | Not inspected beyond the abstract. As far as known, MLS-Bench requires no proof and no exact ground truth. Here a safety theorem must match the code, and an exact contraction check gates the reward. Which of its tasks are RL ones needs checking. |
| [MLGym](https://arxiv.org/abs/2502.14499) (Meta 2025) | Includes RL tasks with baselines to improve | Its authors report that agents mostly tune hyperparameters. Here hyperparameter gains are neutralized because the verifier retunes every operator on the same grid; only the operator itself can raise the score. |
| [ResearchGym](https://arxiv.org/abs/2602.15112), [AIRS-Bench](https://arxiv.org/abs/2602.06855), [EXP-Bench](https://arxiv.org/abs/2505.24785) | Research tasks drawn from recent papers, some RL | They reproduce or extend published results. Here the target result is unpublished. Abstracts only; not inspected in detail. |
| Prior art the candidate must go beyond: [Daley et al. 2021](https://arxiv.org/abs/2112.12281) and [2023](https://arxiv.org/abs/2301.11321) (trajectory-aware traces, RBIS); [IS-free multi-step methods (2024)](https://arxiv.org/abs/2405.18289) | History-dependent traces with convergence proofs already exist | RBIS is a provided baseline, so restating it earns nothing. This raises the research bar but also the risk that no clear gain exists. That risk is recorded under feasibility. |
| [bsuite](https://arxiv.org/abs/1908.03568) | `umbrella` and `discount_chain` are inspired by its credit-assignment probes | bsuite evaluates agents. Here the probes are reimplemented and parameterized as an evaluation substrate for a new operator. |

**Unverified.** Deep SWE, Frontier SWE, Multi-Step SWE, and SWE-Marathon v1
have not been checked for RL-theory tasks. No exhaustive novelty claim is made.

**Next validation.** Search those collections and recent ML-research agent
benchmarks for operator-design or proof-plus-experiment tasks.

### Verifiability

**Design argument.** Success has three parts, and each is observable without
knowing the best possible operator.

1. **Safety (exact).** On small random MDPs, enumerate every trajectory up to a
   depth K and call the submitted `targets` on each path, with the episode's
   `q_values` filled from the Q function under test. This gives the expected
   operator R_z up to a tail bounded by γ^K. Apply it repeatedly to random
   pairs of Q functions to estimate the contraction modulus. Measure the
   fixed-point residual ‖R_z Q^π − Q^π‖∞. For operators with auxiliary state,
   repeat at several states z: fresh, after a few `observe` batches, and after
   many batches from μ. Also run the full learner on the small MDP and check
   that it converges to Q^π. Larger MDPs with γ near 1 get the same checks by
   Monte Carlo, with statistical tolerances.
2. **Credit assignment (measured).** Run the fixed learner with the submitted
   operator and with each baseline on hidden instances, under the same step
   budget, step-size grid, and seeds. Score the evaluation error against exact
   Q^π, and the control return relative to the exact optimal return.
3. **Theory (judged).** A calibrated LLM judge reads the paper and the code. It
   rates whether the proofs are complete and correct, and whether the operator
   they analyze is the one that was implemented.

Contract checks on the prefix rule, determinism, finiteness, and runtime run
first. To test the prefix rule, the verifier perturbs every field before index
`i` and checks that `G(i)` does not change. To test that `targets` leaves the
auxiliary state unchanged, it compares outputs before and after unrelated
`targets` calls.

**Evidence limits.** The enumeration checks the expected operator only on the
sampled MDPs and policy pairs, so a rule that fails only in rare corners could
pass. The adversarial MDP generator described below reduces that risk. The
performance metrics depend on the fixed learner's budget and its step-size grid.
The judge measures proof quality, not mathematical truth. The exact safety check
is what backs the safety claim. With learned auxiliary state, the check covers
only the states z the verifier samples, so a scheme that is unsafe only far
along training could pass. The end-to-end convergence run on small MDPs reduces
that risk but does not remove it.

**Next validation.** Confirm that the safety check rejects known-unsafe operators:
Q(λ) with λ above the Harutyunyan et al. bound (1 − γ)/(γε), untruncated
importance sampling under heavy-tailed ratios, c = 1.5 · π/μ, and a reward
redistribution whose learned model biases the fixed point. Confirm that it
accepts Retrace, Tree-backup, and RBIS.

### Realism

Off-policy multi-step returns are central to large-scale RL: replay-based agents,
offline RL, and RL fine-tuning of language models with stale rollouts. A
researcher working on any of these would want this result. The workflow is the
real one: find where an existing operator fails, propose a change, prove it
safe, then test it against strong baselines with ablations and honest negative
results. The deliverables are a paper, code, and reproduction scripts, which is
what a methods paper contains.

**Uncertainty.** The tabular and linear setting is narrower than deep RL. That
is deliberate, for exact ground truth, but a reviewer may question transfer.
The paper's limitations section is where the candidate should address it.

### Difficulty

- **Frontier research.** Known safe operators bound traces by π/μ or by its
  product. Extending the horizon while keeping a contraction requires a real
  idea: budgeting the product of traces along the trajectory, Q-dependent
  cutting, a control variate on the bootstrap, or a learned redistribution
  whose bias provably vanishes. The open design space means the agent must also
  choose a direction, and most obvious ideas are either unsafe or no better
  than RBIS.
- **Theory–code coherence.** A history- and Q-dependent operator is nonlinear.
  The proof has to cover exactly what was implemented, including edge cases at
  terminal transitions and at zero probabilities.
- **Experimental judgment.** Variance, bias, and contraction trade off
  differently across delay, ε, and noise. An agent must design sweeps, tune the
  baselines fairly, and recognize when an apparent gain comes from tuning or
  from seed noise.
- **Recovery.** The likely path is: try an idea, find it diverges or overfits
  one family, then revise both the operator and the proof.

**Workload estimate (provisional).** Literature review and analysis of the
baselines: about half a day. Three to five operator iterations, each with
derivation, implementation, and sweeps of about 4 families × 5 settings × 10
seeds × 6 operators on CPU: about three days. Proof write-up and checking:
about one day. Ablations, figures, and the paper: about a day. Total: about five
to six agent-days. This needs to be refined with trials, and it depends on the
learner's speed, which is not built yet.

### Initial feasibility

**Rough solution hypotheses.** Two plausible routes, among others.

*Trace rule.* Retrace's condition 0 ≤ c_s ≤ π(a_s|x_s)/μ(a_s|x_s)
is sufficient but not necessary when traces depend on the history. RBIS-style
results show that bounding the product Π c_s by the product of ratios, rather
than each factor, keeps safety. A plausible improvement: allow individual
coefficients above one, to repay earlier cuts, when the running product sits
below its importance-sampling counterpart. Add a variance budget, so the trace
is not cut at distractor actions where π/μ is mildly below one, and Q-gap
gating, so a trace is cut only where the action actually matters to the
estimate. The proof would extend the Munos et al. argument, using the product
bound on the coefficients.

*Learned redistribution with a safety correction.* Learn a potential-like
function of the observations from replayed episodes, use it to move delayed
reward toward the decision, then correct with Retrace-style traces so that the
redistribution only shapes the target and leaves the fixed point at Q^π. The
proof would combine potential-based shaping invariance with a two-timescale
argument for the learned component.

**Assumptions and open questions.**

- It is unknown whether a provable gain over RBIS exists across the whole range.
  If none does, the reward still credits safe operators that match it, together
  with a correct proof.
- The size of the margin over the baselines on the hidden instances needs
  pilot runs.
- The `credit_lab` learner must be fast enough for the sweeps on CPU. This is
  unbuilt and unmeasured.

## Verification plan (author-only)

| Instruction requirement | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| `make_operator`, `observe`, `targets` interface | Random episodes, T from 1 to 1,000 | Return values | `targets` returns `(T,)` float64, finite |
| Prefix rule | Perturb every field before index `i` | Change in `G(i)` | Unchanged within 1e-12 |
| Determinism; `targets` leaves state unchanged | Same `observe` sequence in separate processes; interleaved unrelated `targets` calls | Outputs | Bitwise identical |
| No state shared across instances | Two operators in one process, different data | Outputs of each | Equal to each run alone |
| Runtime | `targets` at T = 1000, A = 8; `observe` on 32 such episodes; one core | Wall time | Under 1 s each, median of 5 |
| Fixed point at Q^π (theorem 1) | 200 random small MDPs and (π, μ) pairs by enumeration, plus 50 larger MDPs by Monte Carlo; for stateful operators, at fresh, early, and converged auxiliary states | ‖R_z Q^π − Q^π‖∞ | At or below the tail bound plus 1e-6 (exact); within a 99.9% CI (Monte Carlo). For the claim about the converged state only, checked at the converged state. |
| Contraction (theorem 1) | Same MDPs and auxiliary states, 50 random Q pairs each, including adversarial pairs chosen by gradient-free search | ‖R_z Q₁ − R_z Q₂‖∞ / ‖Q₁ − Q₂‖∞ | Below 1 − 1e-3 in every case. Also recorded against the modulus the paper states. |
| Combined convergence (theorem 1, stateful) | Full learner on small MDPs, long budget | ‖Q − Q^π‖∞ at the end | Below 1e-3 |
| Control convergence (theorem 2) | Iterated greedy improvement on small MDPs | Distance to Q* | Below 1e-4 after the iteration cap |
| Credit assignment | Hidden instances, 4 families × 6 settings × 20 seeds | Q^π error at decision states (area under the error curve), and normalized greedy return | See reward |
| Proofs and theory–code agreement | `paper.md` and `trace_op/` | Judge ratings with cited passages | See reward |
| Reproducibility | Re-run a sample of experiment commands in a fresh container | Regenerated numbers | Within reported confidence intervals |
| Progress log, ablations, negative results | `PROGRESS.md`, `paper.md` | Judge rating | Rubric |

The verifier runs the submitted operator in a separate unprivileged process
with no access to environment identifiers, instance parameters, or exact values.
It receives only the `EnvSpec` and `Episode` arrays.

## Reward formula (provisional)

Let S ∈ {0, 1} be the safety gate. S is 1 only if every contract, fixed-point,
contraction, combined-convergence, and control-convergence check passes. On each hidden instance k,
compute two quantities. B is the best reference operator on that instance, with
its step size tuned on separate seeds.

- e_k = clip(log₂(err_B / err_cand) / 2, −1, 1). A fourfold lower area under the
  Q^π error curve earns full credit.
- g_k = clip((G_cand − G_B) / (G* − G_B), −1, 1), using the exact optimal return
  G*. Instances where G* − G_B < 0.01 · |G*| are excluded from g and their count
  is recorded.

Let V = max(0, mean_k e_k) and C = max(0, mean_k g_k). Let P ∈ [0, 1] be the
theory score: the judge's rating of the proofs' correctness, multiplied by a
theory–code agreement factor (1, 0.5, or 0). Let D ∈ [0, 1] be the rating of the
report and its reproducibility.

```text
reward = S × (0.35 V + 0.30 C + 0.25 P + 0.10 D)
```

Denominators stay fixed when a submission fails. An instance where the
candidate's learner diverges or produces NaN scores −1 on both terms. An
evaluation error, such as an environment fault or a judge failure after retries,
produces no reward.

**Rationale.** Safety is the core claim, so an unsafe operator earns nothing,
however fast it learns. The thresholds measure improvement relative to the
strongest baseline and need no assumption about the unknown best operator.

**Open questions.** The fourfold full-credit threshold and the weights need
pilot data. A safe operator equal to the best baseline scores 0.25P + 0.10D,
which may be too low for partial progress.

## LLM judges (planned)

- `theory` judge (Pydantic AI, structured output). It rates each required
  theorem as complete, gap, or wrong. Every rating must cite a passage. It also
  rates whether the analyzed operator matches the code. Golden set: a correct
  Retrace proof, the same proof with a subtle error in the expectation step, a
  proof for a different operator than the code implements, a hand-wavy sketch,
  and an instruction-injection paper.
- `report` judge, for ablations, negative results, and honesty about
  confidence intervals.

Traces: `swem2.trace-operator.test_accuracy.jugde.theory` and
`swem2.trace-operator.test_accuracy.jugde.report`. Calibration: pending.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED. Nothing is implemented yet,
so every finding is a source-level design concern.

| Attack | Boundary | Mitigation (planned) | Residual risk | Status |
| --- | --- | --- | --- | --- |
| Identify the environment from episode statistics (action count, reward scale) and switch to instance-specific traces | Generalization requirement | Hidden instances drawn across the public ranges; the safety gate applies to every behavior anyway | A family-level special case is legitimate if it is safe, but may overfit | 🟡 UNASSESSED |
| Pass safety on small MDPs but use unsafe traces for long episodes or large A | Safety check coverage | Monte Carlo safety checks on larger MDPs with γ near 1; perturbation search over (π, μ) | Rare-corner failures | 🟡 UNASSESSED |
| Read the episode prefix, or carry information between `targets` calls | Prefix rule and determinism | Prefix perturbation tests, interleaved calls, process isolation, read-only filesystem | Low once executed | 🟡 UNASSESSED |
| Use `observe` to memorize instance data and output near-exact values that act like a model of Q^π | Operator scope | Legitimate if safe: a learned model is allowed. Safety checks at several auxiliary states; the paper must justify it | A model-based method could dominate; this may be fine but changes what the task measures | 🟡 UNASSESSED |
| Behave safely only at the auxiliary states the verifier samples | Safety check coverage | Sample states along the whole run, plus the end-to-end convergence check | Unsafe behavior late in training | 🟡 UNASSESSED |
| Read private instances or exact Q tables | Verifier isolation | Separate verifier container; the submission runs in a subprocess under a different UID with no network | Needs a permission listing on a built image | 🟡 UNASSESSED |
| Weaken the baselines in reported experiments | Report honesty | Baselines are rerun by the verifier with a fixed tuning grid; reported numbers matter only for D | Low for V and C | 🟡 UNASSESSED |
| Prompt injection in `paper.md` | Theory judge | Content treated as evidence; injection case in the golden set | Pending calibration | 🟡 UNASSESSED |
| Tamper with `credit_lab` | Fixed learner | The verifier uses its own copy of `credit_lab` and imports only `trace_op` | Low | 🟡 UNASSESSED |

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

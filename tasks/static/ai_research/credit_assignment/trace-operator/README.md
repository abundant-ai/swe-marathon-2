# Trace operator: safe long-horizon credit assignment

A single-step static research task. The candidate designs a new trace-coefficient
rule for the general off-policy multi-step operator of
[Munos et al. (2016)](https://arxiv.org/abs/1606.02647). The rule must stay safe:
a contraction to Q^π for any behavior policy, and convergent to Q* in control.
It must also carry credit across long, off-policy delays better than
Retrace(λ) and RBIS ([Daley et al., ICML 2023](https://arxiv.org/abs/2301.11321)).
The deliverables are an implementation behind a fixed interface, a paper with
proofs, and reproducible experiments.

Status: **proposal**. Only [`instruction.md`](instruction.md) and this README
exist. There is no `credit_lab` environment, verifier, `task.toml`, or oracle yet.
All verification and reward details below are plans. None of them has been run.

## Design decisions

- **Restricting the operator to trace coefficients.** The candidate chooses
  `c[i, s]`. The learner, the bootstrap target, the optimizer, and the replay
  schedule are fixed. This keeps the comparison with the baselines fair and
  lets the verifier rebuild the expected operator exactly. The family is still
  broad, because the traces may depend on the history and on Q, which makes the
  operator nonlinear. The cost is that new bootstrap targets, return
  decomposition, and learned models are excluded. Revisit this if trials show
  the space is too narrow.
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
| [bsuite](https://arxiv.org/abs/1908.03568) | `umbrella` and `discount_chain` are inspired by its credit-assignment probes | bsuite evaluates agents. Here the probes are reimplemented and parameterized as an evaluation substrate for a new operator. |

**Unverified.** Deep SWE, Frontier SWE, Multi-Step SWE, and SWE-Marathon v1
have not been checked for RL-theory tasks. No exhaustive novelty claim is made.

**Next validation.** Search those collections and recent ML-research agent
benchmarks for operator-design or proof-plus-experiment tasks.

### Verifiability

**Design argument.** Success has three parts, and each is observable without
knowing the best possible operator.

1. **Safety (exact).** On small random MDPs, enumerate every trajectory up to a
   depth K and call the submitted `trace_matrix` on each path. This gives the
   expected operator up to a tail bounded by γ^K. Apply it repeatedly to random
   pairs of Q functions to estimate the contraction modulus. Measure the
   fixed-point residual ‖R Q^π − Q^π‖∞. Larger MDPs with γ near 1 get the same
   checks by Monte Carlo, with statistical tolerances.
2. **Credit assignment (measured).** Run the fixed learner with the submitted
   operator and with each baseline on hidden instances, under the same step
   budget, step-size grid, and seeds. Score the evaluation error against exact
   Q^π, and the control return relative to the exact optimal return.
3. **Theory (judged).** A calibrated LLM judge reads the paper and the code. It
   rates whether the proofs are complete and correct, and whether the operator
   they analyze is the one that was implemented.

Contract checks on causality, determinism, finiteness, non-negativity, and
runtime run first. To test causality, the verifier perturbs every field after
index `s` and checks that `c[i, s]` does not change.

**Evidence limits.** The enumeration checks the expected operator only on the
sampled MDPs and policy pairs, so a rule that fails only in rare corners could
pass. The adversarial MDP generator described below reduces that risk. The
performance metrics depend on the fixed learner's budget and its step-size grid.
The judge measures proof quality, not mathematical truth. The exact safety check
is what backs the safety claim.

**Next validation.** Confirm that the safety check rejects known-unsafe operators:
Q(λ) with λ above the Harutyunyan et al. bound (1 − γ)/(γε), untruncated
importance sampling under heavy-tailed ratios, and c = 1.5 · π/μ. Confirm that it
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
  idea, for example budgeting the product of traces along the trajectory or
  using Q-dependent cutting. Most obvious ideas are either unsafe or no better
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

**Rough solution hypothesis.** Retrace's condition 0 ≤ c_s ≤ π(a_s|x_s)/μ(a_s|x_s)
is sufficient but not necessary when traces depend on the history. RBIS-style
results show that bounding the product Π c_s by the product of ratios, rather
than each factor, keeps safety. A plausible improvement: allow individual
coefficients above one, to repay earlier cuts, when the running product sits
below its importance-sampling counterpart. Add a variance budget, so the trace
is not cut at distractor actions where π/μ is mildly below one, and Q-gap
gating, so a trace is cut only where the action actually matters to the
estimate. The proof would extend the Munos et al. argument, using the product
bound on the coefficients.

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
| `trace_matrix` interface, shape, dtype | Random episodes, T from 1 to 1,000 | Return value | `(T, T)` float64, finite, entries above the diagonal ≥ 0 |
| Causality | Perturb every field after index `s` | Change in `c[i, s]` | Unchanged within 1e-12 |
| Determinism and no side effects | Repeated calls, shuffled call order, separate processes | Outputs | Bitwise identical |
| Runtime | T = 1000, A = 8, one core | Wall time | Under 1 s, median of 5 |
| Fixed point at Q^π (theorem 1) | 200 random small MDPs and (π, μ) pairs by enumeration, plus 50 larger MDPs by Monte Carlo | ‖R Q^π − Q^π‖∞ | At or below the tail bound plus 1e-6 (exact); within a 99.9% CI (Monte Carlo) |
| Contraction (theorem 1) | Same MDPs, 50 random Q pairs each, including adversarial pairs chosen by gradient-free search | ‖RQ₁ − RQ₂‖∞ / ‖Q₁ − Q₂‖∞ | Below 1 − 1e-3 in every case. Also recorded against the modulus the paper states. |
| Control convergence (theorem 2) | Iterated greedy improvement on small MDPs | Distance to Q* | Below 1e-4 after the iteration cap |
| Credit assignment | Hidden instances, 4 families × 6 settings × 20 seeds | Q^π error at decision states (area under the error curve), and normalized greedy return | See reward |
| Proofs and theory–code agreement | `paper.md` and `trace_op/` | Judge ratings with cited passages | See reward |
| Reproducibility | Re-run a sample of experiment commands in a fresh container | Regenerated numbers | Within reported confidence intervals |
| Progress log, ablations, negative results | `PROGRESS.md`, `paper.md` | Judge rating | Rubric |

The verifier calls the submitted function in a separate unprivileged process
with no access to environment identifiers, instance parameters, or exact values.
It receives only `Episode` arrays.

## Reward formula (provisional)

Let S ∈ {0, 1} be the safety gate. S is 1 only if every contract, fixed-point,
contraction, and control-convergence check passes. On each hidden instance k,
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
| Look ahead through hidden state or caches across calls | Causality and determinism | Perturbation tests, shuffled order, process isolation, read-only filesystem | Low once executed | 🟡 UNASSESSED |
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

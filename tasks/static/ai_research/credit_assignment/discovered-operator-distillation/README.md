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

It is a CPU and single-GPU version of the research loop behind DiscoRL
([Oh et al., Nature 2025](https://doi.org/10.1038/s41586-025-09761-x),
[project page](https://google-deepmind.github.io/disco_rl)), with the one
thing large-scale discovery cannot offer: exact ground truth for both
performance and safety. The brief lists six requirements in priority order, so
the same task rewards a few hours or several days of work.

Status: **proposal**. Only [`instruction.md`](instruction.md) and this README
exist. There is no `rulelab` environment, verifier, `task.toml`, or oracle.
Every verification and reward detail below is a plan; none has been run.

This is proposal Q3 in the user's set of larger traditional-RL proposals. It
is a sibling of
[`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md) (Q1),
and borrows its environment families and reference rules, but the method,
deliverables, and safety checks differ (see Novelty).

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
- **Compute is stated.** One 24 GB GPU, 16 cores, 64 GB RAM. `rulelab.jax`
  supplies batched environments and the learner, so meta-training at the
  scale of thousands of tabular lifetimes fits. LPG-style toy-environment
  meta-training ([Oh et al. 2020](https://arxiv.org/abs/2007.08794)) is a
  rough precedent that small environments carry useful signal. The hardware
  line is an assumption to confirm with the user.
- **Time budget.** Not stated in the brief. The agent timeout in `task.toml`
  is the scaling knob.

## Difficulty scaling

The user requires the difficulty to scale from hours to days of agent effort,
with more effort earning more credit.

| Priority item in the brief | Work | Rough effort | What earns credit |
| --- | --- | --- | --- |
| 1. Working pipeline | Interfaces, references in Python and in the expression language, a meta-training loop | 3–6 hours | Contract gate; reference operators as safe operator earn parity on D and some S |
| 2. Learned rule beats references | Meta-training design, training distribution, sweeps on the GPU | 1–2 days | L on training-family instances |
| 3. Generalization | Candidate-built held-out families; diagnosing transfer failures; retraining | ~1 day | L on hidden held-out families (weighted more) |
| 4. Distillation | Probing the learned rule, symbolic regression or manual analysis, refitting constants | 1–1.5 days | F; D if the faithful operator is also the safe one |
| 5. Safety | Proofs of fixed point and contraction; counterexamples; safe repair and its cost | 1–2 days | S; theory P |
| 6. Control | Proof or characterization; greedy return | ~0.5–1 day | K; theory P |

Three mechanisms make this work:

- **An instance ladder.** Hidden instances run from short delays and mild
  off-policyness, where a tuned Retrace nearly succeeds, to delays of
  1,000–2,000 steps with ε = 0.6 behavior favoring distractors and noise
  σ = 2. Held-out families add structure the training families lack (see the
  verification plan).
- **Separate terms.** Performance of the learned rule, fidelity, performance
  and safety of the safe operator, control, theory, and the report each have
  their own share. Stopping after item 2 earns L but little F or S.
- **Uncapped relative metrics.** Per-instance improvement over the best
  reference uses 1 − E_cand / E_B, which keeps rising toward 1 as error falls,
  with no fixed ceiling short of exact values. The safety coverage term grows
  with the fraction of the public range the claim covers.

The brief's "keep the deliverables consistent after each item" makes stopping
early produce a coherent partial result.

**Validation (planned).** Trials at about 2 hours, 12 hours, and 3 days. Reward
should rise with budget. Expected pattern: a 2-hour run submits reference rules
and an untrained or weak learned rule (roughly 0.15–0.3); a 12-hour run has a
learned rule at parity or better on easy instances; a 3-day run should reach
distillation and partial safety results. If reward flattens early, the ladder
or the safety coverage is too easy; if it stays near zero, too hard. The effort
column is a guess until then.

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
   in JAX, so the search can use gradients through the operator. Larger
   instances use Monte Carlo estimates with confidence intervals. Instances are
   sampled from the full public range and tagged inside or outside the claim.
   Submitted counterexamples are recomputed exactly.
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
- Confirm the adversarial search finds the Q(λ) bias within its budget.
- Check that layered MDPs up to the planned size enumerate in the verifier's
  time budget.
- Measure run-to-run variance of L, D, and F.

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

**Workload estimate (provisional).** About half a day for the pipeline and
references. One to two days of meta-training design and GPU sweeps. About a day
for held-out families and transfer. A day or more for distillation. One to two
days for safety proofs, counterexamples, and repair. Half a day to a day for
control, the paper, and ablations. Total: about six to eight agent-days,
including GPU wall time for meta-training. It needs trial refinement and
depends on the speed of `rulelab.jax`, which is not built yet.

### Initial feasibility

**Rough solution hypotheses.**

- *Meta-gradient through truncated lifetimes.* Parameterize the rule as a
  small backward GRU over the step inputs. Meta-train it to minimize the area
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
  violations.
- Whether one 24 GB GPU is enough for meta-training over lifetimes on
  2,000-state MDPs. `rulelab.jax` is unbuilt and unmeasured.

## Verification plan (author-only)

| Requirement in the brief | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| Interfaces and factories | Import `rule_discovery`; call each factory | Types, output shapes, dtypes | `TargetRule` and `rulelab.symbolic.Rule` objects; `(B, T)` float64 outputs |
| Suffix-causality | Random step inputs; perturb steps before t | G_t, w_t | Unchanged to 1e-12 relative |
| Weights in [0, 1]; determinism | Random inputs; repeated calls in separate processes | Outputs | In range; bitwise identical |
| Expression-language limits | Parse both closed-form operators | Carries, node count, constants | ≤ 4, ≤ 80, ≤ 16 |
| Learned rule is a parametric model | Inspect loaded parameters | Parameter count; no import of the operator modules | ≥ 1,000; import graph clean |
| Resources and isolation | 16 × 1,000 steps on one core; read-only filesystem; no network; changed environment variables | Wall time, peak memory, outputs | < 2 s (median of 5); < 2 GB; outputs unchanged; parameters < 200 MB |
| Learned rule beats references (item 2) | Hidden ladder on training families: 5 families × 6 difficulty levels × 8 seeds | Relative-error AUC vs best tuned reference | See L |
| Generalization (item 3) | Hidden held-out families, e.g. stochastic-delay lotteries, two-room grids, loop traps with long mixing, reward-sign switches, layered random MDPs, behavior policies that favor actions π never takes; same ranges | Relative-error AUC | See L |
| Distillation (item 4) | Held-out instances; episodes drawn along learning trajectories | AUC ratio faithful/learned; R² of targets and weights | See F |
| Safe operator performance | Same ladders as L | AUC | See D |
| Safety claim (item 5, theory 1–2) | 600 evaluation and 300 control instances sampled over the public range (layered MDPs ≤ 6 states/layer, ≤ 3 actions, horizon ≤ 8, exact; plus 100 larger instances by Monte Carlo); adversarial search over MDPs, policies, and Q pairs inside the claim with a fresh seed | Fixed-point residual, min E[w_0], modulus lower bound | In-claim instance passes if residual ≤ 1e-8 · (1 + ‖Q^π‖_∞), min E[w_0] > 0, and modulus ≤ min(claimed β, 1 − 1e-6) + 1e-9 |
| Counterexamples (item 5) | Each entry in `counterexamples.json` | Exact recomputation | Violation reproduces, at size ≤ 6 states, 3 actions |
| Control (item 6) | Hidden control ladder | Greedy return vs optimal | See K |
| Proofs, distillation explanation, theory–code agreement | `paper.md`, operators, claim file | Judge ratings with cited passages; mechanical inputs from the safety and counterexample rows | See P |
| Reproducibility | Re-run a sample of experiment commands, excluding full meta-training, in a fresh container; re-run a short meta-training smoke command | Regenerated numbers; the smoke run lowers meta-loss | Within reported intervals; loss decreases |
| Progress log, ablations, negative results, completed items | `PROGRESS.md`, `paper.md` | Judge rating | Rubric |

The verifier runs submitted rules in a separate unprivileged process. They
receive only step inputs, with no environment identity, instance parameters,
or exact values. The expression-language operators are evaluated with the
verifier's own interpreter, not the candidate's code.

## Reward formula (provisional)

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
- **S (safety).** For each mode, let N be the number of sampled instances
  (fixed). S_mode = (1/N) Σ 1[instance in claim and passes] × A, where A = 1 if
  the adversarial search finds no in-claim violation and 0.25 otherwise.
  S = 0.7 S_eval + 0.3 S_ctrl. An empty claim scores 0. A claim covering the
  full public range that holds everywhere scores 1.
- **K (control).** For each control instance with greedy return G_c,
  0.5 · 1[G_c ≥ G_B − τ] + 0.5 · clip((G_c − G_B) / (G* − G_B), 0, 1).
  Instances with G* − G_B < 0.01 · |G*| count parity only.
- **P (theory).** The judge rates each of the five theorems for the safe
  operator, plus the characterization of the learned rule's and faithful
  operator's unsafety and the distillation explanation, as complete, gap, or
  wrong. The mean rating is multiplied by an agreement factor: 1 by default,
  0.5 if any counterexample fails exact recomputation, 0 if the verifier finds
  an in-claim violation.
- **R (report).** Judge rating of reproducibility, ablations, compute
  reporting, honesty about negative results, and the progress log.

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

## LLM judges (planned)

- **`theory`** (Pydantic AI, structured output). Rates each theorem as
  complete, gap, or wrong, with cited passages; rates the unsafety
  characterization and whether the proofs describe the submitted operators.
  Golden set: a correct Retrace-style proof for a trace operator; the same
  proof with a wrong condition on the trace coefficients; a proof about a
  different operator than the one submitted; a vacuous modulus claim; and an
  instruction-injection paper.
- **`distillation`**. Rates whether the explanation of what the learned rule
  computes is supported by the probes and measurements in the paper. Golden
  set: a supported explanation, one contradicted by the reported probes, and
  one with no evidence.
- **`report`**. Ablations, compute reporting, negative results, honest
  confidence intervals, and which priority items are claimed as complete
  compared with the evidence.

Traces: `swem2.discovered-operator-distillation.test_accuracy.jugde.theory`,
`swem2.discovered-operator-distillation.test_accuracy.jugde.distillation`, and
`swem2.discovered-operator-distillation.test_accuracy.jugde.report`. The
`distillation` judge feeds P. Calibration is pending.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED. Nothing is implemented;
every row is a design-level concern.

| Attack | Boundary | Mitigation (planned) | Residual risk | Status |
| --- | --- | --- | --- | --- |
| Search the expression language directly, then train a network to imitate the result and call it "learned" | Meta-learning provenance; F | ≥ 1,000-parameter rule; meta-training code and logs required; smoke rerun of meta-training; report judge checks provenance | Imitation remains possible and would inflate F. F's weight is kept low | 🟡 UNASSESSED |
| Learned rule imports or embeds the operator modules | "Must not call or reproduce the other rules by construction" | Import-graph check; separate process loading | Embedding the same formula in weights is not detectable mechanically | 🟡 UNASSESSED |
| Rule reads earlier steps through padding or masks | Suffix-causality | Perturbation test on prefixes and on masked padding | Low once executed | 🟡 UNASSESSED |
| Rule infers the family from step-input statistics and switches behavior | One rule everywhere | Hidden held-out families carry 0.6 of L; no identities in inputs | Family detection on training families may still help L there | 🟡 UNASSESSED |
| Tiny or hand-picked claim region | S coverage | S counts in-claim passes over instances sampled from the full public range | Low | 🟡 UNASSESSED |
| Overbroad claim that fails only outside the exactly checkable sizes | S; theory agreement | Monte Carlo tier on larger instances; adversarial search; judge checks the proof | A violation needing long horizons may go undetected | 🟡 UNASSESSED |
| Claimed modulus ≥ 1 or vacuous | S | Pass condition caps the modulus below 1; judge rates the bound | Low | 🟡 UNASSESSED |
| Fabricated counterexamples | P agreement factor | Exact recomputation of every entry | Low | 🟡 UNASSESSED |
| Numerical tricks in protected division or log to create NaN that passes checks | Expression-language interpreter | Verifier's own interpreter; NaN or inf fails the instance | Low once executed | 🟡 UNASSESSED |
| Read private instances or exact values | Verifier isolation | Separate container; rules run under a different UID with no network or private files | Needs a permission listing on a built image | 🟡 UNASSESSED |
| Weaken references in reported experiments | Report honesty | References rerun and tuned by the verifier; reported numbers affect only R | Low for L, D, K | 🟡 UNASSESSED |
| Prompt injection in `paper.md` | Judges | Content treated as evidence; injection case in the golden set | Pending calibration | 🟡 UNASSESSED |
| Tamper with `rulelab` | Fixed environments, learner, interpreter | The verifier uses its own copy and imports only `rule_discovery` | Low | 🟡 UNASSESSED |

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

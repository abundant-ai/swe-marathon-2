# Agent-and-time credit assignment for cooperative teams

A single-step static research task in traditional multi-agent RL. A team of
agents shares one delayed reward. The candidate designs a method that:

- assigns credit to each agent and each time step at once;
- matches two public definitions of an agent's contribution, the Shapley
  value and the counterfactual (aristocrat) advantage, both computed from the
  team's exact Q^π;
- stays correct off-policy and on decentralized data: its value operator has
  Q^π as its fixed point, and the policy gradient built from its credit is
  unbiased;
- learns faster than existing structural, temporal, and joint
  spatial-temporal methods as teams grow and rewards are delayed.

The candidate delivers a learner behind a fixed interface, a paper with
proofs, and reproducible experiments. The brief lists six priority items, the
last optional, so the same task rewards a few hours or several days of work.

Status: **proposal**. Only [`instruction.md`](instruction.md) and this README
exist. There is no `coop_lab` environment, verifier, `task.toml`, or oracle.
Every verification and reward detail below is a plan; none has been
implemented or run.

This is proposal Q4 in the set of traditional-RL proposals the user is
reviewing. It shares its shape with the sibling
[`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md): a
CPU library of finite environments with exact solvers, a learner factory, a
priority list, exact-ground-truth grading, and a judged paper.

## Design decisions

- **Credit has a public, exact definition.** The brief defines coalition
  values from Q^π with the excluded agents redrawing from their own policies,
  and from them the Shapley credit φ_i and the counterfactual credit κ_i.
  Both are functions of (s, o, a) and the target policy only. Given the game
  tables, the verifier computes them by enumeration. No reference solution is
  needed, and agreement with any one published method is not the target.
- **Two definitions, two terms.** Counterfactual credit needs N baseline
  evaluations per step and is the COMA quantity. Shapley credit needs all
  2^N coalitions. Counterfactual is the easier early target; Shapley is the
  research target. Scoring both supports the hours-to-days scaling.
- **The interventional coalition value.** Agents outside a coalition redraw
  from π, not from a fixed default action. This choice makes Σ_i φ_i = A^π
  exactly, and it makes every marginal contribution v(C ∪ {i}) − v(C) an
  unbiased policy-gradient signal for agent i under decentralized policies
  (proof sketch under Initial feasibility). A default-action baseline, as in
  some difference-reward work, would give a different but equally exact
  target. We chose the one that ties credit to the policy gradient.
- **Credit is a prefix function.** Row t of `credit` may depend only on the
  episode up to s_t, o_t, a_t. It is therefore an estimate of a function of
  the step, which the verifier can compare with exact φ and κ. Hindsight
  methods are still allowed during training. Without this rule a learner
  could return noisy per-episode signals that are unbiased but not
  comparable point by point.
- **Credit must answer for any joint action.** The verifier probes steps
  with joint actions the behavior policies rarely take. This catches value
  factorizations that are accurate on the data but wrong off it, which is
  the relative-overgeneralization failure of VDN and QMIX.
- **Centralized training, decentralized execution.** Episodes carry the joint
  state, so critics may use it. `policy` must be decentralized, which the
  verifier checks by perturbing other agents' observation rows.
- **Partial observability is reactive.** In the `partial` family, policies
  act on the current local observation. Then Q^π(s, a) stays well defined on
  the joint state and the credit definitions carry over unchanged. Policies
  with memory would need joint histories, and exact credit would no longer be
  computable at useful sizes.
- **The value is not required to be linear.** Unlike the sibling task, the
  learner may use any function class. Exact credit and exact values remain
  computable, so the grading does not need a best-in-class approximation.
- **Fair comparison without a fixed learner.** As in the sibling task, the
  verifier tunes each reference on separate tuning seeds over a per-family
  grid, and the candidate uses one configuration everywhere.
- **CPU suffices for the scored tiers.** Tabular and factored games with at
  most 8 agents, small networks, and step budgets of 10⁵–10⁶ run on CPU.
  SMAX is an optional item. Meaningful SMAX training needs a GPU, so the
  scored task does not depend on it (see Reward formula).
- **Time budget.** Not stated in the brief. The agent timeout in `task.toml`
  is the scaling knob.

## Difficulty scaling

The user requires difficulty that scales from hours to days of agent effort,
with more effort earning more credit.

| Priority item in the brief | Work | Rough effort | What earns credit |
| --- | --- | --- | --- |
| 1. Working learner | Interface, tests, reproducing references, exact-credit tools for own experiments | hours | Contract gate; parity on easy instances |
| 2. Tabular exact credit | Off-policy value operator plus exact credit from the learned critic; delayed rewards | ~1 day | Consistency suite; counterfactual and Shapley terms on the easy end of the ladder |
| 3. Decentralized, off-policy, 8 agents | Corrections that avoid products of ratios over all agents and steps | 2–3 days | Stability suite; the hard end of the ladder |
| 4. Features and partial observability | Factored critics, aliasing, reactive Dec-POMDP variants | 1–2 days | Accuracy terms on feature and `partial` instances |
| 5. Control | Unbiased credit-based policy gradient; decentralized improvement | 1+ day | Gradient-fidelity and control terms; theory |
| 6. SMAX (optional) | Port to JaxMARL; compare with QMIX and MAPPO | ~1 day with a GPU | Reported only (see Reward formula) |

Three mechanisms make this work:

- **An instance ladder.** Hidden instances run from 2 agents with immediate
  rewards and mild off-policyness, where a tuned COMA or Shapley critic
  nearly succeeds, to 8 agents, episodic delivery after 500–1,000 steps,
  k-wise coupling, per-agent ε up to 0.6, and aliased features.
- **Separate terms.** Each priority item has its own evidence and its own
  share of the reward.
- **Uncapped relative metrics.** Improvement over the strongest reference is
  measured on a log scale through a term that keeps rising with every
  doubling (see Reward formula).

The brief's "keep the deliverables consistent after each item" makes stopping
early produce a coherent partial result.

**Validation (planned).** Trials at about 2 hours, 12 hours, and 3 days.
Reward should rise with budget. If it flattens early, the ladder is too easy;
if it stays near zero, too hard. The effort column is a guess until then.

## Task design dimensions

### Novelty

**Design argument.** The task asks for one method that solves structural and
temporal credit assignment together, whose credit is checked point by point
against an exact Shapley and counterfactual definition, and whose value
learning must be provably consistent off-policy on decentralized data. Each
published line covers part of this. Grading against exact ground truth on
held-out games removes the usual proxy, final win rate, which cannot tell a
correct credit signal from a lucky one.

| Comparison | Overlap | Difference and why it matters |
| --- | --- | --- |
| Structural credit: [difference rewards / aristocrat utility (Wolpert and Tumer 2001)](https://jmvidal.cse.sc.edu/library/wolpert01a.pdf), [Dr.REINFORCE (Castellini et al.)](https://arxiv.org/abs/2012.11258), [COMA (Foerster et al., AAAI 2018)](https://arxiv.org/abs/1705.08926) | κ_i is the COMA counterfactual advantage | Per-step only; delayed rewards and off-policy data are outside their scope. Provided as references, so reproducing them earns parity. |
| Value factorization: [VDN](https://arxiv.org/abs/1706.05296), [QMIX](https://arxiv.org/abs/1803.11485), [QPLEX](https://arxiv.org/abs/2008.01062) | Implicit per-agent credit through a mixing network | Their per-agent utilities need not equal any defined contribution, and monotonic mixing fails on `climb`. Probing with rare joint actions measures that. |
| Shapley credit: [SQDDPG (Wang et al., AAAI 2020)](https://arxiv.org/abs/1907.05707), [SHAQ (NeurIPS 2022)](https://arxiv.org/abs/2105.15013), [Shapley Counterfactual Credits (Li et al., KDD 2021)](https://arxiv.org/abs/2106.00285) | Shapley-valued credit for global-reward games | They approximate Shapley values with sampled coalitions and judge success by return. Here the target is exact φ under a stated coalition value, checked per step, with delays and off-policy data. |
| Joint spatial-temporal credit: [STAS (Chen et al., AAAI 2024)](https://arxiv.org/abs/2304.07520), [TAR² (Kapoor et al.)](https://arxiv.org/abs/2502.04864) (earlier [2412.14779](https://arxiv.org/abs/2412.14779)) | **Closest method overlap**: split an episodic team return across agents and steps; STAS uses Shapley attention, TAR² proves optimal-policy preservation via potential shaping | Their split is learned, with no guarantee it equals a defined contribution, and both are on-policy deep-RL methods. Here the split must match exact φ and κ, and the value operator must be consistent off-policy. Abstract and snippet only. |
| Off-policy multi-agent critics: [DOP (Wang et al., ICLR 2021)](https://arxiv.org/abs/2007.12322) (tree-backup with a linearly decomposed critic); [Retrace](https://arxiv.org/abs/1606.02647); RBIS ([Daley et al. 2023](https://arxiv.org/abs/2301.11321)) | Multi-step off-policy operators | Single-agent operators, or a team critic with a restricted factorization. How to keep traces long when ratios multiply over agents is the open part. Snippet only for DOP. |
| Credit evaluated against exact Shapley values: [agent importance (arXiv 2312.08466)](https://arxiv.org/abs/2312.08466), rollout-based Shapley estimation (Ruggeri et al., ICMLCN 2024) | Compare estimates with true Shapley values where computable | Evaluation of attribution tools, not a task to design a learner. Search snippets only. |
| Surveys: [Shapley value MARL (arXiv 2402.15324)](https://arxiv.org/abs/2402.15324), [credit assignment in open agent systems (arXiv 2510.27659)](https://arxiv.org/abs/2510.27659), [review of cooperation in multi-agent learning (arXiv 2312.05162)](https://arxiv.org/abs/2312.05162) | Map the field | No dedicated 2024–25 survey of agent-and-time credit assignment was found in one search. |
| [JaxMARL / SMAX (NeurIPS 2024 D&B)](https://arxiv.org/abs/2311.10090) | Fast MARL environments with QMIX, IPPO, MAPPO baselines | Used only for the optional item 6. Win rates there do not have exact credit. |
| [MLS-Bench](https://arxiv.org/abs/2605.08678) (2026) | **Closest benchmark shape**: improve one ML component and show the gain generalizes | Abstract only. As far as known, no proofs, exact ground truth, or adversarial stability checks, and no multi-agent credit task was seen in the abstract. |
| [MLGym](https://arxiv.org/abs/2502.14499) (Meta 2025) | RL research tasks with baselines | Agents there mostly tune hyperparameters, as its authors report. Here the verifier retunes references and grades a defined quantity. Abstract only. |
| [`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md) (this folder) | Same structure: CPU lab, exact solvers, learner factory, priority list, judged proofs; shares Retrace, Tree-backup, and RBIS as references | Single agent, linear values, temporal credit only. This task adds the agent axis, two credit definitions, decentralized execution, and partial observability. Ratio explosion across agents is new. The two can share library code only by copying, per repository rules. |
| [`harness_optimization/orange`](../../harness_optimization/orange/README.md), [`strawberry`](../../harness_optimization/strawberry/), [`game_dev/pubg-squads`](../../../game_dev/pubg-squads/README.md) | Other AI-research tasks; a team multiplayer game | No RL, theory, or credit assignment. |

**Unverified.** Deep SWE, Frontier SWE, Multi-Step SWE, and SWE-Marathon v1
have not been checked. The external comparisons rely on abstracts and search
snippets; none of the papers was read in full. The other traditional-RL
proposals in this set (Q2, Q3, Q5) were not visible in the repository when
this was written, so overlap with them is unchecked. No exhaustive novelty
claim is made.

**Next validation.** Read STAS, TAR², and DOP in full to confirm that none
gives a consistency guarantee against a defined contribution. Check
MLS-Bench's task list for MARL tasks. Compare with Q2, Q3, Q5 once written.

### Verifiability

Every scored quantity is computed against exact ground truth from the game
tables, so no reference solution is needed. Six kinds of evidence:

1. **Contract.** Interface, prefix dependence of `values` and `credit`
   (perturb later steps; outputs must not change), decentralization of
   `policy` (perturb other agents' rows), purity of the query methods,
   determinism, isolation, memory, and time.
2. **Consistency.** On small fully observed tabular games with long budgets,
   on- and off-policy, values and both credits must converge to the exact
   quantities. A fixed suite plus games produced at evaluation time by a
   black-box search for games and policy pairs where the submitted learner
   diverges or stalls.
3. **Credit accuracy on the instance ladder.** Relative credit error against
   exact φ and κ, as area under the curve over environment steps. Evaluation
   points are prefixes drawn from d_μ, and for each, the last joint action is
   also replaced by several alternatives, including ones with small behavior
   probability. Compared with the best reference tuned on that family.
4. **Gradient fidelity.** For a tabular softmax parameterization, the
   gradient that agent i's credit induces at a state is
   Σ_a π(a | o) (e_{a_i} − π_i(· | o_i)) ĉ_i(s, a). The verifier compares it
   with the exact team policy gradient, computed from A^π, by enumerating
   joint actions at probe states. This rewards any credit that yields the
   correct gradient, including baselines that differ from φ by a term
   independent of a_i.
5. **Control.** Team return relative to the exact optimal team return. For
   fully observed games, the optimum is computed by value iteration over joint
   actions; an optimal deterministic joint policy can be executed by agents
   that all see the state. For `partial`, the optimum over reactive policies is
   computed by exhaustive search on the smallest instances and otherwise
   bounded above by the fully observed optimum.
6. **Theory.** A calibrated judge rates the four theorems and whether they
   describe the implemented learner. Mechanical checks compare the claimed
   contraction modulus and error bounds with measured behavior.

**Exact ground-truth cost.** Shapley credit at one evaluation point needs
Σ_C A^{N−|C|} = (A + 1)^N evaluations of Q^π, 1.7 × 10⁶ at N = 8, A = 5, and
much less with the factored structure. Hidden instances with N ≥ 7 are
limited to about 6,561 joint states, so dense Q^π fits in memory. These caps
are estimates and must be measured.

**Evidence limits.**

- Consistency on a finite suite does not prove consistency; the proof is the
  real guarantee, and the judge is not a proof checker.
- The accuracy terms depend on the step budget and on the reference grids.
- In `partial`, the optimal-return denominator is an upper bound on larger
  instances, so the control term understates good policies there.
- Credit error is measured under d_μ plus probe actions. A method accurate
  only on likely actions is penalized by design, and the brief says `credit`
  must accept any joint action.

**Next validation.**

- Confirm the probes separate VDN and QMIX from COMA and an exact Shapley
  critic on `climb`.
- Confirm the consistency suite rejects products of full joint importance
  ratios with long traces (high variance) and accepts Tree-backup on the
  joint critic (consistent but slow).
- Measure run-to-run variance of the accuracy and gradient-fidelity terms.
- Measure exact-solver time at N = 8 and the largest `random_game`.

### Realism

Shared-reward teams with delayed outcomes are the normal case in multi-robot
coordination, traffic and network control, games, and energy systems. In each
of these, someone asks which agent, at which moment, caused a result.
Practitioners use COMA or value factorizations for the first question and
n-step returns for the second, and they usually learn from replay buffers
collected by older policies. A method that answers both questions with a
stated meaning, and stays correct off-policy, is a publishable result and a
usable tool for attribution. The workflow is the real one: reproduce
baselines, find where they fail, design, prove, then run fair experiments
with ablations and negative results.

**Uncertainty.** Exact ground truth limits teams to 8 agents and small joint
state spaces. That is deliberate. Transfer to deep MARL is left to the
optional SMAX item and the paper's discussion.

### Difficulty

- **Frontier research.** Off-policy corrections that do not multiply ratios
  over all agents and steps are an open problem. A consistent method has to
  exploit structure, for example by correcting only agents whose actions
  matter at a step. That is exactly what the credit is meant to identify.
- **Exponential structure.** Exact Shapley credit is exponential in N. An
  estimator that is both exact in the tabular limit and cheap at N = 8 must
  use the critic's structure, sampling with control variates, or both, with a
  bound.
- **Coherence between theory, code, and measurements.** Four theorems must
  describe the implemented learner, and stated bounds are compared with
  measurements.
- **Diagnosis.** Delays, coupling, off-policyness, and observation noise
  interact. The candidate must find which one breaks a design and why.
  Relative overgeneralization in `climb` and null players in `coalition`
  produce quiet failures that only show up against exact credit.
- **Experimental load.** About fourteen references, six families, four
  delivery modes, and three feature types make fair tuning and sweeps a
  substantial body of work.

**Workload estimate (provisional).** Half a day to a day to reproduce the
references and build exact-credit tools for one's own experiments. About a
day for item 2. Two to three days for item 3, including the off-policy
design and its proof. One to two days for item 4. One to two days for
control, ablations, and the paper. Total: about seven to nine agent-days for
items 1–5, plus about a day for SMAX where a GPU exists. It needs trial
refinement and depends on `coop_lab`'s speed, which is not built yet.

### Initial feasibility

**Rough solution hypotheses.**

- *Critic first, credit by structure.* Learn the team critic Q(s, a)
  off-policy with a multi-step operator whose traces use per-agent ratios
  only for agents with non-zero estimated credit (an RBIS-style,
  structure-aware trace). Then read φ and κ off the critic exactly when it
  is tabular or factored (2^N coalition sums are cheap at N ≤ 8 with an
  explicit critic), and by stratified coalition sampling with the
  counterfactual value as a control variate otherwise.
- *Return decomposition with a guarantee.* Redistribute the delayed return
  across steps as in TAR² (potential-based, so optimal policies are
  preserved), then fit per-step coalition values whose sum is constrained to
  the redistributed reward. Consistency would follow if the redistribution
  is unbiased for A^π in expectation.
- *Model-based estimation.* Fit factored transition and reward models from
  episodes and solve for Q^π exactly. Strong on small tabular games; limited
  by aliasing and partial observability.

**Proof sketch for the policy-gradient property (to be checked).** Under a
decentralized policy, a_i is independent of a_{−i} given the observations.
For C ⊆ N∖{i}, v(C) does not depend on a_i, so its score-function term has
zero mean. E[∇ log π_i(a_i) v(C ∪ {i})] equals E[∇ log π_i(a_i) Q^π(s, a)],
because a_C and the redrawn actions of the others share the distribution
π_{−i}. The Shapley weights over C sum to 1, so φ_i gives the same expected
gradient as A^π. The same argument covers κ_i. This makes the target
well-posed. It also means a learner can earn gradient fidelity with κ alone,
which is why fidelity is a separate term from Shapley accuracy.

**Assumptions and open questions.**

- Whether a consistent off-policy operator can avoid variance exponential in
  N under per-agent ε up to 0.6. If not, item 3 rewards precise
  characterization, and the consistency term still credits correctness.
- How large the margin over tuned references can be on the hidden ladder.
  Pilot runs are needed.
- Whether `coop_lab` and the exact solvers are fast enough at N = 8 on CPU.

## Verification plan (author-only)

| Requirement in the brief | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| Interface and shapes | Random episodes from public families | Outputs of all four methods | Shapes and dtypes match; finite |
| Prefix dependence of `values` and `credit` | Same prefix, different suffixes; changed later rewards | Rows up to t | Bitwise identical |
| `credit` accepts any joint action | Replace a_t with rare or zero-behavior-probability actions | Outputs | Finite; scored in accuracy terms |
| Decentralized `policy` | Perturb rows j ≠ i | Row i | Bitwise identical |
| Query purity; determinism | Interleaved queries; same batches in separate processes | Outputs | Bitwise identical |
| No shared state, files, or environment variables | Two learners in one process; read-only filesystem; changed environment variables | Outputs | Equal to each run alone |
| Resource limits | 32 × 500 steps, N = 8, A = 5, d_s = 256, one core; 1,000-step `credit` | Wall time, peak memory | Under 10 s and 2 s (median of 5); under 4 GB |
| Tabular consistency (item 2; theory 1, 2) | 100 small fully observed games, on- and off-policy, per-agent ε, long budget | Final value and credit errors | Value error below 1e-3; both credit errors below 1e-2 |
| Stability at scale (item 3) | Fixed suite plus evaluation-time adversarial search over small games and per-agent behavior policies | Largest value or weight norm; final errors | Bounded; errors at most 2 × the best consistent reference + τ |
| Claimed contraction modulus and bounds (theory 1–3) | Every tabular consistency instance | Measured error decay and credit error against the stated bound | No violations beyond statistical tolerance |
| Credit accuracy (items 2–4) | Hidden ladder: 6 families × 8 levels × 3 feature types (where applicable) × 5 seeds, with probe actions | Area under the relative credit-error curve, Shapley and counterfactual separately | See reward |
| Gradient fidelity (item 5; theory 4) | Probe states on tabular and factored instances | Relative error of the credit-induced gradient against the exact gradient | See reward |
| Control (item 5) | Hidden control ladder | Team return relative to optimal | See reward |
| Proofs and theory–code agreement | `paper.md`, `team_credit/` | Judge ratings with cited passages | See reward |
| Reproducibility | Rerun a sample of experiment commands in a fresh container | Regenerated numbers | Within reported confidence intervals |
| Progress log, ablations, negative results, completed items | `PROGRESS.md`, `paper.md` | Judge rating | Rubric |
| SMAX (item 6, optional) | Candidate's own runs, on a GPU variant only | Reported win rates and logs | Not scored in the CPU task |

The verifier runs the submitted learner in a separate unprivileged process.
It receives only the `GameSpec` and episodes, with no family, instance
parameters, latent per-step rewards, or exact values.

## Reward formula (provisional)

Each component lies in [0, 1]. Write u = max(0, log₂(E_B / max(E_cand, τ)))
for an error E (lower is better), B the best reference tuned on that family,
and τ = 1e-4 a floor for numerical noise. The improvement term is u / (u + 3):
half credit at an eightfold gain, and every further doubling still earns more.
It never saturates, which is how "uncapped" is implemented within [0, 1].

- **C (contract gate), 0 or 1.** All contract rows pass.
- **S (consistency and stability).** Fraction of consistency and stability
  cases passed, with fixed denominators. Adversarial cases count the same as
  fixed ones.
- **Φ (Shapley credit) and K (counterfactual credit).** For each ladder
  instance k, with E the area under the relative credit-error curve:
  e_k = 0.5 · 1[E_cand ≤ 1.1 · E_B + τ] + 0.5 · u / (u + 3).
  Parity earns half of each instance, which pays early work on the easy end.
  A diverged or NaN run scores 0 on its instance. Each term is the mean over
  all instances.
- **F (gradient fidelity).** The same per-instance form, with E the mean
  relative error of the credit-induced gradient at probe states.
- **R (control).** For each control instance,
  0.5 · 1[G_cand ≥ G_B − τ] + 0.5 · clip((G_cand − G_B) / (G* − G_B), 0, 1).
  Instances with G* − G_B < 0.01 · |G*| count parity only. In `partial`, G* is
  the exact reactive optimum or the fully observed upper bound.
- **P (theory).** The judge rates each of the four theorems as complete,
  gap, or wrong. That rating is multiplied by a theory–code agreement factor
  (1, 0.5, or 0), set to 0 if a measured quantity violates a stated bound.
- **D (report).** Judge rating of reproducibility, ablations, honesty about
  negative results, and the progress log.

```text
reward = C × (0.15 S + 0.20 Φ + 0.10 K + 0.10 F + 0.10 R + 0.25 P + 0.10 D)
```

Denominators stay fixed when a submission fails or skips. An evaluation error,
such as an environment fault or a judge failure after retries, produces no
reward. Item 6 (SMAX) is not in the CPU task's reward. If a GPU variant is
built, it would add a separately reported win-rate term against JaxMARL's
QMIX and MAPPO; the user has not decided this.

**Rationale.** Shapley credit carries more weight than counterfactual credit
because it is the harder, novel target; counterfactual credit and gradient
fidelity pay for the COMA-level work that a few hours can reach. A careful
reimplementation of COMA plus a Tree-backup joint critic earns the gate, much
of S, parity on K and F, some Φ, and some P: roughly 0.3–0.45. Only new
off-policy and Shapley-estimation ideas move Φ, R, and P toward 1. No term
assumes the unknown best method.

**Open questions.**

- The weights, the u / (u + 3) shape, and the 2× stability tolerance need
  pilot data.
- Whether S should multiply the accuracy terms, so that an inconsistent
  learner cannot score on easy instances.
- Whether probe actions should be weighted toward rare joint actions or
  uniformly.

## LLM judges (planned)

- **`theory`** (Pydantic AI, structured output). Rates each of the four
  theorems as complete, gap, or wrong, with cited passages, plus theory–code
  agreement. Golden set: a correct proof that the COMA counterfactual
  advantage gives an unbiased gradient; the same proof with the independence
  step wrong for correlated policies; a correct Tree-backup fixed-point proof
  for the joint critic; a proof about a different learner than the code
  implements; a sketch with missing constants; and an instruction-injection
  paper.
- **`report`**: ablations, negative results, honest confidence intervals,
  fairness of reference tuning, and which priority items are claimed as
  complete compared with the evidence.

Traces: `swem2.multi-agent-credit.test_accuracy.jugde.theory` and
`swem2.multi-agent-credit.test_accuracy.jugde.report`. Calibration is
pending.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED. Nothing is implemented;
every row is a design-level concern.

| Attack | Boundary | Mitigation (planned) | Residual risk | Status |
| --- | --- | --- | --- | --- |
| Return hindsight credit that uses later steps of the episode | Prefix-dependence contract | Suffix perturbation check; the evaluated rows must be bitwise identical | Low once executed | 🟡 UNASSESSED |
| Fit credit only on likely actions (value factorization accurate on the data only) | Credit accuracy | Probe actions, including rare ones, enter the error | Probe weighting is an open question | 🟡 UNASSESSED |
| Return the counterfactual credit for both definitions | Shapley term | Φ and κ differ on `coalition` and `climb` instances with synergy; Φ is scored against φ | Low | 🟡 UNASSESSED |
| Centralized policy that reads other agents' observations | Decentralization contract | Row-perturbation check on `policy` | Low once executed | 🟡 UNASSESSED |
| Identify the family from feature statistics and switch configuration | One-configuration rule | Hidden instances across the ranges; adversarial games generated at evaluation time | A family-level special case may overfit, but still faces the whole ladder | 🟡 UNASSESSED |
| Learn a model from episodes and solve the game exactly | Scope of "learns only from the episodes" | Allowed: model-based methods are legitimate within the limits. Aliasing, partial observability, and the time limits restrict them. | May dominate the tabular end; acceptable, but changes what that end measures | 🟡 UNASSESSED |
| Infer the latent per-step reward from delivered rewards and the delivery mode | Delay as a difficulty source | Allowed where identifiable; episodic delivery and reward noise make it ill-posed | Low | 🟡 UNASSESSED |
| Claim a loose bound to avoid violations | Theory score | The judge rates whether constants are meaningful; vacuous bounds earn "gap" | Judge calibration needed | 🟡 UNASSESSED |
| Read private instances, exact values, or latent rewards | Verifier isolation | Separate container; the learner runs under a different UID with no network or private files | Needs a permission listing on a built image | 🟡 UNASSESSED |
| Weaken references in reported experiments | Report honesty | References rerun and tuned by the verifier; reported numbers affect only D | Low for Φ, K, F, R | 🟡 UNASSESSED |
| Prompt injection in `paper.md` | Judges | Content treated as evidence; an injection case in the golden set | Pending calibration | 🟡 UNASSESSED |
| Tamper with `coop_lab` | Fixed games and references | The verifier uses its own copy and imports only `team_credit` | Low | 🟡 UNASSESSED |

## Development log

### 2026-12-05

- Created the proposal: [`instruction.md`](instruction.md) and this README, as
  proposal Q4 in the traditional-RL set. The user asked for cooperative
  multi-agent credit assignment under a shared delayed reward, single-step,
  with exact or independently computed ground truth, difficulty scaling from
  hours to days, and CPU as the base requirement.
- Fixed the public credit definitions: an interventional coalition value from
  Q^π, the Shapley credit φ_i, and the counterfactual credit κ_i, per agent
  and per step. Chose the interventional form because it sums to A^π and
  gives an unbiased decentralized policy gradient (proof sketch above, not yet
  checked).
- Defined the interface `make_learner(spec, mode)` with `update`, `values`,
  `credit`, and `policy`, six public game families, four reward delivery
  modes, and a six-item priority list with SMAX optional.
- Related work found by web search: COMA, difference rewards and
  Dr.REINFORCE, VDN, QMIX, QPLEX, SQDDPG, SHAQ, Shapley Counterfactual
  Credits, STAS, TAR², DOP, JaxMARL, MLS-Bench, and MLGym. Only abstracts and
  search snippets were read, so all comparisons are provisional. Comparisons
  with Deep SWE, Frontier SWE, Multi-Step SWE, SWE-Marathon v1, and the other
  Q proposals are unverified.
- Nothing has been implemented or run. Next:
  - decide the time budget, the SMAX policy, and the reward weights;
  - build `coop_lab` with exact solvers, and measure exact-credit cost at
    N = 8;
  - check the policy-gradient proof sketch and the probe design on `climb`;
  - validate that the consistency suite separates known-consistent and
    known-unstable references;
  - pilot the references on the ladder to set thresholds;
  - run budget-scaling trials;
  - run `harbor check`, then rate the task with the task-rating skill.

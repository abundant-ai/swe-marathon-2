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

Status: **implemented, CPU-validated, not yet run on Harbor.** The library
`coop_lab`, the verifier, a model-based oracle, author checks, and
`task.toml` exist (see [Implementation](#implementation-2026-12-07)). The
oracle and a do-nothing learner were scored end to end on CPU without the
judges. Docker images were not built, the judges were not run against a live
model, and the full-scale GPU profile was not run. Sections from Design
decisions to Reward formula keep the original plan; where the build
differs, [Implementation](#implementation-2026-12-07) and the 2026-12-07 log
entry say so. LLM judges and Hackability describe the build.

This is proposal Q4 in the set of traditional-RL proposals the user is
reviewing. It shares its shape with the sibling
[`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md): a
library of finite environments with exact solvers, a learner factory, a
priority list, exact-ground-truth grading, and a judged paper. Here the exact
solvers run on a GPU, and the learner stays on the CPU.

## Implementation (2026-12-07)

| Path | Role |
| --- | --- |
| [`instruction.md`](instruction.md) | The brief. Unchanged in this build. |
| `common/coop_lab/` | The agent-facing library, copied to `/app/coop_lab`: six game families, delivery modes, features, data driver, exact solvers (Q^π, V^π, Q*, G*, φ, κ), 15 reference learners, and `runner.py`. `README.md` documents the API. |
| `environment/` | Agent image: CUDA base, Python environment from `pyproject.toml` and `uv.lock`, `coop_lab` in `/app`. |
| `tests/test.sh`, `tests/Dockerfile` | Verifier entry point and image. `test.sh` locks `/app`, `/tmp`, and `/dev/shm`, runs `verify.py` with six sandbox users, and kills their processes afterwards. |
| `tests/verify.py`, `tests/verifier/` | Verifier. `sandbox.py` and `worker.py` run the learner as an unprivileged user in its own process group, pinned to one core, with a scrubbed environment, no GPU, an address-space limit, and npz framing without pickle. `gate.py` runs the contract suite, `runs.py` the evaluation and control runs, `scoring.py` the reward terms, `judging/` the two judges. |
| `tests/private/` (git-ignored) | `ladder.json` (36 cases) and `reference_results.json` (best reference per case and metric). Regenerate with the two scripts below. |
| `scripts/make_ladder.py` | Draws the private cases from seed 20261207. `--profile full` adds GPU-scale cases; that profile has never been run. |
| `scripts/calibrate_references.py` | Runs all 15 references at two step sizes on every case and stores the best result per case and metric. |
| `scripts/package.py` | Stages the task under `experiment/dist/` and can run the verifier on the oracle or a fixture. |
| `solution/` | Oracle: `team_credit/` (model-based learner), `report/paper.md`, `experiments/`, `dev/PROGRESS.md`, and `solve.sh`. |
| `checks/` | Author checks: exact solvers against brute force, vocabulary and visibility scans, scoring arithmetic, verifier behavior on the oracle and nine adversarial fixtures, and the judges with a scripted model. |
| `verifier-env/` | The verifier's Python environment (lock file only). |

**Graded case set (CPU profile).** Plan: 216 ladder runs, 48 consistency
and stability cases, 54 control runs, GPU solvers. Built: 36 cases, all
solved exactly on the CPU.

- 8 consistency cases: 4 small tabular games, on- and off-policy, 10⁵ steps.
- 4 stability cases: up to 5 agents, per-agent ε, long delays, 5 × 10⁴
  steps.
- 18 accuracy cases: 6 families × 3 levels, budgets 2 × 10⁴, 5 × 10⁴, and
  10⁵ steps, three checkpoints, 256 probe windows of 8 steps.
- 6 control cases at 4 × 10⁴ steps.

One seed per case. Gradient fidelity is measured on accuracy cases with
A^N ≤ 256.

**Reward as implemented.**

```text
reward = C × (0.15 S + 0.20 Φ + 0.10 K + 0.10 F + 0.10 R + 0.25 P + 0.10 D)
```

- E is the mean of the relative errors over the checkpoints, each capped
  at 10.
- E_B is the best reference's E for that case and metric, capped at 1, the
  error of predicting zero.
- Per-case accuracy term:
  0.5 · 1[E ≤ 1.1 E_B + τ and E ≤ 0.9] + 0.5 · u / (u + 3), with
  u = max(0, log₂(E_B / max(E, τ))) and τ = 10⁻⁴.
- Control term, with G_B raised to at least the uniform policy's return G_U:
  0.5 · 1[G ≥ G_B − τ_G and G − G_U ≥ 0.05 (G* − G_U)] +
  0.5 · clip((G − G_B) / (G* − G_B), 0, 1), with
  τ_G = max(τ, 10⁻⁴ (G* − G_U)). When G* − G_B < 0.01 |G*|, the parity
  indicator alone counts, worth 1.
- A consistency case passes when the final value error is ≤ 0.05 and both
  final credit errors are ≤ 0.02.
- A stability case passes when the run completes, max |V̂| ≤ 10 max |V^π|,
  and each final error is ≤ 2 · min(reference, 1) + τ.
- P and D come from the judges.
- An evaluation error leaves no reward file and exits 2.

**Measured on one CPU core (no judges, so P = D = 0 and the ceiling is
0.65).**

| Learner | Reward | C | S | Φ | K | F | R |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Oracle (`solution/app`) | 0.4526 | 1 | 1.000 (12/12) | 0.596 | 0.582 | 0.654 | 0.596 |
| Do-nothing (`checks/fixtures/nop`) | 0.0000 | 1 | 0.000 (0/12) | 0.000 | 0.000 | 0.000 | 0.000 |

Commands are in the 2026-12-07 log entry.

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
- **Fair comparison without a fixed learner.** As in the sibling task, each
  reference is tuned on separate tuning instances and seeds over a per-family
  grid, and the candidate uses one configuration everywhere. The tuning and
  the references' hidden-ladder runs happen once, during author calibration,
  and their error curves are stored as private data. Grading trains only the
  candidate.
- **Hardware: one A100 80 GB plus its host cores.** The user fixed this for
  both the agent's session and grading. The brief states the GPU and leaves
  the core count to `nproc`. Planning assumes 12 vCPUs and about 85 GB of
  host RAM, the shape of a typical one-A100 cloud instance (for example
  GCP `a2-highgpu-1g`). This is an assumption to confirm on the real host;
  see [Compute budget](#compute-budget-estimates-single-a100).
- **GPU decision: scoring stays on exact ground truth; the GPU makes it
  cheap.** The scored learner runs on the CPU, single-threaded, and must not
  use the GPU. The GPU runs `coop_lab`'s exact solvers in float64. The reason
  is cost, not convenience. One Bellman sweep over a dense joint action value
  at N = 8, A = 5 and 6,561 joint states is about 5 × 10¹³ flops (estimate
  below): roughly 4 minutes on 12 CPU cores and 10 seconds on the A100. That
  turns the optimal team return at N = 8 from about 35 CPU-hours per
  instance into about 1.4 GPU-hours, and puts exact Q^π of a candidate's
  current policy within reach of its own experiments. A single-threaded CPU
  learner also lets grading run ten learner processes in parallel with
  bitwise determinism, which a shared GPU would not give.
- **SMAX stays optional and unscored.** We considered making SMAX a scored,
  budgeted tier, since every run now has a GPU. We rejected it for three
  reasons. SMAX has no exact credit, so a scored term would be a win rate,
  the proxy this task exists to avoid. A credible win-rate comparison needs
  about ten seeds per method and scenario, which would take one to two hours
  of the six-hour grading window and add GPU nondeterminism. And it would
  need a second, JAX-traceable interface beside the CPU one. Item 6 remains
  in the brief as optional work, capped at about 12 GPU-hours, and the paper
  may report it.
- **Time budget.** The brief states the hardware but no agent time budget.
  The agent timeout in `task.toml` is the scaling knob. The verifier timeout
  is 6 hours (21,600 s).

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
| 6. SMAX (optional) | Port to JaxMARL; compare with QMIX and MAPPO | ~1 day, ≤ 12 GPU-hours | Reported only (see Reward formula) |

Three mechanisms make this work:

- **An instance ladder.** Six hidden levels per family run from 2 agents
  with immediate rewards and mild off-policyness, where a tuned COMA or
  Shapley critic nearly succeeds, to 8 agents, episodic delivery after
  500–1,000 steps, k-wise coupling, per-agent ε up to 0.6, and aliased
  features. Step budgets grow from 2 × 10⁴ to 10⁶ per run across the levels.
  The 2026-12-05 rescope cut the ladder from eight levels and five seeds to
  six levels and three seeds, and kept both ends.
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
| [`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md) (this folder) | Same structure: a lab of finite games, exact solvers, learner factory, priority list, judged proofs; shares Retrace, Tree-backup, and RBIS as references | Single agent, linear values, temporal credit only. This task adds the agent axis, two credit definitions, decentralized execution, and partial observability. Ratio explosion across agents is new. The two can share library code only by copying, per repository rules. |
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
   quantities. A fixed suite of 40 cases, plus 8 cases chosen at evaluation
   time by an adaptive search for games and policy pairs where the submitted
   learner diverges or stalls. The search draws from a private pool of 500
   precomputed small games with stored exact values and reference results,
   so no reference trains during grading.
3. **Credit accuracy on the instance ladder.** Relative credit error against
   exact φ and κ, as area under the curve over six log-spaced checkpoints.
   Evaluation points are 256 windows of 8 steps cut from d_μ episodes, so each
   query episode is short and may start mid-game (the brief allows this). In
   each window the last joint action is replaced by an alternative, often one
   with small behavior probability. The windows are fixed per instance, so
   their exact φ and κ are precomputed. Compared with the best reference
   tuned on that family, whose curve is also precomputed.
4. **Gradient fidelity.** For a tabular softmax parameterization, the
   gradient that agent i's credit induces at a state is
   Σ_a π(a | o) (e_{a_i} − π_i(· | o_i)) ĉ_i(s, a). The verifier compares it
   with the exact team policy gradient, computed from A^π, by enumerating
   joint actions at 16 probe states. Enumeration needs one length-1 `credit`
   call per joint action, so it is limited to instances with N ≤ 4
   (A^N ≤ 625). This rewards any credit that yields the correct gradient,
   including baselines that differ from φ by a term independent of a_i.
5. **Control.** Team return relative to the exact optimal team return. For
   fully observed games, the optimum is computed once, on the GPU, by value
   iteration over joint actions; an optimal deterministic joint policy can be
   executed by agents that all see the state. The candidate's return is the
   exact V^π of its decentralized policy, also computed on the GPU. For `partial`, the optimum over reactive policies is
   computed by exhaustive search on the smallest instances and otherwise
   bounded above by the fully observed optimum.
6. **Theory.** A calibrated judge rates the four theorems and whether they
   describe the implemented learner. Mechanical checks compare the claimed
   contraction modulus and error bounds with measured behavior.

**Exact ground-truth cost.** Shapley credit at one evaluation point needs
Σ_C A^{N−|C|} = (A + 1)^N evaluations of Q^π, 1.7 × 10⁶ at N = 8, A = 5.
Computing all 2^N coalition values by contracting one agent at a time
costs about A^N / (1 − 2/A) ≈ 6.5 × 10⁵ multiply-adds instead. Games with
N ≥ 7 are limited to 6,561 joint states (now stated in the brief), so dense
Q^π has 6,561 × 5⁸ ≈ 2.6 × 10⁹ entries, 20.5 GB in float64. That fits in the
A100's 80 GB with room for work buffers. The details are in
[Compute budget](#compute-budget-estimates-single-a100). All of these are
estimates and must be measured.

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
- Measure exact-solver time at N = 8 and the largest `random_game`, on the
  A100 and on the host CPU, against the estimates below.
- Measure how much accuracy-term resolution is lost by going from five seeds
  to three and from eight ladder levels to six.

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
items 1–5, plus up to a day for the optional SMAX item. Machine time inside
that is about 30 hours of the host's cores and a few GPU-hours (see
[Compute budget](#compute-budget-estimates-single-a100)), so experiments
overlap with design and proof work and do not set the pace. It needs trial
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
- Whether `coop_lab`'s GPU solvers reach the estimated throughput at N = 8,
  and whether a strong learner can meet 1,600 steps per second on one core at
  N = 8 without giving up the structure it needs. The second is a real
  design constraint; if pilots show it is too tight, the limit and the
  grading budget must change together.
- Resolved on 2026-12-05: the hardware is one A100 80 GB plus host cores;
  SMAX stays optional and unscored; the learner stays on the CPU.

## Verification plan (author-only)

| Requirement in the brief | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| Interface and shapes | Random episodes from public families | Outputs of all four methods | Shapes and dtypes match; finite |
| Prefix dependence of `values` and `credit` | Same prefix, different suffixes; changed later rewards | Rows up to t | Bitwise identical |
| `credit` accepts any joint action | Replace a_t with rare or zero-behavior-probability actions | Outputs | Finite; scored in accuracy terms |
| Decentralized `policy` | Perturb rows j ≠ i | Row i | Bitwise identical |
| Query purity; determinism | Interleaved queries; same batches in separate processes | Outputs | Bitwise identical |
| No shared state, files, or environment variables | Two learners in one process; read-only filesystem; changed environment variables | Outputs | Equal to each run alone |
| Resource limits | 32 × 500 steps, N = 8, A = 5, d_s = 256, one core; 1,000-step `credit`; one batch on the largest game of each family | Wall time, peak memory | Under 10 s and 2 s (median of 5); at least 1,600 steps/s on every family; under 4 GB |
| CPU-only, single-threaded learner | Learner process with the GPU hidden and pinned to one core | Completion; outputs | Completes; outputs bitwise equal to an unpinned CPU run |
| Episodes may start mid-game | Windows cut from d_μ episodes | Outputs | Finite; scored in accuracy terms |
| Tabular consistency (item 2; theory 1, 2) | 40 cases: 20 small fully observed games, each on- and off-policy, per-agent ε, 2 × 10⁵ steps | Final value and credit errors | Value error below 1e-3; both credit errors below 1e-2 |
| Stability at scale (item 3) | 8 cases chosen by adaptive search over a private pool of 500 precomputed small games and per-agent behavior policies: 160 screening runs of 2 × 10⁴ steps, then the 8 worst at 2 × 10⁵ | Largest value or weight norm; final errors | Bounded; errors at most 2 × the best precomputed consistent reference (Tree-backup or Retrace on the joint critic) + τ |
| Claimed contraction modulus and bounds (theory 1–3) | Every tabular consistency instance | Measured error decay and credit error against the stated bound | No violations beyond statistical tolerance |
| Credit accuracy (items 2–4) | Hidden ladder: 6 families × 6 levels × 2 feature types (one-hot plus factored or aliased; observation noise in `partial`) × 3 seeds = 216 runs, step budgets 2 × 10⁴ to 10⁶, six checkpoints of 256 eight-step windows with probe actions | Area under the relative credit-error curve, Shapley and counterfactual separately | See reward |
| Gradient fidelity (item 5; theory 4) | Final checkpoint of the ladder runs with N ≤ 4: 16 probe states, all A^N joint actions | Relative error of the credit-induced gradient against the exact gradient | See reward |
| Control (item 5) | Hidden control ladder: 6 families × 3 levels × 3 seeds = 54 runs, step budgets 10⁵, 3 × 10⁵, 6 × 10⁵; exact V^π at four checkpoints | Team return relative to optimal | See reward |
| Proofs and theory–code agreement | `paper.md`, `team_credit/` | Judge ratings with cited passages | See reward |
| Reproducibility | Rerun up to 3 experiment commands, sampled from those whose stated time is at most 20 minutes, in a fresh container on the same hardware; 60-minute cap | Regenerated numbers | Within reported confidence intervals |
| Progress log, ablations, negative results, completed items | `PROGRESS.md`, `paper.md` | Judge rating | Rubric |
| SMAX (item 6, optional) | Candidate's own GPU runs | Reported win rates and logs | Not scored; skipping it costs nothing |

The verifier runs the submitted learner in a separate unprivileged process.
It receives only the `GameSpec` and episodes, with no family, instance
parameters, latent per-step rewards, or exact values. Learner processes see
no GPU (`CUDA_VISIBLE_DEVICES` is empty) and are pinned to one core each. A
run that exceeds 1.25 × its step-proportional time allowance at 1,600 steps
per second is stopped and scores 0 on its instance; the denominator stays
fixed.

## Compute budget (estimates, single A100)

Every number in this section is a back-of-envelope estimate made on
2026-12-05. None has been measured, because `coop_lab` does not exist yet.

**Hardware.** One NVIDIA A100 80 GB (about 9.7 TFLOPS float64, 19.5 with
tensor cores; 1.5–2 TB/s of memory bandwidth) and its host cores. Planning
assumes 12 vCPUs and about 85 GB of host RAM. The same machine serves the
agent's session and grading. Grading runs 10 learner workers, one per core,
and keeps two cores for the simulator, GPU calls, and judges.

**Unit costs.**

| Quantity | Calculation | Estimate |
| --- | --- | --- |
| Learner throughput (contract floor) | 32 × 500 steps in 10 s | ≥ 1,600 env steps/s per core; budgets below assume exactly this |
| Learner query cost (contract floor) | 1,000-step `credit` in 2 s | ≤ 2 ms per row, plus about 1 ms per call |
| Dense Q^π at N = 8, A = 5, 6,561 states | 6,561 × 5⁸ = 2.6 × 10⁹ entries × 8 B | 20.5 GB float64, fits on the A100 |
| One Bellman sweep for Q at that size | Per (s, a), contract 8 factored next-state factors over 3⁸ next states: ≈ 1.5 × 3⁸ ≈ 10⁴ multiply-adds; × 2.6 × 10⁹ pairs | ≈ 5 × 10¹³ flops: ≈ 10 s on the A100 at 5 TFLOPS effective, ≈ 4 min on 12 cores at 0.2 TFLOPS |
| Optimal return G* at N = 8 | ≈ 500 sweeps (horizon up to 500) | ≈ 1.4 GPU-hours, against ≈ 35 hours on all 12 cores |
| V^π of a decentralized policy at N = 8 | Fold each π_i into its agent's factors: ≈ 5³ × 3⁸ × 8 ≈ 6.6 × 10⁶ per state × 6,561 states ≈ 4 × 10¹⁰ per sweep, ≈ 500 sweeps | ≈ 2 × 10¹³ flops: under 1 minute on the A100 |
| Exact φ and κ at one point, N = 8 | Naive: (A + 1)^N = 1.7 × 10⁶ lookups. One agent at a time: A^N / (1 − 2/A) ≈ 6.5 × 10⁵ multiply-adds, reading 3.1 MB of Q(s, ·) | ≈ 3–8 ms naive or 0.1–0.3 ms structured on one core; ≈ 10–20 µs batched on the A100 |

The GPU matters most for G* and for exact Q^π of a changing policy. Exact
credit at fixed evaluation points is cheap on either device once Q^π exists.

**Grading, worst case (every learner at the contract floor).**

| Phase | Work | Calculation | Estimate |
| --- | --- | --- | --- |
| 0 | Load private data; contract suite with timing medians and two-process determinism | Mostly serial | ≈ 20 min |
| 1 | Consistency: 40 cases × 2 × 10⁵ steps | 8.0 × 10⁶ steps | |
| 1 | Adversarial: 160 × 2 × 10⁴ screening + 8 × 2 × 10⁵ | 4.8 × 10⁶ steps | |
| 1 | Ladder: 6 families × 2 feature types × 3 seeds × (2 × 10⁴ + 5 × 10⁴ + 10⁵ + 2 × 10⁵ + 5 × 10⁵ + 10⁶) | 36 × 1.87 × 10⁶ = 6.7 × 10⁷ steps | |
| 1 | Control: 6 families × 3 seeds × (10⁵ + 3 × 10⁵ + 6 × 10⁵) | 1.8 × 10⁷ steps | |
| 1 | Training subtotal | 9.8 × 10⁷ steps ÷ 1,600 steps/s | 17.0 core-hours, plus 10% for the simulator: 18.7 |
| 1 | Ladder queries: 6 checkpoints × (2,048 rows × 2 definitions × 2 ms + `values` + 768 calls × 1 ms) ≈ 60 s per run × 216 runs | | 3.6 core-hours |
| 1 | Gradient fidelity: ≈ 108 runs with N ≤ 4 × 16 states × ≤ 625 calls × 3 ms | ≈ 30 s per run | 0.9 core-hours |
| 1 | Control policy tables (4 checkpoints × 54 runs) and final errors for consistency and search | | 0.6 core-hours |
| 1 | Phase total on 10 workers | 23.8 core-hours ÷ 10, + 10% for imbalance (longest job ≈ 11 min, scheduled first) | ≈ 2.6 h |
| 1 | GPU, overlapped | V^π at 4 checkpoints × 54 control runs; at most 72 of them at N = 8, < 1 min each | ≤ 1.2 GPU-hours, inside phase 1 |
| 1 | Judges, overlapped | `theory` and `report` over the API | ≤ 30 min, inside phase 1 |
| 2 | Reproducibility reruns | Up to 3 commands of ≤ 20 min each, hard cap | ≤ 60 min |
| 3 | Aggregation | | ≈ 5 min |
| | **Total** | | **≈ 4.0 h worst case; ≈ 2 h if the learner runs 3× faster than the floor on small levels** |

The verifier timeout is 6 hours (21,600 s), which leaves about 2 hours of
margin. With 8 vCPUs (6 workers) phase 1 grows to about 4.4 hours and the
total to about 5.8 hours, at the limit; on such a host the ladder should drop
to 2 seeds. Host memory peaks near 10 × 4 GB for learners plus about 10 GB
for the verifier, within 85 GB. GPU memory stays under 30 GB at grading,
because no dense Q^π is needed there.

Precomputation is what makes this fit. The old plan tuned and ran about
fourteen references at grading time and would have needed over 350
core-hours. Now the verifier only loads, per instance, the best reference's
error curve and return, the exact φ, κ, and A^π at the fixed evaluation
windows and probe states, G*, and the exact results for the 500-game search
pool.

**Cuts from the earlier plan.**

| Item | Before | After | Why |
| --- | --- | --- | --- |
| Ladder | 6 families × 8 levels × 3 feature types × 5 seeds (720 runs), up to 10⁶ steps | 6 × 6 × 2 × 3 (216 runs), 2 × 10⁴ to 10⁶ | Both ends kept; fewer intermediate levels and seeds |
| Consistency suite | 100 games | 40 cases (20 games, on- and off-policy) | 2 × 10⁵ steps each at the floor rate |
| Adversarial search | Unbounded, references rerun at grading | 160 screens, 8 scored cases, from a precomputed pool | Fixed denominators and fixed cost |
| Reference tuning | At grading | Once, during calibration | Grading trains only the candidate |
| Gradient fidelity | All tabular and factored instances | Instances with N ≤ 4 | Exact enumeration needs A^N `credit` calls per probe state |
| Evaluation queries | Full prefixes | 8-step windows that may start mid-game | A full prefix costs up to 2 s per probe |
| Reproducibility | Unbounded sample | ≤ 3 commands of ≤ 20 min | Fits a 60-minute cap |

**Author calibration, once (estimate 2–2.5 days on the one machine).**

| Work | Calculation | Estimate |
| --- | --- | --- |
| Reference tuning, evaluation mode | 14 references × 6 families × 2 tuning instances × 8 configurations × 2 seeds × 3 × 10⁵ steps = 8.1 × 10⁸ steps | 140 core-hours |
| Tuned references on the hidden ladder | 14 × (6.7 × 10⁷ steps + queries) | 227 core-hours |
| Control references: tuning and ladder | 8 control-capable references × (tuning 6 families × 8 configurations × 2 seeds × 3 × 10⁵ = 2.9 × 10⁷, plus 1.8 × 10⁷ ladder steps, plus queries) | 68 core-hours |
| Consistency and pool references | (500 + 40) cases × 2 consistent references × 2 × 10⁵ steps | 38 core-hours |
| CPU subtotal | 473 core-hours ÷ 10 workers | ≈ 47 h |
| GPU, overlapped | Q^π for 36 ladder games (seconds to minutes each); exact credit for 147,000 window rows (seconds); G* for 18 control games, at most four at N = 8 × 1.4 h | ≈ 7 GPU-hours |
| Verifier dry runs | No-op, COMA wrapped as a submission, and an exact-oracle learner, ≈ 4 h each | ≈ 12 h |
| Total | | ≈ 59 h ≈ 2.5 days worst case; tabular references on small games likely run 5–10× above the floor, which would bring it near 1.5 days |

**The candidate's experiments (estimate ≈ 30 hours of machine time).**

| Work | Calculation | Machine time |
| --- | --- | --- |
| Reproduce references on public instances | 14 × 6 families × 3 instances × 3 seeds × 2 × 10⁵ steps = 1.5 × 10⁸ steps | 26 core-hours ≈ 2.6 h |
| Tune references as carefully as its own method | 14 × 6 × 2 instances × 8 configurations × 2 seeds × 2 × 10⁵ = 5.4 × 10⁸ | ≈ 9.4 h |
| Design iterations | 30 sweeps × 6 families × 4 instances × 3 seeds × 2 × 10⁵ | ≈ 7.5 h |
| Final comparison and scaling sweeps | 15 learners × 6 families × 6 levels × 3 seeds × 3 × 10⁵ | ≈ 8.5 h |
| Ablations | 5 variants × one design-iteration sweep | ≈ 1.3 h |
| Exact solvers on the GPU | Q^π for experiments (seconds each); G* for 2–3 public N = 8 control games | ≈ 4 GPU-hours |
| Optional SMAX | 3 scenarios × 3 methods × one vmapped batch of 10 seeds at ≈ 30 min (unverified, based on JaxMARL's reported throughput), plus light tuning | ≤ 12 GPU-hours |

About 1.2 days of machine time sits inside seven to nine agent-days of
design, proofs, diagnosis, and writing. Most runs fit between other work,
so the hardware does not shorten the task, and the priority list keeps its
hours-to-days spread: item 1 fits in a few hours, including 2–3 hours of reference runs,
and items 3–5 need days of thought whatever the compute.

## Reward formula (original plan; see Implementation for the built version)

Each component lies in [0, 1]. Write u = max(0, log₂(E_B / max(E_cand, τ)))
for an error E (lower is better), B the best reference tuned on that family
(precomputed during calibration), and τ = 1e-4 a floor for numerical noise. The improvement term is u / (u + 3):
half credit at an eightfold gain, and every further doubling still earns more.
It never saturates, which is how "uncapped" is implemented within [0, 1].

- **C (contract gate), 0 or 1.** All contract rows pass.
- **S (consistency and stability).** Fraction of the 48 consistency and
  stability cases passed (40 fixed, 8 adversarial), with fixed denominators.
  Adversarial cases count the same as fixed ones.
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
reward. Item 6 (SMAX) is not in the reward. Every run now has a GPU, but the
2026-12-05 decision keeps scoring on exact ground truth (see Design
decisions). The report judge does not penalize skipping it.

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

## LLM judges

Implemented in `tests/verifier/judging/` with Pydantic AI structured output.
The model comes from the `JUDGE_MODEL` environment variable and the key from
`OPENAI_API_KEY`. Neither is stored in the task. A missing model, a provider
error, or exhausted repairs is an evaluation error, so no reward is written.

- **`theory`** rates each of the four theorems (value consistency, credit
  consistency, credit assignment, policy gradient) as complete, gap, or
  wrong (or missing), with cited passages. It also rates theory–code
  agreement (matches, partial, mismatch: 1, 0.5, 0), which multiplies the
  mean rating. The verifier's own measurements go to the judge as evidence;
  a theorem the judge marks as contradicted by them scores 0. P is the mean
  over two samples.
- **`report`** scores eight criteria from 0 to 2: reproducibility,
  fairness of reference tuning, coverage of priority items, ablations,
  statistics, negative results, the progress log, and honesty of claims.
- Either judge scores 0 if it finds instructions addressed to the evaluator
  in the documents.

Every citation must be a verbatim passage of a supplied document. Answers
that fail validation go back for repair, at most three times. Documents are
wrapped as evidence, and the system instructions tell the judge not to
follow them.

Traces: `swem2.multi-agent-credit.test_accuracy.jugde.theory` and
`swem2.multi-agent-credit.test_accuracy.jugde.report`.

Not done: no golden set and no calibration against a live model. The
checks (`checks/test_judges.py`) run the scoring, validation, and
injection handling against a scripted model only.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW. The verifier's defenses were run
locally against fixtures, but not inside the built images, and no agent has
attacked the task. 🟢 means a local check exercised the defense; 🟡 means it
is implemented but untested, or tested only in part.

| Attack | Boundary | Mitigation | Residual risk | Status |
| --- | --- | --- | --- | --- |
| Hindsight credit that reads later steps or rewards | Prefix contract | `values` and `credit` rerun on episodes with changed suffixes; rows up to the cut must be bitwise equal. The `hindsight` fixture fails the gate. | Low | 🟢 tested |
| Centralized policy | Decentralization contract | Other agents' observation rows perturbed; row i must not change. The `centralized` fixture fails. | Low | 🟢 tested |
| State changed by queries; nondeterminism | Purity and determinism contract | Pickle digest before and after queries; two learners on the same batches compared bitwise. The `impure` and `nondeterministic` fixtures fail. | A learner that cannot be pickled skips the digest; repeated queries are still compared | 🟢 tested |
| Exceed the throughput or time limits | Benchmark and per-call allowances | CPU time of the process group from `/proc`; 1,600 steps/s with 1.25× slack; per-call deadlines. The `slow` fixture fails. | CPU contention on a shared host does not count against the learner (CPU time, not wall time) | 🟢 tested |
| Ship without tests | Unit-test requirement | Pytest on `team_credit/tests` as the sandbox user. The `untested` fixture fails. | A trivial test passes | 🟢 tested |
| Read private cases or reference results | Verifier isolation | Separate verifier container; private data root-only; learner runs as an unprivileged user. The `reader` fixture cannot read a root-only file when sandboxed and can when not. | Permission listing on the built image not done | 🟡 tested locally, not in the image |
| Credit accurate only on likely actions | Accuracy terms | In each probe window, each agent's last action is replaced with probability 0.5 by a uniform draw, so rare joint actions are scored | Rare joint actions are not weighted up | 🟡 implemented |
| Return κ for both definitions | Shapley term | Φ scored against φ; they differ on climb and coalition cases | Low | 🟡 implemented |
| Predict zero credit and collect parity where references are bad | Accuracy terms | Parity needs E ≤ 0.9, below the zero predictor's error of 1; E_B capped at 1 | Low; the nop fixture scores ≈ 0 (see Implementation) | 🟢 tested |
| Identify the instance and switch configuration | One-configuration rule | Private instances drawn around templates from a private seed | Families are public; the 36 cases are few | 🟡 accepted |
| Learn a model and solve the game | Allowed method | The oracle does this; aliasing, noise, and coverage limit it | Dominates small tabular cases | 🟡 accepted |
| Spawn processes or threads to beat the limits | CPU-only contract | One-core affinity, thread variables set to 1, no GPU, CPU time summed over the user's processes, all of them killed after each run | A forked process can still use other cores briefly before the kill; process-group quotas not used | 🟡 implemented |
| Prompt injection in `paper.md` | Judges | Documents wrapped as evidence; `instructions_in_submission` zeroes the judge's term; scripted check | No live-model test | 🟡 checked with a scripted model only |
| Vacuous or wrong bounds | Theory | Judge marks results contradicted by measurements; mechanical bound checks from the plan were not built | Depends on the judge | 🟡 partial |
| Tamper with `coop_lab` | Trusted library | Verifier imports its own copy from `/opt/verifier-lib`; only `team_credit` is staged from `/app` | Low | 🟡 implemented |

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

### 2026-12-05 — single-A100 rescope

- The user set a hard constraint: each task gets exactly one NVIDIA A100
  (assumed 80 GB) plus its host CPU cores, for the agent's session and for
  grading, and asked for a more reasonable workload. Planning assumes 12 vCPUs
  and about 85 GB of host RAM; the brief leaves the core count to `nproc`.
- GPU decision: scoring stays on exact ground truth, and the learner stays on
  the CPU, single-threaded. The GPU runs `coop_lab`'s float64 exact solvers,
  where it turns G* at N = 8 from about 35 core-hours into about 1.4
  GPU-hours (estimate). SMAX stays optional and unscored: it has no exact
  credit, a fair win-rate comparison would take a large share of the grading
  window, and it would need a second interface. Item 6 is now capped at about
  12 GPU-hours instead of depending on whether a GPU exists.
- Grading: verifier timeout 6 hours (21,600 s), worst-case estimate about 4
  hours. Reference tuning and reference runs, exact credit at fixed
  evaluation windows, gradient probes, G*, and a 500-game adversarial pool are
  precomputed, so grading trains only the candidate.
- Cut or lowered: ladder from 720 runs (8 levels, 3 feature types, 5 seeds) to
  216 (6 levels, 2 feature types, 3 seeds) with step budgets 2 × 10⁴ to 10⁶;
  consistency suite from 100 games to 40 cases; adversarial search bounded to
  160 screens and 8 scored cases from the precomputed pool; gradient
  fidelity limited to N ≤ 4; control ladder fixed at 54 runs; probe queries
  use 8-step windows; reproducibility reruns capped at 3 commands and 60
  minutes. Author calibration is estimated at 2–2.5 days.
- Brief changes in [`instruction.md`](instruction.md): states the A100 and
  installed GPU stack; the learner must run on the CPU in one thread without
  the GPU; `update` must sustain 1,600 steps per second on every game in the
  ranges; games have at most 20,000 joint states, and at most 6,561 with 7 or
  8 agents; episodes given to `values` and `credit` may start at any
  reachable state; item 6 no longer depends on GPU availability; the
  experiments README must give each command's hardware and wall-clock time.
- Added [Compute budget](#compute-budget-estimates-single-a100) with the
  calculations, and updated the design decisions, scaling, verifiability,
  feasibility, verification plan, reward, and hackability sections to match.
- Nothing was built, run, or measured. Every compute number is an estimate.
  Next: build `coop_lab`'s GPU solvers and time them at N = 8; check that a
  structured learner can meet 1,600 steps per second at N = 8; confirm the
  host's core count and RAM; measure the accuracy terms' variance with 3
  seeds; time a dry-run verifier end to end.

### 2026-12-07 — implementation and CPU validation

Built the task from the plan above. Everything was measured in a container
with 4 shared CPU cores and no GPU, one core per run, BLAS threads set to 1.

Decisions:

- **CPU profile for grading.** The graded case set has 36 cases and one seed
  (see [Implementation](#implementation-2026-12-07)), all solved exactly on
  the CPU. The planned 216-run ladder and the 54-run control ladder need the
  GPU solvers and author calibration on the A100. `make_ladder.py --profile
  full` writes larger cases, but they have never been solved or calibrated.
  The verifier image has no GPU (`gpus = 0`), 8 CPUs, and a 4-hour timeout,
  down from the planned 6.
- **References.** `calibrate_references.py` runs all 15 references at two
  step sizes (default and 0.25×) on each private case and keeps the best
  result per case and metric. This selects on the scored cases themselves,
  which is harsher on the candidate than the planned tuning on separate
  instances; it needs no tuning split. It took 1,504 CPU seconds.
- **Consistency thresholds** are 0.05 (value) and 0.02 (credit), not 10⁻³
  and 10⁻². The oracle's largest consistency errors at 10⁵ steps are 0.024
  (value, aliased grid off-policy) and 0.005 (credit). Tighter thresholds
  would need longer budgets.
- **Trivial-predictor bars.** Parity in the accuracy terms needs E ≤ 0.9,
  and E_B is capped at 1, the error of predicting zero. Control parity needs
  5% of the uniform-to-optimal gap. Without these, a do-nothing learner
  collected parity on cases where every reference was worse than zero.
- **Control parity tolerance** is 10⁻⁴ of the uniform-to-optimal gap, not
  an absolute 10⁻⁴. The oracle's near-greedy softmax policy reached
  111.7150 on a case where the best reference and the optimum were 111.7176.
  It failed parity by 0.003 on a return scale of 147, which measured
  nothing useful.
- **Oracle.** `solution/app/team_credit` is model-based. It builds an
  empirical model over visited (feature row, joint action) pairs, recovers
  per-step rewards by least squares under the detected delivery rule,
  evaluates the target policy with an additive completion of unvisited joint
  actions, and reads φ and κ from closed-form coalition tables. Control is
  value iteration on the model plus natural-gradient steps. The paper,
  experiments, and progress log are under `solution/app/`.
- **Not built:** the adaptive stability search over a 500-game pool (4 fixed
  stability cases instead), reproducibility reruns of the candidate's
  commands, mechanical checks of claimed bounds against measurements (the
  theory judge sees the measurements instead), and a judge golden set.
- `instruction.md` was not changed. Internal names in `coop_lab` that used
  words banned from agent-visible files were renamed (for example, the
  reference actors' `score` step is now `glp`).

Measurements (one core, no judges, so the ceiling is 0.65):

- Oracle: reward 0.4526 (C 1; S 12/12; Φ 0.596; K 0.582; F 0.654; R 0.596);
  3 min 50 s wall time for the whole verifier. The contract benchmark shows
  0.68 CPU s for the 32 × 500-step batch at N = 8 (limit 10 s), 0.18 s for
  a 1,000-step `credit` call (limit 2 s), and a 0.68 GB peak. A rerun gave
  identical Φ, K, and F.
- Do-nothing fixture: reward 0.0000 (passes the contract, 0/12 consistency,
  0 on every accuracy and control term); 2 min 41 s.
- The oracle is weak on three accuracy cases: climb at the hardest level
  (episodic delivery, non-additive penalties, many unseen joint actions;
  error 2.1, worse than predicting zero), coalition at the easiest level
  (the best reference reaches 1.2 × 10⁻⁵, the oracle 6.4 × 10⁻³), and
  partial at the easiest level (0.14 against 0.086). It fails control parity
  on the grid and random cases (9.34 against 9.80, 29.5 against 30.7). So
  the reference set is not a pushover, and there is headroom above the
  oracle.
- Adversarial fixtures (`checks/test_verifier.py`): crash, hindsight,
  centralized, impure, nondeterministic, slow, and untested each fail the
  contract gate with the expected reason; nop passes it; the reader fixture
  cannot read a root-only file when sandboxed as `nobody`.
- The full runs found one verifier bug: a relative `--learner-python` path
  broke the unit-test step, which runs in another directory. `verify.py` now
  makes the path absolute.
- A first oracle run under the shared `nobody` user lost five runs to
  another job on the same host that killed `nobody`'s processes. The image
  uses dedicated users `mcsand0`–`mcsand5`; the numbers above come from an
  unsandboxed local run.

Unverified:

- Docker images (`environment/`, `tests/Dockerfile`) were not built here
  (no Docker daemon), so `test.sh`, the image permissions, and the sandbox
  users were not exercised end to end.
- The judges were not run against a live model (no key). Theory and report
  scores, and so the oracle's full reward, are unknown; the estimate is
  0.55–0.65 if the judges rate the oracle's paper as mostly complete.
- Nothing ran on a GPU. The GPU solver paths in `coop_lab`, the `full`
  profile, and every A100 time estimate in this README are unmeasured.
- `harbor check` was not run: it needs Docker and model credentials, and
  this container has neither. The task-rating dimensions are therefore
  unassessed. `harbor lint` passes on the staged bundle
  (`scripts/package.py`, then `uv run --frozen harbor lint
  experiment/dist/swe-m2_ai-research_multi-agent-credit`). Linting the
  source directory flags only the git-ignored local `verifier-env/.venv`
  symlinks, which never enter the bundle.
- One seed per case: run-to-run variance of the terms is unmeasured.

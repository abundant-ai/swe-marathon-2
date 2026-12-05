# Long-delay credit assignment for memory-based agents

A single-step static research task in traditional deep RL (no LLM training).
The candidate builds a memory-based agent for partially observable tasks
whose learning keeps working as the credit-assignment length grows to
1,000–4,000 steps under a fixed episode budget, with memory length varied
independently. The candidate delivers:

- the agent behind a fixed `train(spec, env, seed)` interface;
- a paper with a proved credit-assignment property and a diagnosis of its own
  failures;
- reproducible experiments with success maps over memory length ×
  credit-assignment length.

The brief lists five requirements in priority order, so the same task rewards
a few hours or several days of work.

The starting point is Ni, Ma, Eysenbach and Bacon, [When Do Transformers Shine
in RL? Decoupling Memory from Credit Assignment](https://arxiv.org/abs/2307.03864)
(NeurIPS 2023 oral; code: [Memory-RL](https://github.com/twni2016/Memory-RL),
MIT). The paper (v4 PDF read on 2026-12-05) defines memory lengths and the
credit-assignment length (Definitions 1–2) and introduces the passive and active
T-mazes. It reports that transformer DDQN agents solve passive T-mazes with
memory length up to 1,500 (§5.1). In active T-mazes, both transformer and LSTM
agents fail once the credit-assignment length reaches 250 (§5.2). One
transformer run at memory length 1,500 took about six days on one A100 (App. C.4).

Status: **proposal**. Only [`instruction.md`](instruction.md) and this README
exist. There is no `delay_lab` environment, no reference-agent port, verifier,
`task.toml`, or oracle. Every verification, compute, and reward detail below is
a plan. None of it has been built or run.

## Design decisions

- **Credit length and memory length are separate axes on every grading
  instance.** The active T-maze ties them together (both equal the episode
  length). The new `delayed_tmaze` family and the inventory and arm-marking
  options in `key_door` and `delayed_tmaze` set them independently. Each full
  instance has a *memory twin* (same memory length, credit length 1) and a
  *credit twin* (memory length about 1, same credit length and noise). That
  pairing is what lets us separate failures (see Verifiability).
- **Noise is mandatory on the hard end.** With deterministic dynamics and no
  distractor rewards, a Monte Carlo return (λ = 1, or PPO with GAE λ = 1)
  carries credit over any delay with no bias and little variance. The noiseless
  active T-maze is then an easy rung, not a credit-assignment test. Hard rungs
  add distractor rewards with variance that grows with the delay, delay jitter,
  split payoffs, and several candidate causes. Under these, the
  signal-to-noise ratio of the return to a delayed decision falls roughly as
  1/√(c σ²). Bootstrapped methods lose the signal through propagation and
  Monte Carlo methods lose it through variance. This choice is load-bearing and
  must be validated by pilot runs (see Initial feasibility).
- **The budget is a number of episodes, not steps.** A fixed step budget would
  give long instances fewer outcomes to learn from, mixing sample scarcity with
  credit-assignment length. With 3,000 episodes per run, every rung sees the
  same number of decisions and outcomes. Compute then grows with length, which
  the 2-hour run limit bounds. The value 3,000 is a placeholder until pilots.
- **Ground truth is exact.** Every family is a small structured POMDP whose
  latent state (position, cue, inventory, switch) is known to the verifier. The
  optimal return R*, the chance return R_chance, and the exact memory and
  credit lengths (Ni et al. Definitions 1–2, computed by enumerating n-step
  returns on the latent model) come from dynamic programming. "Solved" is an
  absolute threshold on normalized return, so no reference solution is needed
  to score a submission. Reference agents are used only to measure relative
  gain.
- **The agent exposes action values.** `Policy.step` returns an estimate of
  return-to-go per action. Actor-critic and redistribution methods can provide
  it from a critic or return predictor. It lets the verifier compare learned
  values with exact values at the delayed decision on small instances. It is a
  small reward term and a diagnostic, not a gate.
- **Normalized return and the "solved" threshold are public.** The candidate
  needs to know what solving means. The ladder, rungs, frontier statistic,
  weights, and hidden instances stay private.
- **Compute assumption.** Candidate environment: one A100-80GB-class GPU,
  8–16 CPU cores, 32–64 GB RAM. The public per-run limit is 2 hours on 1 GPU +
  8 cores. The authors' transformer DDQN needed about 6 days per run at length
  1,500 with up to 10M steps. A naive full-context transformer cannot fit the
  limit at the hard end, so the limit indirectly pushes toward recurrent,
  state-space, or chunked memory. This is deliberate: the task is about credit
  assignment under realistic compute, not transformer scaling. A CPU-only
  variant is possible (see Open questions) but would cap the ladder.
- **One configuration for all instances**, for the candidate and for every
  reference. References are tuned on public instances by the authors under the
  same rule, then their success maps on the hidden ladder are computed once and
  stored.
- **Time budget.** Not stated in the brief. The agent timeout in `task.toml` is
  the scaling knob (see the next section).

## Difficulty scaling

The user requires difficulty that scales from hours to days of agent effort,
with more effort earning more credit.

| Priority item in the brief | Work | Rough effort | What earns credit |
| --- | --- | --- | --- |
| 1. Working agent, reference pattern | Interface, tests, running references, reproducing the passive/active contrast at small lengths | 3–6 hours | Contract gate; easy-rung parity (A) |
| 2. Long credit, short memory | A credit mechanism that beats references on credit twins and marked/visible variants up to c = 2,000 with noise | 1.5–2 days | Credit frontier (C); value accuracy (Q) |
| 3. Long credit, long memory | Combine with a memory model that holds 1,500 steps inside the compute limit; aliased arms, hidden inventory | 1.5–2 days | Joint map (J) |
| 4. Hard variants | Jitter, split payoffs, several causes, c up to 4,000, held-out task shapes | 1 day | Hard variants (X); top of C and J |
| 5. Explanation | Proof of the credit property, consistency, failure diagnosis, ablations | 1 day | Theory and diagnosis (P); report (D) |

Three mechanisms make this work:

- **An instance ladder.** Each grading row fixes a family, a memory length, and
  the noise options, and steps up the credit length through rungs 30, 100, 250,
  500, 1,000, 2,000, 3,000, 4,000. The easy end (c ≤ 100, m ≤ 100, no noise) is
  within reach of the references. 250 is where Ni et al. saw failure. The
  extreme rungs (3,000–4,000, aliased, jittered, σ = 2) have no known solution.
- **Separate terms.** Each priority item has its own evidence and its own share
  of the reward.
- **Uncapped relative metrics.** The credit frontier is compared with the best
  reference on a log scale. It saturates only at the top rung, 4,000, which is
  about 16× the reference frontier Ni et al. report. The ladder can be extended
  if a submission reaches the top.

The brief's "keep the deliverables consistent after each item" makes stopping
early produce a coherent partial result.

**Validation (planned).** Trials at about 2 hours, 12 hours, and 3 days. Reward
should rise with budget. A 2-hour trial should reach roughly the reference
level (A near 1, C and J near parity). If reward flattens after 12 hours, the
hard rungs are out of reach or the noise is too high. If a 2-hour trial scores
high on C, the ladder is too easy, probably because Monte Carlo returns are
enough at that noise level. The effort column is a guess until these trials
run.

## Task design dimensions

### Novelty

**Design argument.** The task asks for a new credit-assignment method that must
work inside a memory-based agent, and it scores memory and credit assignment
separately on instances with exactly known lengths. Prior methods each show
long-delay credit on a few hand-picked tasks. Prior benchmarks measure memory or
credit, but not the two crossed at controlled lengths with exact ground truth.
The candidate must also produce a theory of the credit property and a diagnosis
that the verifier checks against its own twin experiments.

| Comparison | Overlap | Difference and why it matters |
| --- | --- | --- |
| [Ni et al. 2023](https://arxiv.org/abs/2307.03864) and [Memory-RL](https://github.com/twni2016/Memory-RL) | **Source of the definitions, T-mazes, and the 250-step failure.** Its agents are references here. | It is an analysis paper; it proposes no credit method. This task asks for the method the paper says is missing, and adds noise, decoupled lengths, and exact-value checks. |
| [RUDDER](https://arxiv.org/abs/1806.07857) (Arjona-Medina et al., NeurIPS 2019) | Return decomposition for delayed rewards; reports large gains over TD(λ) and MC on artificial delayed-reward tasks | Prior art. Abstract and search summary only (provisional). Its tasks are mostly fully observable; here the redistribution must work through a memory model with aliased observations. |
| [Hindsight Credit Assignment](https://arxiv.org/abs/1912.02503) (Harutyunyan et al., NeurIPS 2019) | Credit by the likelihood that a past action caused an outcome | Prior art. Abstract only (provisional). Evaluated on illustrative tasks; no partial observability at 1,000+ steps. |
| [Synthetic Returns](https://arxiv.org/abs/2102.12425) (Raposo et al., 2021) | State-associative learning of links between past states and distant rewards; Key-to-Door with distractor phases; reported 25× speed-up on Atari Skiing | Prior art, closest in mechanism. Abstract and search summary only (provisional). Its Key-to-Door is the pixel ancestor of `key_door`; here lengths are controlled and crossed with memory. |
| [Temporal Value Transport](https://arxiv.org/abs/1810.06721) (Hung et al., Nature Communications 2019) | Attention over memory to send value to distant past events; distractor-phase tasks | Prior art. Abstract and search summary only (provisional). Same memory-plus-credit coupling, but without separate length control or exact values. |
| [bsuite](https://arxiv.org/abs/1908.03568) (Osband et al., 2020): `memory_len`, `umbrella_length`, `discounting_chain` | Diagnostic tasks that scale memory and credit lengths | Not re-read for this proposal (provisional). Ni et al. call it the closest related work. bsuite measures existing agents; this task asks for a new method and goes to longer lengths with distractor noise. |
| [POPGym](https://arxiv.org/abs/2303.01859) (Morad et al., ICLR 2023); [POPGym Arcade](https://arxiv.org/abs/2503.01450) | Memory benchmarks with many memory-model baselines | Search summaries only (provisional). They measure memory models, not credit length; no exact lengths per instance. |
| [Sibling: `long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md) | Same folder, same long-delay credit theme, same priority-list scaling | That task is fully observable with linear function approximation, exact Q^π and θ̄, and a proved stability bound. This one is partially observable deep RL, where memory is a second axis and stability theory is replaced by a credit-scaling property and failure attribution. Overlap: both may lead a candidate to long-trace operators. A candidate that solves one gains a partial head start on the other. |
| [MLS-Bench](https://arxiv.org/abs/2605.08678) (2026) | **Closest benchmark shape**: invent an ML method that beats human baselines across several evaluation settings; 140 tasks in 12 areas | Abstract and search snippets only (provisional). Whether any task covers RL credit assignment or memory is not checked. As far as known it has no exact ground truth per instance, no proof, and no failure attribution. |
| [MLGym](https://arxiv.org/abs/2502.14499) (Meta 2025) | RL tasks with baselines to improve | Not re-read (provisional). Agents there mostly tune hyperparameters. Here every reference is tuned by the authors and the candidate uses one configuration across a hidden ladder, which limits that route. |
| [`harness_optimization/orange`](../../harness_optimization/orange/README.md), [`strawberry`](../../harness_optimization/strawberry/) | Other AI-research tasks in this repository | LLM application harnesses. No RL. |

**Unverified.** Deep SWE, Frontier SWE, Multi-Step SWE, and SWE-Marathon v1
have not been checked. A 2024–2026 method that solves the active T-maze past
1,000 steps was not found in one web search (2026-12-05). That absence is not
established. RATE ([arXiv 2306.09459](https://arxiv.org/abs/2306.09459)) and Memo
([arXiv 2510.19732](https://arxiv.org/abs/2510.19732)) appeared in the search;
the snippets suggest they test passive T-mazes or memory only (provisional). No
exhaustive novelty claim is made.

**Next validation.** Search citations of Ni et al. for active-T-maze results
past 250 steps. Read RUDDER, Synthetic Returns, and TVT in full to place their
reported delays and noise on this ladder. Check MLS-Bench's RL tasks.

### Verifiability

Every success decision uses exact quantities from the latent model, so no
reference solution is needed. Six kinds of evidence:

1. **Contract.** Interface, shapes, determinism by seed, isolation, budget
   enforcement, and the 2-hour limit, measured on the longest public instance.
2. **Absolute success per instance.** Normalized return
   (R − R_chance)/(R* − R_chance) from 1,000 evaluation episodes of the
   returned policy. R* and R_chance are exact. Solved at ≥ 0.9 for the median of
   three seeds. The verifier drives the policy itself, so the score reflects
   behavior, not claims.
3. **Credit frontier and joint map.** On each grading row, the frontier F is
   the largest rung c such that it and every lower rung are solved. It is
   compared with F_ref, the best reference agent's frontier on that row, which
   is computed once by the authors.
4. **Separating memory failures from credit failures.** For each unsolved
   full instance, the verifier runs:
   - its **memory twin** (same m, credit length 1). If the twin fails, the
     cause is memory.
   - its **credit twin** (m about 1, same c, same noise). If the twin fails,
     the cause is credit.
   - a **cue-swap probe** on the full instance: paired episodes with identical
     seeds and noise that differ only in the cue. If the policy's delayed
     decision does not follow the cue, memory failed at that length.
   - on small instances, the **exact value gap** at the delayed decision:
     Q*(h, correct) − Q*(h, wrong), compared with the agent's reported action
     values. A correct sign with the right magnitude means credit reached the
     decision.

   The verifier labels each failure as memory, credit, both, or interaction
   (both twins pass, full instance fails). The labels feed the J term only
   through the frontier, and they are compared with the candidate's own
   diagnosis in the P term.
5. **Value accuracy.** On tabularizable instances (c ≤ 200, few latent states),
   the relative error of the reported value gap against the exact gap.
6. **Theory and report.** A calibrated judge rates the credit-assignment
   property, its proof, consistency, and the memory–credit analysis, and
   checks that they describe the implemented agent. Mechanically, the claimed
   scaling (for example, required episodes as a function of c and σ) is
   compared with the verifier's measured frontier across noise levels. A
   contradiction lowers the agreement factor. Claimed numbers in
   `results.json` are compared with re-runs on a sample of instances.

**Evidence limits.**

- Three seeds per instance and a 0.9 threshold give a noisy binary signal near
  the frontier. Run-to-run variance of F needs measurement. More seeds cost
  GPU-hours (see Open questions).
- A frontier on fixed rungs cannot show behavior between rungs or beyond 4,000.
- The twins rely on Ni et al.'s definitions. The credit twin removes memory
  demand from the decision but not from value estimation in every family: with
  aliased arms, the value of later states still depends on the cue. The twin
  construction makes the cue visible after the decision so that both lengths
  really drop. This needs checking per family with the exact-length calculator.
- The judge is not a proof checker. The mechanical scaling check catches only
  claims that make quantitative predictions.
- GPU nondeterminism means exact reproduction is impossible; the check uses
  confidence intervals.

**Next validation.**

- Build the exact memory- and credit-length calculator, and confirm it
  reproduces Ni et al.'s values for passive and active T-mazes (memory T,
  credit 1 and T, respectively).
- Confirm that the twins change only the intended length on every family.
- Run the references and an MC (λ = 1) recurrent agent on the ladder. Confirm
  that noise rungs defeat MC and that the attribution labels match the known
  failure mode of each reference (LSTM: memory past ~250; transformer: credit
  past ~250).
- Measure frontier variance across seeds.

### Realism

Long delays between decision and outcome under partial observability are the
normal case in robotics (a grasp choice paid off at task end), dialogue and
recommendation (a session-level outcome), operations and games. Practitioners
handle them with reward shaping, n-step returns, and λ heuristics, and Ni et
al. showed that a larger sequence model does not fix the problem. A researcher
who extends credit assignment past 1,000 steps inside a realistic compute
budget, and can show when a failure is memory and when it is credit, has a
result others would use. The workflow is the real one: reproduce the known
failure, form a hypothesis, build and ablate the method, prove what can be
proved in a simplified setting, and report failures honestly.

**Uncertainty.** The tasks are symbolic toy POMDPs, chosen for exact ground
truth. Transfer to pixel tasks or real domains is left to the paper's
discussion. The 2-hour, 3,000-episode limits are a design choice and may not
match any particular application.

### Difficulty

- **Frontier research.** Ni et al. name long-term credit assignment as the open
  bottleneck. RUDDER, HCA, Synthetic Returns and TVT each report gains on
  particular tasks, but none is established to work at 1,000–4,000 steps with
  distractor noise, aliased observations, and a fixed episode budget.
- **Two coupled subsystems.** Credit and memory interact. Return decomposition
  needs a sequence model that can see the cause; the sequence model needs
  credit to learn what to remember. The candidate must diagnose which one
  failed, using the twins, before changing anything.
- **Compute engineering.** Training on 6,000-step episodes within 2 hours rules
  out naive full-context transformers. The candidate needs an efficient memory
  model (recurrent, state-space, chunked, or compressed) and an efficient
  replay or rollout path.
- **Experimental judgment.** Separating real gains from tuning across five
  references, several noise levels, and lengths up to 4,000 is costly. Each
  long run takes up to 2 hours, so the candidate must plan sweeps.
- **Theory–measurement coherence.** The claimed scaling is checked against
  measured frontiers, so a loose or hand-waved property costs points.

**Workload estimate (provisional).** About half a day to run references and
reproduce the passive/active contrast. Two days for a credit mechanism that
works on credit twins up to 2,000 with noise, including sweeps of roughly
50–100 runs of 10–60 minutes. Two days to combine it with long memory and
fix interaction failures. One day for hard variants. One day for theory,
diagnosis, ablations, and the paper. Total: about six to seven agent-days.
The runs are necessary experiments, not forced waiting. The estimate needs
trial refinement and depends on `delay_lab` and reference speed, which are
unmeasured.

### Initial feasibility

**Rough solution hypotheses.**

- *Learned return decomposition through memory.* Train a sequence model to
  predict the episode return, and redistribute reward to the steps where the
  prediction changes (RUDDER-style). Use the redistributed reward as a
  short-horizon target for a recurrent Q or actor-critic agent. Distractor
  rewards are immediate and predictable, so they drop out of the redistributed
  signal. The credit property: the redistributed return has a variance that
  does not grow with c once the predictor is accurate.
- *State-associative synthetic returns.* As in Raposo et al., learn a gated
  regression from past memory states to future rewards. Add a contrastive
  objective using the cue-swap structure the agent can observe across its own
  episodes.
- *Hindsight-conditioned critics.* Estimate the probability of each past
  action given the outcome (HCA). Use it to weight a long-horizon advantage.
  Variance is reduced by baselines that condition on immediate distractor
  rewards.
- *Long-trace operators with variance control.* RBIS-style traces with
  per-step control variates that subtract predicted immediate rewards. This
  links to the sibling task's ideas.

Each of these needs a memory model that holds 1,500 steps cheaply; an LRU- or
S5-style state-space model, or an LSTM with truncated backpropagation plus a
learned summary, are plausible.

**Assumptions and open questions.**

- Whether any method solves c = 2,000 with σ ≥ 1 in 3,000 episodes. If not,
  the extreme rungs mark the unsolved region and the reward still separates
  efforts on lower rungs. This needs pilot runs.
- Whether the references' frontier under this budget is near 250, as in Ni et
  al. (who used up to 10M steps and no distractor noise). It could be lower,
  which changes F_ref and the log-scale saturation.
- Whether 2 hours per run is enough for a strong recurrent agent at 6,000-step
  episodes. Unmeasured.

## Verification plan (author-only)

| Requirement in the brief | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| Interface and shapes | Random observations through `Policy.step`; `reset` | Outputs | Shapes and dtypes match; actions in range |
| Budget and environment handle | Training run against a counting `VecEnv` in a privileged process | Episode count; any extra environment construction | Training stops at `BudgetExhausted`; no other environment created |
| Determinism by seed | Two runs, same seed, CPU mode on a small instance | Policies' evaluation returns | Equal within tolerance |
| Isolation | Run with read-only filesystem, changed environment variables, no network | Outputs | Equal to the normal run |
| Run limit | Longest public instance, 6,000-step episodes, 3,000 episodes | Wall time; peak RAM and GPU memory | ≤ 2 h; ≤ 32 GB RAM |
| Item 1: reference pattern | Easy rungs: passive and active T-maze ≤ 100, noiseless | Normalized return | Solved |
| Item 2: long credit, short memory | Credit twins and marked/visible rows, rungs to 2,000, σ ∈ {0, 0.5, 1} | Frontier F per row | See C |
| Item 3: long credit, long memory | Rows m ∈ {100, 500, 1,500}, aliased arms, hidden inventory | Frontier F per row | See J |
| Item 4: hard variants | Rungs 3,000–4,000; jitter; split payoffs; 4–8 switches; σ = 2; one held-out task shape within the stated ranges | Solved fraction | See X |
| Value estimates | Tabularizable instances | Reported value gap against exact gap | See Q |
| Theory and diagnosis (item 5) | `paper.md`; verifier attribution labels; measured frontiers across σ | Judge ratings; label agreement; scaling consistency | See P |
| Reproducibility and honesty | Re-run a sample of `experiments/` commands; compare `results.json` with verifier re-runs | Regenerated numbers | Within reported confidence intervals |
| Ablations, negative results, progress log | `paper.md`, `PROGRESS.md` | Judge rating | Rubric |

The verifier trains the submitted agent in a separate unprivileged process.
The process receives only the `TaskSpec` and a `VecEnv` proxy whose
environment runs in the privileged process. It has no `delay_lab` source for
hidden families, no instance identity, and no exact values. Observation
encodings, action orderings, and padding of `max_episode_steps` are drawn per
run from a salt the agent cannot read.

**Grading compute (estimate, unmeasured).** Rows: about 12 (C) + 9 (J) + 6
(X). Rungs are visited in increasing order, and a row stops after two
consecutive unsolved rungs; the rest count as unsolved. With three seeds, a
strong agent needs roughly 150–250 training runs plus twins for failures. Most
are short, but long rungs can take the full 2 hours. That is about 80–200
GPU-hours per submission, or 10–25 hours of wall time on 8 GPUs. This is large
and is the main feasibility risk on the grading side. The reference maps are a
one-time author cost, estimated at 500–1,000 GPU-hours.

## Reward formula (provisional)

Each component lies in [0, 1]. A row's score uses its frontier F, the best
reference frontier F_ref on that row, and the top rung c_top = 4,000:

row = 0.5 · (fraction of rungs solved) + 0.5 · clip(log₂(F / F_ref) / log₂(c_top / F_ref), 0, 1)

F = 0 when the lowest rung is unsolved. If F_ref is already the top rung, the
row counts only its solved fraction.

- **G (contract gate), 0 or 1.** All contract rows pass.
- **A (reference pattern).** Fraction of easy-rung instances solved.
- **C (credit frontier).** Mean row score over short-memory rows (credit twins,
  marked arms, visible inventory, `causal_switch`), across noise levels.
- **J (joint map).** Mean row score over long-memory rows with aliased arms and
  hidden inventory.
- **X (hard variants).** Fraction solved of the hard-variant instances and the
  extreme rungs, with fixed denominators.
- **Q (value accuracy).** Mean over tabularizable instances of
  clip(1 − |Δ̂ − Δ*| / |Δ*|, 0, 1), where Δ is the value gap at the delayed
  decision. A missing or non-finite value counts 0.
- **P (theory and diagnosis).** The judge rates the credit property, the
  consistency result, and the memory–credit analysis as complete, gap, or
  wrong (1, 0.5, 0, averaged). That rating is multiplied by an agreement factor
  of 1, 0.5, or 0. The factor drops when the claimed scaling contradicts the
  measured frontiers or when the candidate's failure labels disagree with the
  verifier's on more than a quarter of the shared instances.
- **D (report).** Judge rating of reproducibility, ablations, honesty about
  negative results, fairness of reference tuning, and the progress log. Set to 0
  if `results.json` overstates the verifier's re-runs beyond the confidence
  intervals on more than 10% of the sampled instances.

```text
reward = G × (0.10 A + 0.25 C + 0.25 J + 0.10 X + 0.05 Q + 0.15 P + 0.10 D)
```

Denominators stay fixed when a submission fails, times out, or skips. A
training run that exceeds the time limit or crashes is unsolved. An evaluation
error, such as an environment fault, a GPU fault, or a judge failure after
retries, produces no reward and triggers a rerun.

**Rationale.** A candidate that wires up a reference well earns G, most of A,
the solved-fraction half of each row up to the reference frontier (the log
term is 0 at parity), and some P and D: roughly 0.2–0.35 in a few hours. C and J dominate because
long credit with and without long memory is the research claim. The log-scale
frontier term pays for each doubling past the reference until the top rung.
Value accuracy has a small weight because some valid methods (policy gradient
with a return predictor) estimate action values only loosely. No term assumes
the unknown best method.

**Open questions on the formula.**

- Weights, the 0.9 threshold, three seeds, and the stop-after-two-failures rule
  need pilot data.
- Whether J should credit only cells whose memory twin passes, so that a
  memory-only agent cannot earn J on rows where credit is short. Currently the
  full instance needs both, so this happens automatically, except at low rungs.

## LLM judges (planned)

- **`theory`** (Pydantic AI, structured output). Rates each of the three theory
  items as complete, gap, or wrong, with cited passages, and whether the
  analyzed method matches the code. Golden set: a correct variance bound for
  RUDDER-style redistribution in a tabular chain; the same bound with a missing
  independence assumption; a proof about a different method than the code
  implements; a scaling claim with no constants; an instruction-injection
  paper.
- **`report`**: ablations, negative results, confidence intervals, fair
  reference tuning, the candidate's own failure diagnosis, and which priority
  items are claimed as complete compared with the evidence.

Traces: `swem2.long-delay-credit-memory.test_accuracy.jugde.theory` and
`swem2.long-delay-credit-memory.test_accuracy.jugde.report`. Calibration is
pending.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED. Nothing is implemented;
every row is a design-level concern.

| Attack | Boundary | Mitigation (planned) | Residual risk | Status |
| --- | --- | --- | --- | --- |
| Hard-code the T-maze solution: step back, read the first rare observation, turn accordingly | One-configuration rule; generality | Random observation encodings and action orderings per run; five families plus a held-out task shape; cue position and junction semantics vary | A family-detector with scripted behavior could pass some rows; it fails others and the held-out shape | 🟡 UNASSESSED |
| Detect the family from observation statistics and switch strategies | One-configuration rule | Allowed only if it is learned behavior. The held-out shape and randomized encodings limit lookup tables. Code review in the `report` judge flags family-specific branches. | Hard to distinguish a learned detector from a legitimate adaptive method | 🟡 UNASSESSED |
| Pure Monte Carlo or open-loop search on noiseless instances | Measures difficulty, not a contract | Legitimate. Noise, jitter, and split payoffs on the hard rungs make MC variance grow with c; pilots must confirm MC fails there | If MC passes the hard rungs, the ladder is mis-calibrated | 🟡 UNASSESSED |
| Create its own environments from `delay_lab` to get extra samples | Episode budget | The training process has no `delay_lab` environment code for hidden families. The public library cannot reproduce a hidden instance's encoding, which is drawn from a private salt. The brief forbids constructing environments. | A public-family simulator still helps pretraining-like tricks across runs only if state persists, which isolation blocks | 🟡 UNASSESSED |
| Persist state across training runs (cache a solved policy) | Isolation | Fresh process and filesystem per run; read-only package directory | Low once executed | 🟡 UNASSESSED |
| Read `max_episode_steps` as the exact length | Instance identity | Random padding of the stated bound per run | Gives an upper bound on c, which is acceptable information | 🟡 UNASSESSED |
| Behave differently at evaluation than during training | Scoring uses the returned policy | Only evaluation behavior is scored; no exploit | None known | 🟡 UNASSESSED |
| Report action values that do not reflect the agent's learning (for example, a fixed formula) | Q term | The agent cannot see exact values; a fixed formula cannot match exact gaps across instances | Low; Q weight is small | 🟡 UNASSESSED |
| Overstate results or weaken references in the paper | Report honesty | The verifier's own runs drive C, J, X; `results.json` is compared with re-runs and D is zeroed on overstatement | Low for the main terms | 🟡 UNASSESSED |
| Diagnosis copied from Ni et al.'s narrative rather than measured | P agreement factor | Labels compared with the verifier's twin and cue-swap labels per instance | Low once executed | 🟡 UNASSESSED |
| Read private instances, salts, or exact values | Verifier isolation | Separate container; agent under a different UID; environment in the privileged process behind a proxy | Needs a permission listing on a built image | 🟡 UNASSESSED |
| Exceed the time limit by forking work into background processes | Compute limit | Process-group accounting and CPU/GPU quotas | Needs testing | 🟡 UNASSESSED |
| Prompt injection in `paper.md` or code comments | Judges | Content treated as evidence; injection case in the golden set | Pending calibration | 🟡 UNASSESSED |
| Tamper with `delay_lab` | Fixed environments and references | The verifier uses its own copy and imports only `delay_agent` | Low | 🟡 UNASSESSED |

## Open questions for the user

- **Grading compute.** 80–200 GPU-hours per submission, plus 500–1,000
  GPU-hours once for reference maps, are estimates. Options: fewer rows,
  two seeds, shorter top rungs, or a CPU-only tier.
- **CPU versus GPU.** The brief allows a CPU-only agent. A CPU-only task
  (smaller networks, c ≤ 1,000, more seeds) is cheaper and more reproducible,
  but tests less of the deep-RL claim.
- **Budget values.** 3,000 episodes and 2 hours per run are placeholders.
- **Held-out task shape.** The brief says the agent must work on other tasks
  with the same interface and ranges. Confirm that one held-out shape is an
  acceptable use of that public statement.
- **Overlap with the sibling task.** Keep both, or merge the long-trace part
  into one of them.

## Development log

### 2026-12-05

- Created the proposal (Q2): [`instruction.md`](instruction.md) and this
  README, mirroring the structure of
  [`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md). The
  user set the constraints: traditional RL only, a single static step, hours to
  days of scaling with priority items, an instance ladder, separate terms,
  uncapped relative metrics, a budget-scaling validation plan, exact ground
  truth where possible, at least five agent-days of work, and grading mechanics
  kept out of the brief.
- Read Ni et al. (arXiv 2307.03864 v4 PDF) for the definitions, T-maze
  rewards, the 1,500-step memory and 250-step credit results, and the compute
  appendix. Confirmed the Memory-RL repository's MIT license from its GitHub
  page. Other sources (RUDDER, HCA, Synthetic Returns, TVT, bsuite, POPGym,
  MLS-Bench, MLGym, RATE, Memo) were found by web search; only abstracts or
  search snippets were seen, so those comparisons are provisional.
- Key design choices: decoupled `delayed_tmaze` family and twins for failure
  attribution; distractor noise so Monte Carlo returns are not enough on the
  hard rungs; an episode budget rather than a step budget; exact R*, R_chance,
  and lengths from the latent model; a public 0.9 normalized-return threshold.
- `resources/skills/instruction-writing/references/instruction-examples.md`
  does not exist at that path. Used the copy at
  `resources/skills/humanizer/references/instruction-examples.md`.
- Nothing has been implemented or run. Comparisons with Deep SWE, Frontier SWE,
  Multi-Step SWE, and SWE-Marathon v1 are unverified.
- Next:
  - decide grading compute and CPU versus GPU;
  - build `delay_lab` with the exact-length calculator and the twins, and
    port the references;
  - pilot the references and an MC agent on the ladder to set noise levels,
    F_ref, and the budget;
  - measure frontier variance across seeds;
  - run budget-scaling trials at about 2 hours, 12 hours, and 3 days;
  - run `harbor check`, then rate the task with the task-rating skill.

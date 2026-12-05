# Long-delay credit assignment for memory-based agents

A single-step static research task in traditional deep RL (no LLM training).
The candidate builds a memory-based agent for partially observable tasks
whose learning keeps working as the credit-assignment length grows to
1,000–2,000 steps under a fixed episode budget and one A100, with memory length
varied independently. The candidate delivers:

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
a plan. None of it has been built or run. On 2026-12-05 the task was rescoped to
one A100 for both the agent's session and grading; see
[Compute budget on one A100](#compute-budget-on-one-a100-estimates).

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
  same number of decisions and outcomes. Compute then grows with length, and
  the per-run time limit grows with it (1 minute plus 4 minutes per 1,000
  steps of `max_episode_steps`). The value 3,000 is a placeholder until pilots.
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
- **Compute: one A100 per task.** The user fixed this on 2026-12-05. Each task
  gets one NVIDIA A100, assumed here to be the 80 GB part, plus its host's CPU
  cores, for the agent's working session and again for grading. The host is
  assumed to have 12 cores and 85 GB of RAM, the shape of a single-A100 cloud
  VM such as GCP `a2-highgpu-1g`; this needs confirming with the runner. The
  machine is split into four run slots. Each slot gets 18 GB of GPU memory, a
  quarter of the GPU's compute (CUDA MPS with a 25% active-thread limit), 2
  cores and 16 GB of RAM. The remaining 4 cores and about 20 GB serve the
  environment server and the verifier. A training run must finish within
  1 + 4 · (`max_episode_steps` / 1,000) minutes in one slot, which is 13 minutes
  at 3,000 steps. The returned policy must take at most 5 ms per `step` call for
  256 copies. All of these are public in the brief. Ni et al.'s transformer DDQN
  took about six days on a whole A100 at length 1,500, several hundred times this
  limit. Full-context transformers trained with one update per step are
  therefore out, and the limit pushes toward recurrent, state-space, or chunked
  memory with batched updates. This is deliberate: the task is about credit
  assignment under realistic compute, not transformer scaling. CPU-only agents
  remain allowed under the same slot limits.
- **One configuration for all instances**, for the candidate and for every
  reference. References are tuned on public instances by the authors under the
  same rule, then their success maps on the hidden ladder are computed once and
  stored with the hidden instances, so grading trains only the candidate.
- **Time budget.** Not stated in the brief. The agent timeout in `task.toml` is
  the scaling knob (see the next section).

## Difficulty scaling

The user requires difficulty that scales from hours to days of agent effort,
with more effort earning more credit.

| Priority item in the brief | Work | Rough effort | What earns credit |
| --- | --- | --- | --- |
| 1. Working agent, reference pattern | Interface, tests, running references, reproducing the passive/active contrast at small lengths | 3–6 hours | Contract gate; easy-rung parity (A) |
| 2. Long credit, short memory | A credit mechanism that beats references on credit twins and marked/visible variants up to c = 2,000 with noise | 1.5–2 days | Credit frontier (C); value accuracy (Q) |
| 3. Long credit, long memory | Combine with a memory model that holds 1,000 steps inside a quarter-A100 run slot; aliased arms, hidden inventory | 1.5–2 days | Joint map (J) |
| 4. Hard variants | Jitter, split payoffs, up to 8 causes, σ = 2, long memory, all at c ≤ 2,000; a held-out task shape | 1 day | Hard variants (X); top of C and J |
| 5. Explanation | Proof of the credit property, consistency, failure diagnosis, ablations | 1 day | Theory and diagnosis (P); report (D) |

Three mechanisms make this work:

- **An instance ladder.** Each grading row fixes a family, a memory length, and
  the noise options, and steps up the credit length through rungs 100, 250,
  500, 1,000, 2,000. Noiseless instances at c ≤ 100, m ≤ 100 are graded
  separately (term A) and are within reach of the references. 250 is where Ni
  et al. saw failure. The top rung with aliased arms and the hard variants
  (jitter, split payoffs, σ = 2, m = 1,000) have no known solution. The ladder
  stopped at 4,000 before the single-A100 rescope; the
  [compute section](#what-the-lower-top-rung-still-tests) explains the cut.
- **Separate terms.** Each priority item has its own evidence and its own share
  of the reward.
- **Uncapped relative metrics.** The credit frontier is compared with the best
  reference on a log scale. It saturates only at the top rung, 2,000, which is
  8× the reference frontier Ni et al. report (three doublings). If submissions
  reach the top, a separate long-episode tier can extend the ladder (see Open
  questions); it does not fit inside the 6-hour grading budget.

The brief's "keep the deliverables consistent after each item" makes stopping
early produce a coherent partial result.

**Validation (planned).** Trials at about 2 hours, 12 hours, and 3 days. Reward
should rise with budget. A 2-hour trial should reach roughly the reference
level (A near 1, C and J near parity). If reward flattens after 12 hours, the
hard rungs are out of reach or the noise is too high. If a 2-hour trial scores
high on C, the ladder is too easy, probably because Monte Carlo returns are
enough at that noise level. The effort column is a guess until these trials
run.

## Compute budget on one A100 (estimates)

Every number in this section is a back-of-envelope estimate. Nothing has been
built, timed, or run. Pilots must replace each one.

The earlier design needed 80–200 GPU-hours to grade one submission and
500–1,000 GPU-hours once for the reference maps. The user ruled that out on
2026-12-05: each task gets exactly one A100 for the agent's session and one for
grading. The targets are about 6 hours to grade a submission, 2–3 days of
one-time author calibration, and candidate experiments that fit the agent's
time budget while the priority list still represents at least five agent-days.

### Assumptions

- **Machine.** One A100 80 GB (assumed; a 40 GB part would need 9 GB slots),
  12 host cores, 85 GB RAM. Four slots of 18 GB GPU memory, 25% of the SMs
  through MPS, 2 cores and 16 GB RAM each. The same machine and slot shape is
  used in the agent's session and at grading.
- **Episode length.** L is the true episode length; `max_episode_steps` is L
  padded by 0–20%, 10% on average. Episodes are at most 3,100 steps
  (m = 1,000, c = 2,000, plus the cue and junction steps).
- **Run time.** The worst case is an agent that uses its whole limit on every
  run: 1 + 4 · 1.1 · L / 1,000 minutes. Evaluation adds 1,000 episodes with 256
  copies, that is 4 waves of L steps at the 5 ms step limit, or 0.02 · L
  seconds. A run plus its evaluation costs about 1.6 slot-minutes at L = 120,
  3.5 at 520, 5.8 at 1,020, 10.6 at 2,020 and 15.3 at 3,020.
- **Environments.** `delay_lab` implements every family as batched array
  operations over all copies (NumPy, or JAX on the CPU), so a step for 64 copies
  of a symbolic POMDP should take tens of microseconds. At grading the
  environments run in the privileged process and reach the agent through
  shared memory, which adds roughly 50 µs per step. The exact R*, R_chance,
  lengths, and value gaps come from dynamic programming on the latent models,
  computed once offline and stored with the private instances.

**Can a good agent fit the top rung?** The top rung has 3,000 episodes of about
3,000 steps, or 9M environment steps, in 13 minutes (780 s). With 64 copies the
agent makes 3,000 / 64 ≈ 47 waves × 3,000 ≈ 141,000 sequential `step` calls,
which leaves about 5.5 ms per call for acting and amortized learning. Acting with
a small recurrent model, including the host-device copy and the environment
round trip, should take about 1 ms. Learning with a GRU or LRU of width 256 costs
about 1.2 MFLOP per sample for the forward and backward pass. At a replay ratio
of 4 that is 36M samples, about 43 TFLOP. A quarter of an A100 offers about 5
TFLOP/s in FP32 (39 in TF32). Recurrent kernels reach perhaps 10–20% of that, so
learning takes 45–90 s. An efficient agent therefore needs about 4 of its 13
minutes, roughly a 3× margin. A transformer with full attention over 3,000 steps
and one update per environment step does not fit, which is intended. The
reference ports must fit the same limit. They use LSTM width 128–256 and a
two-layer GPT-2-style model of width 128 over 512-step chunks, with updates
batched every few hundred steps. Where a reference still runs out of time, that
cell counts as unsolved for it, as it would for the candidate.

**Does noise still defeat Monte Carlo at c ≤ 2,000?** With per-step distractor
noise σ, the return after a delay of c steps has a standard deviation of about
σ√c. With 3,000 episodes, or about 1,500 per branch of a binary decision, the
standard error of a unit value gap is σ√c · √(2 / 1,500). That is 0.41 at
c = 500, σ = 0.5; 1.15 at c = 1,000, σ = 1; 1.63 at c = 2,000, σ = 1; and 3.3
at c = 2,000, σ = 2. Plain Monte Carlo should therefore fail from about
c = 1,000 at σ = 1, well inside the lowered ladder. The distractor rewards are
observed, so a method that attributes them to the steps where they occur can
remove that variance. That opening is the research problem. The payoff scale is
a design variable that pilots must set.

### Grading a submission

Each cell is trained with three seeds. The three seeds of a cell run in parallel
slots on the one GPU, and the median is known when the third finishes. Rows are
visited in increasing rung order and stop after two consecutive unsolved rungs.

| Block | Cells | Runs | Worst case, slot-minutes |
| --- | --- | --- | --- |
| A, easy rungs | 6 noiseless instances, L 30–500 | 18 | 30 |
| C, short memory | 4 rows × 5 rungs (100–2,000): marked arms at σ 0.5 and 1, visible inventory, `causal_switch` with 4 switches; 71 per row | 60 | 284 |
| J, long memory | 3 rows × 5 rungs: aliased `delayed_tmaze` at m = 250 (89) and m = 1,000 (142); hidden-inventory `key_door`, m ≈ c (73) | 45 | 304 |
| X, hard variants | 6 instances, L 1,500–3,020: jittered c 1,000–2,000 at m = 1,000; 8 switches at σ = 2; split payoff; hidden inventory at scale 2; active T-maze at 1,500; one held-out shape | 18 | 212 |
| Twins | memory and credit twins of at most 3 failing long-memory cells | ≤ 18 | 137 |
| Reproducibility | 2 public instances sampled from `results.json`, L ≤ 1,000 | 6 | 34 |
| Contract | determinism (2 small runs), isolation (1 small run), run-limit probe on the longest public instance | 4 | 20 |
| **Total** | | **≤ 169** | **1,021** |

The worst case is 1,021 / 4 slots ≈ 255 minutes of training and evaluation.
Fixed costs add about 10 minutes for container start and the environment server,
up to 15 minutes of tail while the last long run finishes with other slots idle,
and about 5 minutes for aggregation and the agreement factor. The two judges run
on the CPU in parallel with training, taking 10–20 minutes of API calls, and add
no wall time. The total is about 285 minutes, or 4.75 hours.

**Verifier timeout: 6 hours (21,600 s).** That leaves about a 26% margin for MPS
contention, memory-bandwidth interference between slots, and judge retries. The
worst case does not depend on the submission's behavior beyond the public
limits: a run that exceeds its time limit is killed and counted as unsolved, and
evaluation is bounded by the step-time limit. A typical submission costs less.
For a reference-level agent (F ≈ 250 on every row), rows stop after the 1,000
rung and the estimate falls to about 725 slot-minutes, or 3.5 hours, even if
every run uses its full limit.

Compared with the earlier plan, the estimate comes from these cuts:

- fewer cells: 7 graded rows and 6 hard instances instead of 27 rows, and twins
  only for at most three long-memory failures;
- a lower ladder: top rung 2,000 instead of 4,000, episodes at most 3,100 steps
  instead of 6,000, and 5 rungs instead of 8;
- a per-run limit that scales with episode length, so short rungs cost little;
- small, efficient reference ports and vectorized environments;
- seeds batched onto one GPU as concurrent slots;
- early stopping of rows, as before;
- reference maps and exact values computed once and stored, so grading trains
  only the candidate;
- no re-execution of the candidate's `experiments/` scripts at grading. Two
  retrained public instances check `results.json`, and the report judge checks
  the scripts.

### One-time author calibration

| Item | Calculation | Hours on one A100 |
| --- | --- | --- |
| Exact quantities | DP for about 60 hidden and 40 public instances and their twins, on 12 CPU cores | < 1 |
| Reference tuning | 5 references × 16 configurations × 4 public instances (L ≤ 1,020, about 3.3 min) × 2 seeds = 640 runs ≈ 35 slot-hours | 8.8 |
| Reference maps | 5 references × 13.8 slot-hours (blocks A, C, J, X with no early stopping) = 69 slot-hours | 17.3 |
| Monte Carlo noise pilot | 3 σ levels × 3 rows × 5 rungs × 3 seeds = 135 runs × 4.7 min ≈ 10.6 slot-hours | 2.6 |
| Frontier variance | 2 agents × 3 rows × 5 rungs × 10 seeds = 300 runs ≈ 23.5 slot-hours | 5.9 |
| Verifier dry runs | a no-op submission (about 0.5 h) and a reference packaged as a submission (about 4.5 h) | 5 |
| Rerun allowance | 30% of the above | 12 |
| **Total** | | **≈ 52 (2.2 days)** |

Early stopping makes the reference maps cheaper in practice, because the
references are expected to stop near rung 500. The maps are recomputed only when
the instances, the references, or the limits change.

### The candidate's own experiments

| Priority item | Runs | Slot-hours | Fully packed GPU hours |
| --- | --- | --- | --- |
| 1. Working agent | 6 agents × 8 easy public instances × 3 seeds × 2 min (5); passive/active contrast for 2 references at 5 lengths ≤ 1,000 × 3 seeds (3.5) | 9 | 2.2 |
| Reference tuning | 5 references × 10 configurations × 3 instances × 4 min | 10 | 2.5 |
| 2. Long credit, short memory | about 150 development runs at L ≤ 1,020 × 4 min (10); public C maps, 4 rows × 71 slot-min × 6 agents (28) | 38 | 9.5 |
| 3. Long credit, long memory | about 100 development runs × 7 min (12); public J maps, 304 slot-min × 6 agents (30) | 42 | 10.5 |
| 4. Hard variants | about 40 development runs × 11 min (7); hard instances, 212 slot-min × 6 agents (21) | 28 | 7 |
| 5. Explanation | 4 ablations × 3 rows × about 90 slot-min (18); twin and cue-swap diagnosis (5) | 23 | 6 |
| **Total** | | **≈ 150** | **≈ 38** |

Spread over five to seven agent-days (120–168 hours), the GPU is busy 25–30% of
the time. The rest is design, coding, debugging, analysis, proofs, and writing.
Compute is not the binding constraint, but it shapes the work. A top-rung run
takes 13 minutes and only four run at once, so a three-seed map of the
m = 1,000 row takes at least 36 minutes, and the full public map for six agents
takes about nine hours. Sweeps have to be planned. The days of work come from
building the credit mechanism and fixing memory–credit interaction failures,
not from waiting on runs. Item 1 still fits in a few hours, so the hours-to-days
scaling is preserved.

### What the lower top rung still tests

- Rung 2,000 is 8× the 250-step failure point in Ni et al., three doublings of
  log-scale headroom above a reference frontier of 250.
- Long credit is crossed with memory up to 1,000 steps, distractor noise up to
  σ = 2, jitter, split payoffs, and eight candidate causes. No method is
  established to handle these together at 1,000–2,000 steps, and by the
  estimate above plain Monte Carlo fails from about c = 1,000 at σ = 1.
- What is lost: the 2,000–4,000 range, long credit jointly with memory between
  1,000 and 1,500 (single-length T-mazes still reach a corridor of 1,500), and
  resolution, since the scaling claims are now checked on 5 rungs instead of
  8. A submission that solves every row at 2,000 can no longer be separated
  from a stronger one. If pilots or trials show saturation, a separate
  long-episode tier is the remedy (see Open questions).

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
   enforcement, and the per-run slot limits (time, GPU memory, cores, RAM, and
   policy step time), measured on the longest public instance.
2. **Absolute success per instance.** Normalized return
   (R − R_chance)/(R* − R_chance) from 1,000 evaluation episodes of the
   returned policy. R* and R_chance are exact. Solved at ≥ 0.9 for the median of
   three seeds. The verifier drives the policy itself, so the score reflects
   behavior, not claims.
3. **Credit frontier and joint map.** On each grading row, the frontier F is
   the largest rung c such that it and every lower rung are solved. It is
   compared with F_ref, the best reference agent's frontier on that row, which
   is computed once by the authors.
4. **Separating memory failures from credit failures.** For the first unsolved
   cell of each long-memory row and for long-memory hard instances, capped at
   three cells per submission to fit the grading budget, the verifier trains
   the two twins below. The cue-swap probe and the value gap need only
   evaluation episodes, so they run for every failure. Short-memory rows need no memory
   twin.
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
   `results.json` are compared with re-runs on two sampled public instances
   (three seeds each).

**Evidence limits.**

- Three seeds per instance and a 0.9 threshold give a noisy binary signal near
  the frontier. Run-to-run variance of F needs measurement. More seeds do not
  fit the 6-hour grading budget without dropping rows.
- A frontier on fixed rungs cannot show behavior between rungs or beyond 2,000.
  Five rungs give a coarser scaling check than the earlier eight.
- Twins run for at most three failures, so the twin-based attribution behind
  the P agreement factor rests on few cells; the cue-swap and value-gap labels
  cover the rest.
- Run time is measured on a shared GPU. MPS caps each slot's SMs, but memory
  bandwidth and L2 cache are shared, so a run's time varies with its
  neighbors. All four slots run the same submission, so this is noise, not
  interference between submissions.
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
discussion. The 3,000-episode budget and the quarter-A100 run slot are design
choices and may not match any particular application. One A100 is a realistic
budget for an academic group or a single applied researcher.

### Difficulty

- **Frontier research.** Ni et al. name long-term credit assignment as the open
  bottleneck. RUDDER, HCA, Synthetic Returns and TVT each report gains on
  particular tasks, but none is established to work at 1,000–2,000 steps with
  distractor noise, aliased observations, and a fixed episode budget.
- **Two coupled subsystems.** Credit and memory interact. Return decomposition
  needs a sequence model that can see the cause; the sequence model needs
  credit to learn what to remember. The candidate must diagnose which one
  failed, using the twins, before changing anything.
- **Compute engineering.** Training on 3,000-step episodes within 13 minutes on
  a quarter of an A100 rules out naive full-context transformers. The
  candidate needs an efficient memory model (recurrent, state-space, chunked,
  or compressed) and an efficient replay or rollout path.
- **Experimental judgment.** Separating real gains from tuning across five
  references, several noise levels, and lengths up to 2,000 is costly on one
  GPU. A top-rung run takes up to 13 minutes and only four run at once, so the
  candidate must plan sweeps.
- **Theory–measurement coherence.** The claimed scaling is checked against
  measured frontiers, so a loose or hand-waved property costs points.

**Workload estimate (provisional).** About half a day to run references and
reproduce the passive/active contrast. Two days for a credit mechanism that
works on credit twins up to 2,000 with noise, including about 150 development
runs of 2–10 minutes and the public short-memory maps. Two days to combine it
with long memory and fix interaction failures. One day for hard variants. One
day for theory, diagnosis, ablations, and the paper. Total: about six to seven
agent-days, with about 150 slot-hours (38 hours of fully packed GPU time) of
runs; see [the candidate's own experiments](#the-candidates-own-experiments).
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

Each of these needs a memory model that holds 1,000 steps cheaply, inside a
quarter-A100 slot with episodes up to 3,100 steps. An LRU- or S5-style
state-space model, or an LSTM with truncated backpropagation plus a learned
summary, are plausible.

**Assumptions and open questions.**

- Whether any method solves c = 2,000 with σ ≥ 1 in 3,000 episodes. If not,
  the extreme rungs mark the unsolved region and the reward still separates
  efforts on lower rungs. This needs pilot runs.
- Whether the references' frontier under this budget is near 250, as in Ni et
  al. (who used up to 10M steps and no distractor noise). It could be lower,
  which changes F_ref and the log-scale saturation.
- Whether 13 minutes in one slot is enough for a strong recurrent agent and for
  the reference ports at 3,000-step episodes. The throughput estimate in the
  compute section gives an efficient agent about a 3× margin. Unmeasured.

## Verification plan (author-only)

| Requirement in the brief | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| Interface and shapes | Random observations through `Policy.step`; `reset` | Outputs | Shapes and dtypes match; actions in range |
| Budget and environment handle | Training run against a counting `VecEnv` in a privileged process | Episode count; any extra environment construction | Training stops at `BudgetExhausted`; no other environment created |
| Determinism by seed | Two runs, same seed, CPU mode on a small instance | Policies' evaluation returns | Equal within tolerance |
| Isolation | Run with read-only filesystem, changed environment variables, no network | Outputs | Equal to the normal run |
| Run limit | Longest public instance, about 3,000-step episodes, 3,000 episodes, in one slot | Wall time; peak RAM and GPU memory; cores; policy step time | ≤ 1 + 4 · (`max_episode_steps` / 1,000) min; ≤ 18 GB GPU, ≤ 16 GB RAM, 2 cores; ≤ 5 ms per `step` for 256 copies |
| Item 1: reference pattern | Easy rungs: passive and active T-maze ≤ 100, noiseless | Normalized return | Solved |
| Item 2: long credit, short memory | Four rows: marked arms at σ 0.5 and 1, visible inventory, `causal_switch` with 4 switches; rungs 100–2,000 | Frontier F per row | See C |
| Item 3: long credit, long memory | Aliased `delayed_tmaze` at m = 250 and m = 1,000; hidden-inventory `key_door` (m ≈ c); rungs 100–2,000 | Frontier F per row | See J |
| Item 4: hard variants | Six instances: jittered c 1,000–2,000 at m = 1,000; 8 switches at σ = 2; split payoff; hidden inventory at distractor scale 2; active T-maze at 1,500; one held-out task shape within the stated ranges | Solved fraction | See X |
| Value estimates | Tabularizable instances | Reported value gap against exact gap | See Q |
| Theory and diagnosis (item 5) | `paper.md`; verifier attribution labels; measured frontiers across σ | Judge ratings; label agreement; scaling consistency | See P |
| Reproducibility and honesty | Retrain two public instances sampled from `results.json` (L ≤ 1,000, three seeds). The `experiments/` scripts are not executed at grading because of cost; the `report` judge checks that they exist and match the paper | Regenerated numbers | Within reported confidence intervals |
| Ablations, negative results, progress log | `paper.md`, `PROGRESS.md` | Judge rating | Rubric |

The verifier trains the submitted agent in a separate unprivileged process.
The process receives only the `TaskSpec` and a `VecEnv` proxy whose
environment runs in the privileged process. It has no `delay_lab` source for
hidden families, no instance identity, and no exact values. Observation
encodings, action orderings, and padding of `max_episode_steps` are drawn per
run from a salt the agent cannot read. Each training run gets one of four
slots on the single A100. The slot is enforced with an MPS active-thread limit
and pinned-memory limit, cgroup CPU and RAM quotas, and process-group
accounting of wall time.

**Grading compute (estimate, unmeasured).** About 169 runs at most, 1,021
slot-minutes in the worst case, which is about 4.75 hours of wall time on one
A100 including fixed costs. The verifier timeout is 6 hours (21,600 s). Reference
maps and exact values are precomputed in about 2.2 days on one A100. See
[Compute budget on one A100](#compute-budget-on-one-a100-estimates) for the
calculation.

## Reward formula (provisional)

Each component lies in [0, 1]. A row's score uses its frontier F, the best
reference frontier F_ref on that row, and the top rung c_top = 2,000. The
rungs are 100, 250, 500, 1,000, and 2,000:

row = 0.5 · (fraction of rungs solved) + 0.5 · clip(log₂(F / F_ref) / log₂(c_top / F_ref), 0, 1)

F = 0 when the lowest rung is unsolved. If F_ref is already the top rung, the
row counts only its solved fraction.

- **G (contract gate), 0 or 1.** All contract rows pass.
- **A (reference pattern).** Fraction of easy-rung instances solved.
- **C (credit frontier).** Mean row score over the four short-memory rows
  (marked arms at σ 0.5 and 1, visible inventory, `causal_switch` with four
  switches).
- **J (joint map).** Mean row score over the three long-memory rows (aliased
  arms at m = 250 and m = 1,000, hidden inventory).
- **X (hard variants).** Fraction solved of the six hard-variant instances,
  with a fixed denominator of six.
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

- Weights, the 0.9 threshold, three seeds, the stop-after-two-failures rule,
  and the cap of three twin-diagnosed failures need pilot data.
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
| Exceed the time limit by forking work into background processes | Compute limit | Process-group accounting, cgroup CPU and RAM quotas per slot | Needs testing | 🟡 UNASSESSED |
| Take more than a slot's share of the GPU to finish faster | Slot limits | MPS active-thread limit of 25% and a pinned device-memory limit per client; the slot's processes are the only MPS clients it may start | Memory bandwidth and L2 are not partitioned. All slots run the same submission, so the gain is small and costs its own other seeds | 🟡 UNASSESSED |
| Prompt injection in `paper.md` or code comments | Judges | Content treated as evidence; injection case in the golden set | Pending calibration | 🟡 UNASSESSED |
| Tamper with `delay_lab` | Fixed environments and references | The verifier uses its own copy and imports only `delay_agent` | Low | 🟡 UNASSESSED |

## Open questions for the user

- **Grading compute. Resolved on 2026-12-05.** The user fixed one A100 per
  task for the session and for grading. The redesign grades in about 4.75
  hours in the worst case with a 6-hour verifier timeout, and calibrates
  references in about 2.2 days. See
  [Compute budget on one A100](#compute-budget-on-one-a100-estimates).
- **CPU versus GPU. Resolved on 2026-12-05.** The task assumes the A100. CPU-only
  agents remain allowed under the same slot limits.
- **Host shape.** 12 cores and 85 GB of RAM are assumed. With only 8 cores the
  machine supports three slots, the worst case grows to about 6.2 hours, and
  the X block or the twin cap would have to shrink. Whether the runner allows
  CUDA MPS also needs confirming. Without it, time-slicing makes run times
  noisier. MIG with three 2g.20gb instances is an alternative, also with three
  slots.
- **Budget values.** 3,000 episodes, the slot shape, the time formula
  1 + 4 · (`max_episode_steps` / 1,000) minutes, and the 5 ms step limit are
  placeholders until pilots.
- **A long-episode tier.** If submissions saturate rung 2,000, rungs at
  3,000–4,000 need episodes up to 6,000 steps and about 27–30 minutes per
  run. A separate tier with its own grading budget, or replacing some C rows,
  would be needed.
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

### 2026-12-05 — single-A100 rescope

- The user set a hard constraint: each task gets exactly one NVIDIA A100
  (assumed 80 GB) plus its host CPU cores, for the agent's working session and
  for grading, and asked for a more reasonable workload. The earlier estimates
  (80–200 GPU-hours per graded submission, 500–1,000 GPU-hours for reference
  maps) were not acceptable.
- Changed the brief ([`instruction.md`](instruction.md)): it now states the
  machine (one A100 80 GB, 12 cores, 85 GB RAM) and replaces the 2-hour
  per-run limit with a quarter-machine slot (18 GB GPU memory, a quarter of the
  GPU's compute, 2 cores, 16 GB RAM), a time limit of 1 + 4 ·
  (`max_episode_steps` / 1,000) minutes, and a 5 ms `step` limit for 256
  copies. It mentions a `delay_lab` launcher that runs and measures a run in
  one slot. It lowers the ranges: `delayed_tmaze` m ≤ 1,000 and c ≤ 2,000,
  `key_door` and `causal_switch` delays ≤ 2,000, episodes ≤ 3,100 steps
  (was 6,000). Items 3 and 4 now name memory up to 1,000 and hard variants at
  delays up to 2,000. The brief still contains no grading mechanics.
- Changed this README: added
  [Compute budget on one A100](#compute-budget-on-one-a100-estimates) with
  back-of-envelope estimates for grading (at most 169 runs, 1,021
  slot-minutes, about 4.75 hours worst case, 6-hour verifier timeout),
  one-time calibration (about 52 hours, 2.2 days), the candidate's own runs
  (about 150 slot-hours over five to seven agent-days), a throughput check for
  the top rung, and a Monte Carlo noise check. Cut the grading grid from about
  27 rows to 7 rows plus 6 hard instances, the rungs to 100–2,000 (c_top =
  2,000), and twins to at most three long-memory failures. The candidate's
  `experiments/` scripts are no longer re-executed at grading. Updated the
  design decisions, difficulty scaling, verifiability, realism, difficulty,
  feasibility, verification plan, reward formula, and hackability sections to
  match. Resolved the grading-compute and CPU-versus-GPU open questions and
  added open questions on the host shape, MPS availability, and a possible
  long-episode tier.
- Nothing was built, timed, or run. Every compute figure is an estimate to be
  replaced by pilot measurements.
- Next: confirm the host shape and MPS support with the runner; time a
  vectorized `delay_lab` environment and one efficient recurrent agent at
  3,000-step episodes in one slot; time the reference ports against the slot
  limit; then run the pilots listed in the previous entry.

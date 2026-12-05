# Trace operator with deep transfer

A single-step static research task. The candidate designs an off-policy
multi-step return operator that must:

- be safe in the tabular case: a sup-norm contraction to Q^π for any behavior
  policy, checked exactly by enumeration;
- carry credit across long off-policy delays better than Retrace(λ) and RBIS
  in tabular environments;
- improve a fixed replay-based deep Q-learning agent on MinAtar and on
  long-delay MinAtar variants, compared with Retrace, RBIS, Peng's Q(λ),
  n-step, and uncorrected returns on the same agent.

The same JAX code serves both tiers through one functional interface
(`make_operator(spec)` returning `init`, `observe`, `targets`). The candidate
delivers the operator, a paper with proofs, and reproducible experiments. The
brief lists five requirements in priority order, so the same task rewards a
few hours or several days of work.

Status: **proposal** (proposal Q5). Only [`instruction.md`](instruction.md)
and this README exist. There is no `credit_lab` library, deep agent, verifier,
`task.toml`, or oracle. Every verification, compute, and reward detail below
is a plan; none has been run.

## Relationship to earlier designs

- **Tabular tier.** Taken from the `trace-operator` proposal at commit
  `7470cfd8` (`tasks/static/ai_research/credit_assignment/trace-operator/`):
  the `make_operator` / `observe` / `targets` interface, the prefix rule,
  exact enumeration-based contraction and fixed-point checks on small MDPs,
  and the `key_door`, `umbrella`, `discount_chain`, and `sparse_random`
  families with the same parameter ranges. That folder was later renamed and
  rewritten as Q1,
  [`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md).
- **What is new.** A deep tier, in which the operator's targets train a
  convolutional Q-network from replayed windows. The interface becomes
  functional and JAX-traceable so the deep agent can `jit` and `vmap` it over
  seeds, and so the same code runs in both tiers.
- **Q1 versus Q5.** Q1 extends the tabular task to linear function
  approximation, where exact ground truth survives and stability is the open
  problem. Q5 keeps the exact tabular safety tier and asks whether the operator
  transfers to a deep agent, where ground truth is measured returns. The two
  are alternatives; this one trades exactness in the second tier for realism.

## Design decisions

- **One functional interface for both tiers.** `make_operator(spec)` returns a
  `NamedTuple` of pure functions: `init(key)`, `observe(aux, batch, key)`, and
  `targets(aux, batch)`. Pure functions let the deep agent `jit` and `vmap`
  the operator over seeds on one GPU, and let the tabular verifier evaluate
  millions of enumerated paths in one batched call. Mutable operator objects,
  as in the `7470cfd8` design, would block both. The cost is that the candidate
  must write traceable JAX, which is how much current RL research code is
  written.
- **JAX, not PyTorch.** Fully on-device MinAtar environments (as in
  [gymnax](https://github.com/RobertTLange/gymnax)) with a vmapped agent give
  many seeds per GPU-hour, which is what makes the variance control below
  affordable. The speed claims behind this choice come from search snippets
  and are unmeasured for this agent.
- **Same rule everywhere.** The brief forbids branching on the observation
  shape, float type, or anything that identifies the tier. The verifier runs
  the exact safety check a second time on tabular MDPs disguised as deep
  inputs (states rendered into 10 × 10 × C grids, float32, deep-sized batches),
  so a tier switch fails the safety tier. See the hackability table.
- **The prefix rule holds on windows.** G(b, i) reads only window b from index
  i onward. This keeps R_z well defined per state-action pair in the tabular
  tier, as before, and matches how sequence-replay agents compute targets.
- **Markov observations in the deep tier.** The `delayed` family adds channels
  for the withheld sum and the countdown, and `key_door_pixel` shows the key.
  This separates credit assignment from memory, following the distinction in
  [Ni et al. (NeurIPS 2023)](https://arxiv.org/abs/2307.03864), so a
  feed-forward network suffices and an operator gain is not confounded with a
  recurrent architecture. Recurrent R2D2-style replay is therefore out of
  scope; the agent borrows R2D2's windowed sequence replay but not its LSTM.
- **The agent is fixed, including its learning rate.** The comparison then
  isolates the operator. Reference operators get their λ or n tuned per family
  by the authors on separate tuning seeds; the candidate gets one configuration
  everywhere. That favors the references on purpose.
- **Normalization is public, the hidden instances are not.** The brief tells
  the candidate to normalize deep returns between a random policy and the best
  reference and to aggregate with IQM and bootstrap CIs. That is good practice
  the candidate should follow anyway. Hidden seeds, delays, distractor
  lengths, and games are drawn inside the published ranges, plus "other games
  of this kind", which the brief discloses.
- **Time budget.** Not stated in the brief. The agent timeout in `task.toml`
  is the scaling knob.

## Compute assumptions and run-to-run variance

**Hardware.** One data-center GPU (A100 or H100 class, at least 40 GB) and 16
CPU cores for the candidate, stated in the brief as "one GPU and 16 CPU cores".
MinAtar is small: the observation is 10 × 10 × C and the MinAtar DQN network
is a single convolution layer and one hidden layer
([Young and Tian, 2019](https://arxiv.org/abs/1903.03176)). The
[Revisiting Rainbow](https://arxiv.org/abs/2011.14826) authors report roughly
12–14 hours per MinAtar agent on a P100 with a non-vectorized setup (snippet
only). A JAX agent that keeps environments on the GPU and vmaps seeds should
be far faster; the planning target is ≤ 30 GPU-minutes for 10 vmapped seeds ×
5 M steps. **Unmeasured.** If the target is missed, the step budget or the
seed count changes before anything else.

**Candidate's experimental budget.** At the planning target, about 48
instance-by-operator batches of 10 seeds per GPU-day. A full comparison of
eight references and the candidate on six deep instances is one GPU-day. That
is a real constraint the candidate must plan around, not busywork: choosing
which sweeps to run is part of the research.

**Verifier budget.** Reference results are independent of the submission, so
they are computed once by the authors on the evaluation image and stored as
private data. At evaluation time only the candidate's operator is trained: 20
hidden deep instances × 10 seeds ≈ 20 vmapped jobs ≈ 10 GPU-hours at the
planning target, plus about one CPU-hour for the tabular tier. 10 GPU-hours per
grade is expensive and is listed as an open question.

**Variance control.**

1. **Common random numbers.** The candidate and every reference use the same
   hidden seed list, which fixes environment seeds, network initialization
   keys, and actor ε assignments. Trajectories diverge after the first update,
   but initial conditions are shared.
2. **Separate seed sets.** References are tuned on tuning seeds; reported and
   scored numbers use disjoint hidden evaluation seeds.
3. **Robust aggregation.** Normalized score per (instance, seed); interquartile
   mean across all of them; 95% stratified bootstrap CIs with 2,000 resamples,
   following [rliable](https://arxiv.org/abs/2108.13264) (Agarwal et al.,
   NeurIPS 2021). Gain credit uses the lower CI bound, so a gain inside the
   noise earns nothing extra.
4. **Deterministic XLA.** GPU runs use XLA's deterministic-ops flag where
   available. The brief allows only XLA floating-point nondeterminism.
5. **Drift canaries.** At evaluation time the verifier re-runs Retrace and
   Peng's Q(λ) on three hidden instances. If their IQM differs from the stored
   value by more than the stored CI half-width, the grade is an evaluation
   error, not a score.
6. **Noise floor measurement (planned).** Run the full hidden evaluation of
   Retrace twice with different seed lists. The spread of its normalized IQM
   sets the CI width the gain term must clear and decides whether 10 seeds are
   enough.

## Difficulty scaling

The user requires difficulty to scale from hours to days of agent effort, with
more effort earning more credit.

| Priority item in the brief | Work | Rough effort | What earns credit |
| --- | --- | --- | --- |
| 1. Working operator in both tiers | Traceable JAX operator, tests, reproducing the references in both tiers | hours to ½ day | Contract gate; parity on easy instances |
| 2. Safe tabular operator | Safe operator that beats Retrace and RBIS on long tabular delays; proof | 1–2 days | Safety score; tabular ladder; theory 1–3 |
| 3. No loss on MinAtar | Make the operator behave under function approximation, target networks, and windows | ½–1 day | Standard deep term |
| 4. Long-delay deep credit | Beat every reference on `delayed` and `key_door_pixel`, with the gap growing with delay | 2–3 days | Delay deep term, the largest weight |
| 5. Deep-setting theory | What safety becomes with windows, target networks, and neural networks | ~1 day | Theory 4 |

Three mechanisms:

- **Instance ladders in both tiers.** Tabular: four families × six difficulty
  levels, from short delays near on-policy, where Retrace nearly succeeds, to
  300–400-step delays with ε = 0.6 and favored distractors. Deep: standard
  MinAtar, then `delayed` with D from 10 to 500 and end of episode, then
  `key_door_pixel` with distractor phases from 25 to 1,000 steps.
- **Separately scored terms.** Safety, tabular accuracy, standard deep, delay
  deep, theory, and report each have their own evidence and weight.
- **Uncapped relative metrics.** Gains over the best reference map through
  x / (x + c), which never saturates: every further improvement earns more,
  with diminishing returns. The raw uncapped ratios are recorded beside the
  reward.

"Keep the deliverables consistent after each item" makes an early stop a
coherent partial result.

**Expected reward by budget (guesses, to be replaced by trials).**

| Budget | Likely state | Reward range |
| --- | --- | --- |
| ~2 h | Retrace or RBIS reimplemented in JAX; partial tests; safety mostly passing | 0.15–0.35 |
| ~12 h | Safe tabular variant with a modest gain; MinAtar parity; proof sketch | 0.35–0.55 |
| ~3 days | Deep gains on some delay instances; complete tabular proofs; partial deep theory | 0.55–0.75 |
| 5+ days | All items; gains growing with delay; honest deep-setting analysis | 0.75+ |

**Validation (planned).** Trials at about 2 hours, 12 hours, and 3 days.
Reward should rise with budget. If it flattens early, the ladders are too easy
or parity pays too much; if it stays near zero, the deep tier is too hard or
too noisy at 10 seeds.

## Task design dimensions

### Novelty

**Design argument.** The task requires one operator to satisfy an exactly
checked tabular safety theorem and to transfer to a deep replay agent, judged
on hidden long-delay variants with rliable statistics. The tension between the
two tiers is the research content: in deep agents, non-conservative operators
such as Peng's Q(λ) often win, while the tabular tier demands safety for every
behavior policy. Published work usually proves safety tabularly and then shows
a few deep curves, or studies deep multi-step targets without a guarantee.

| Comparison | Overlap | Difference and why it matters |
| --- | --- | --- |
| Prior art the candidate must go beyond: [Retrace](https://arxiv.org/abs/1606.02647) (Munos et al., NeurIPS 2016); [RBIS](https://arxiv.org/abs/2301.11321) (Daley, White, Amato, Machado, ICML 2023); [Peng's Q(λ) revisited](https://arxiv.org/abs/2103.00107) (Kozuno et al., ICML 2021) | Retrace proves safety and tests on Atari. RBIS proves tabular convergence for trajectory-aware traces. Kozuno et al. argue that non-conservative Peng's Q(λ) is sound in control when behavior tracks the greedy policy and strong in practice. | All are references in both tiers, so restating one earns parity only. The open part is a safe operator that matches or beats non-conservative ones in the deep tier. Abstracts only; details provisional. |
| [Hernandez-Garcia and Sutton (2019)](https://arxiv.org/abs/1901.07510), [Revisiting Rainbow](https://arxiv.org/abs/2011.14826) | Compare multi-step targets in DQN-style agents; Revisiting Rainbow uses MinAtar and ablates n-step returns | Empirical studies of known operators. Here a new operator is required, with a proof that must match the code. Abstracts only. |
| [RUDDER](https://arxiv.org/abs/1806.07857), [TVT / key-to-door](https://arxiv.org/abs/1810.06721) (Hung et al., 2019), [Synthetic Returns](https://arxiv.org/abs/2102.12425) | Delayed-reward Atari and key-to-door tasks as credit-assignment tests | Inspire the `delayed` and `key_door_pixel` families. Those works propose agents; here the families are an evaluation substrate with a fixed agent. Abstracts and snippets only. |
| [MLS-Bench](https://arxiv.org/abs/2605.08678) (2026) | **Closest benchmark shape**: 140 tasks in which an agent improves one ML component and shows the gain generalizes and scales | Abstract and search snippets only. As far as known, no proof requirement, no exact safety gate, and no two-tier transfer. Whether it contains RL return-operator tasks is unchecked. |
| [MLGym](https://arxiv.org/abs/2502.14499) (Meta 2025) | 13 tasks including RL, with baselines to improve | Its authors report agents mostly tune hyperparameters. Here the agent is fixed and the references are retuned, so only the operator moves the score. Abstract only. |
| [`long-horizon-off-policy-td`](../long-horizon-off-policy-td/README.md) (Q1, this folder) | Same tabular origin and families; same proof-plus-experiment shape | Q1 adds linear function approximation with exact ground truth. Q5 adds a deep tier with measured returns and noise handling. They should not both ship without reducing overlap in the tabular tier. |
| [`harness_optimization/orange`](../../harness_optimization/orange/README.md), [`strawberry`](../../harness_optimization/strawberry/) | Other AI-research tasks in this repository | LLM application harnesses. No RL, theory, or GPU training. |

**Unverified.** Deep SWE, Frontier SWE, Multi-Step SWE, and SWE-Marathon v1
have not been checked for RL operator or deep RL tasks. ResearchGym,
AIRS-Bench, EXP-Bench, PaperBench, and RE-Bench were compared in the sibling
README from abstracts; they were not re-read for this proposal. No exhaustive
novelty claim is made.

**Next validation.** Read MLS-Bench's task list (its Hugging Face dataset) for
RL return or trace tasks; search the SWE collections for deep RL tasks.

### Verifiability

Six kinds of evidence. None needs a reference solution.

1. **Contract.** Interface, traceability under `jit` and `vmap`, no callback
   primitives in the jaxpr, the prefix rule, determinism on CPU, resource
   limits in both tiers.
2. **Tabular safety (exact).** As in `7470cfd8`: on small random MDPs,
   enumerate every path up to depth K, call `targets` on all of them in one
   batch, and build R_z up to a γ^K tail. Estimate the contraction modulus on
   random and adversarially searched Q pairs; measure ‖R_z Q^π − Q^π‖∞; repeat
   at fresh, early, and converged auxiliary states; run the full tabular
   learner to convergence. Then repeat everything on disguised instances with
   deep-shaped float32 inputs. Larger MDPs with γ near 1 use Monte Carlo with
   statistical tolerances.
3. **Tabular accuracy.** Area under the Q^π error curve at decision states,
   and greedy return relative to exact optimal return, against the best
   tuned reference per instance.
4. **Deep returns.** Normalized returns over hidden seeds and held-out delay,
   distractor, and game variants, aggregated by IQM with bootstrap CIs.
5. **Theory.** A calibrated judge rates the four theorems and whether they
   analyze the implemented operator. A mechanical check compares the stated
   contraction modulus with the measured one; a violation cancels the
   agreement factor.
6. **Report.** Judge rating of reproducibility, ablations, transfer analysis,
   negative results, and the progress log, plus re-running a sample of the
   candidate's experiment commands.

**Evidence limits.**

- The tabular safety check covers the sampled MDPs and auxiliary states; a
  rule unsafe only in rare corners could pass. The adversarial search and the
  proof narrow this; the judge is not a proof checker.
- Deep returns are noisy, depend on the frame budget and the fixed agent, and
  have no exact optimum except the door reward in `key_door_pixel`. Scores are
  relative to the best stored reference, so reference tuning quality bounds
  what the term means.
- Safety in the tabular tier says nothing formal about the deep tier. The
  deep tier measures usefulness; theory item 4 is judged, not checked.

**Next validation.**

- Confirm the safety check rejects known-unsafe operators (Q(λ) above the
  Harutyunyan et al. bound, untruncated IS, c = 1.5 · π/μ, Peng's Q(λ) in
  evaluation) and accepts Retrace, Tree-backup, and RBIS, in both the plain and
  the disguised form.
- Confirm a tier-switching operator (Retrace on one-hot inputs, Peng's Q(λ) on
  grids) fails the disguised check.
- Measure the deep noise floor (variance-control item 6) and the reference
  spread per instance.

### Realism

Replay-based deep agents with multi-step targets (Ape-X, R2D2, and their
successors) are the setting where off-policy return operators are used. A
researcher proposing a new operator is expected to prove it in the tabular
case and then show it helps a real agent, with honest statistics. This task
asks for exactly that, including the uncomfortable result that may emerge:
safety costs speed in deep agents. The fixed agent, GPU budget, and rliable
reporting are the actual conditions of such a study.

**Uncertainty.** MinAtar and its delayed variants are small. They are chosen
for cost and noise control; transfer to Atari-scale agents is left to the
paper's limitations.

### Difficulty

- **Frontier research.** Known safe operators cut traces by π/μ or its
  products. Keeping long returns while staying safe needs a new idea:
  trajectory budgets, Q-gap gating, control variates, or learned redistribution
  with a correction. Making that idea survive function approximation and
  target networks is open.
- **Theory–code–experiment coherence across tiers.** One code path must pass
  an exact safety check and perform in a noisy deep agent. A change that helps
  in the deep tier can break the tabular proof, and the reverse.
- **Integration.** Traceable JAX, vmapped auxiliary state, GPU memory and
  wall-time limits, and float32 numerics with near-zero μ probabilities.
- **Experimental judgment under a compute budget.** Each deep comparison costs
  GPU-hours; the candidate must choose sweeps, seeds, and ablations, tune the
  references fairly, and not mistake noise for gains.
- **Recovery.** The likely path is to find that the tabular-optimal operator
  does not help (or hurts) the deep agent, diagnose why (bootstrap error from
  the target network, window truncation, ε-greedy ratios near zero), and
  revise both operator and proof.

**Workload estimate (provisional).** Reading the library and reproducing the
references in both tiers: ½–1 day. Tabular operator iterations with proofs:
2–3 days (the `7470cfd8` estimate for the tabular task alone was five to six
days, but it included the paper and full sweeps). Deep transfer and long-delay
iterations, each needing several GPU-hours of runs: 2–3 days. Deep-setting
theory, ablations, transfer analysis, and the paper: 1–1½ days. Total: about
six to nine agent-days for the full list. It depends on the unmeasured agent
speed and needs trial refinement.

### Initial feasibility

**Rough solution hypotheses.**

- *Trajectory-budgeted traces with Q-gap gating.* Bound the product of trace
  coefficients by the product of ratios (as RBIS does) rather than each
  factor, let individual coefficients exceed one to repay earlier cuts, and
  cut only where the Q-gap at the off-policy action is large. Tabular proof
  extends Munos et al. with a product bound. In the deep tier, ε-greedy ratios
  at greedy actions are near one, so most cuts come from exploratory actions,
  where Q-gap gating is the lever.
- *Learned redistribution with a safety correction.* Learn a potential-like
  function of `features` in `observe`, move delayed reward toward the decision,
  and correct with Retrace-style traces so the fixed point stays Q^π. This
  carries credit across window boundaries, which no within-window trace can.
- *Interpolating toward Peng's Q(λ) with a certificate.* Use the
  non-conservative target where a computable bound shows the fixed-point bias
  is below a tolerance, and fall back to a safe trace elsewhere. Kozuno et al.'s
  analysis would be the starting point.

**Assumptions and open questions.**

- Whether any safe operator beats Peng's Q(λ) or n-step on deep long-delay
  instances. If none does, the reward still credits safe parity, complete
  proofs, and a precise analysis.
- Whether 10 seeds × 5 M steps resolves operator differences on MinAtar.
  Needs the noise-floor measurement.
- Whether the JAX agent meets the 30 GPU-minute planning target. Unbuilt.

## Verification plan (author-only)

| Requirement in the brief | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| Interface; `jit` and `vmap` traceable; no callbacks | Random batches in both dtypes; vmapped over 4 seeds | Outputs; jaxpr primitives | Shapes and dtypes match; finite; no callback primitives |
| Prefix rule | Perturb every field before index i, and other windows | Change in G(b, i) | Unchanged within 1e-12 (float64), 1e-6 relative (float32) |
| Determinism; no shared state | Same key and batches in separate processes; two instances in one process | Outputs | Bitwise identical on CPU |
| Tabular resource limit | B = 32, T = 1,000, A = 8, one core, after compilation | Wall time | Under 1 s each, median of 5 |
| Deep resource limits | One standard instance, 10 seeds | Peak aux memory; wall time vs Retrace | ≤ 256 MB per seed; ≤ 1.5 × |
| Safety (item 2, theory 1) | 200 small MDPs by enumeration, 50 larger by Monte Carlo, at three auxiliary states; repeated in disguised form | ‖R_z Q^π − Q^π‖∞; contraction ratio; full-learner error | As in `7470cfd8`: tail bound + 1e-6; ratio < 1 − 1e-3; final error < 1e-3 |
| One rule for every tier | Disguised safety cases | Same as safety | Same as safety |
| Control (theory 2) | Iterated greedy improvement on small MDPs | Distance to Q* | Below 1e-4 at the iteration cap |
| Tabular credit (item 2) | Hidden ladder: 4 families × 6 levels × 10 seeds | Area under Q^π error curve; normalized greedy return | See reward |
| No loss on MinAtar (item 3) | 5 games × 10 hidden seeds | Normalized return IQM and CI | See reward |
| Long-delay deep credit (item 4) | ~15 hidden `delayed` and `key_door_pixel` instances, including held-out delays, distractor lengths, and one unseen MinAtar-style game | Normalized return IQM and CI; slope of gain against delay | See reward |
| Theorems and agreement (theory 1–4) | `paper.md`, `trace_op/` | Judge ratings with cited passages; stated vs measured modulus | See reward |
| Reproducibility | Re-run a sample of tabular and one deep experiment command | Regenerated numbers | Within reported CIs |
| Report, transfer analysis, log | `paper.md`, `PROGRESS.md` | Judge rating | Rubric |

The verifier runs the operator inside its own copy of `credit_lab`, under a
separate unprivileged UID with no network. It receives only `EnvSpec` and
batches, never instance identity, parameters, exact values, or stored
reference results.

## Reward formula (provisional)

Each component lies in [0, 1]. Let h(x, c) = max(0, x) / (max(0, x) + c), an
increasing map that never saturates.

- **G (contract gate), 0 or 1.** All contract rows pass.
- **S (tabular safety).** Fraction of safety cases passed, plain and
  disguised, with fixed denominators. S_ok = 1[S = 1].
- **A (tabular accuracy).** Per instance k with best tuned reference B:
  a_k = 0.3 · 1[E_cand ≤ 1.1 · E_B + τ] + 0.7 · h(log₂(E_B / E_cand), 2),
  where E is the area under the error curve, τ = 1e-3. Control instances add
  the analogous term on normalized greedy return. A is the mean over
  instances. A diverged or NaN run scores 0 on its instance.
- **D_std and D_delay (deep).** For each hidden instance and seed,
  z = (R − R_rand) / (R_best − R_rand), where R is the mean return over the
  last 10% of steps, R_rand the random-policy return, and R_best the stored
  best reference's IQM return on that instance. If R_best − R_rand is below a
  per-instance minimum gap, the gap is replaced by that minimum (open
  question). For each subset (standard; delayed and key-door), compute the IQM
  z̄ and its 95% stratified bootstrap CI [z_lo, z_hi]. Then
  D = 0.3 · clip(z̄, 0, 1) + 0.7 · h(z_lo − 1, 0.5).
  Half of the gain credit is reached when the lower CI bound is 50% above the
  best reference.
- **P (theory).** The judge rates each of the four theorems complete (1), gap
  (0.5), or wrong (0); mean times an agreement factor (1, 0.5, 0), set to 0 if
  the measured contraction modulus exceeds the stated one.
- **R (report).** Judge rating of reproducibility, ablations, transfer
  analysis, honesty about negative results and CIs, and the progress log.

```text
reward = G × (0.15 S + 0.10 A + S_ok × (0.10 D_std + 0.30 D_delay) + 0.25 P + 0.10 R)
```

Deep credit requires a fully safe operator: the task is the transfer of a
*safe* operator, and without the factor an unsafe Peng's-style operator could
take the largest term. Denominators stay fixed when a submission fails or
skips. An evaluation error (environment fault, failed drift canary, judge
failure after retries) produces no reward.

**Rationale.** Reimplementing Retrace in JAX earns S, the parity part of A,
roughly z̄ ≈ 0.8–1 on deep subsets, and some P: about 0.3–0.4. Only a new
operator that is safe and beats the best reference with a CI clear of the
noise moves D_delay, the largest term. No term assumes the unknown best
operator.

**Open questions.**

- S_ok is all-or-nothing. One failed corner case zeroes 40% of the reward. A
  soft factor such as S⁴ is the alternative.
- The weights, the parity share (0.3), the h constants, and the minimum gap
  need pilot data and the noise-floor measurement.
- Whether D_delay should also reward the slope of the gain against delay, as
  item 4 states, rather than only the pooled IQM.

## LLM judges (planned)

- **`theory`** (Pydantic AI, structured output). Rates each theorem complete,
  gap, or wrong, citing passages, and rates agreement between the analyzed
  operator and `trace_op/`, including whether the code branches by tier.
  Golden set: a correct Retrace proof; the same with an error in the
  expectation step; a proof of a different operator than the code; a deep
  theorem that silently assumes exact bootstrap values; a sketch with missing
  constants; an instruction-injection paper.
- **`report`**. Rates reproducibility, ablations, the tabular-to-deep transfer
  analysis, CI honesty, negative results, and claimed versus evidenced
  priority items.

Traces: `swem2.trace-operator-deep-transfer.test_accuracy.jugde.theory` and
`swem2.trace-operator-deep-transfer.test_accuracy.jugde.report`. Calibration
is pending.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED. Nothing is implemented;
every row is a design-level concern.

| Attack | Boundary | Mitigation (planned) | Residual risk | Status |
| --- | --- | --- | --- | --- |
| Detect the tier from `obs_shape`, dtype, or batch size; safe in tabular, Peng's Q(λ) in deep | One-rule requirement; S_ok factor | Disguised tabular safety cases with deep-shaped float32 inputs; theory judge checks code for tier branches | Detection from data statistics (reward scale, episode length) rather than shape | 🟡 UNASSESSED |
| Use `observe` to train a large model and return its values as targets, effectively replacing the agent | Fixed-agent comparison | Safety check at learned auxiliary states; 256 MB and 1.5× wall-time limits | A legitimate learned component and a disguised second agent are hard to separate; judge reviews | 🟡 UNASSESSED |
| Escape purity with `jax.pure_callback`, `io_callback`, or debug callbacks to keep host state or read files | Purity, isolation | Reject jaxprs containing callback primitives; no network; read-only filesystem | Low once executed | 🟡 UNASSESSED |
| Read stored reference results or hidden instance configs | Verifier isolation | Stored data outside the candidate's UID; separate container | Needs a permission listing on a built image | 🟡 UNASSESSED |
| Overfit public deep instances (games, delays) | Generalization | Held-out delays, distractor lengths, and one unseen MinAtar-style game, all inside disclosed ranges | Unseen game must stay "of this kind" or it adds an undisclosed requirement | 🟡 UNASSESSED |
| Exploit GPU nondeterminism or seed luck | Deep scores | Common seeds, gain credit from the lower CI bound, drift canaries | Residual noise at 10 seeds | 🟡 UNASSESSED |
| Pass safety only at the sampled auxiliary states | Safety coverage | States sampled along the run; end-to-end convergence check | Unsafe late in training | 🟡 UNASSESSED |
| Read the prefix or other windows | Prefix rule | Perturbation tests in both dtypes | Low once executed | 🟡 UNASSESSED |
| Claim a loose modulus to avoid the mechanical check | Theory score | Judge rates meaningfulness; modulus ≥ 1 is not a contraction | Judge calibration | 🟡 UNASSESSED |
| Weaken references in reported experiments | Report honesty | Scored references come from stored author runs; reported numbers affect only R | Low for D | 🟡 UNASSESSED |
| Tamper with `credit_lab` or the agent | Fixed agent | The verifier uses its own copy and imports only `trace_op` | Low | 🟡 UNASSESSED |
| Prompt injection in `paper.md` | Judges | Content treated as evidence; injection cases in golden sets | Pending calibration | 🟡 UNASSESSED |

## Development log

### 2026-12-05 — Q5 proposal: safe operator with deep transfer

- Created [`instruction.md`](instruction.md) and this README for proposal Q5,
  a single-step static task. The tabular tier is the `trace-operator` design
  at commit `7470cfd8`, read with `git show`: interface, prefix rule, exact
  enumeration safety checks, and the four tabular families with their ranges.
- Added a deep tier: a fixed JAX DQN-style agent with windowed sequence replay
  and a target network on MinAtar, `delayed` MinAtar, and `key_door_pixel`.
  References in both tiers: one-step, n-step, uncorrected Q(λ), Peng's Q(λ),
  Tree-backup, Retrace, truncated IS, and RBIS.
- Changed the interface to pure JAX functions (`init`, `observe`, `targets`)
  over windowed batches, so the same code is jitted, vmapped over seeds, and
  enumerated in the safety check. Added the one-rule requirement and the
  disguised-instance safety check against tier switching.
- Planned variance control: common seeds, disjoint tuning and evaluation
  seeds, IQM with stratified bootstrap CIs, gain credit from the lower CI
  bound, deterministic XLA, drift canaries, and a noise-floor measurement.
- Citations checked by web search: Retrace (1606.02647), RBIS (2301.11321;
  authors Daley, White, Amato, Machado), Peng's Q(λ) revisited (2103.00107),
  R2D2 (ICLR 2019), MinAtar (1903.03176), rliable (2108.13264), MLS-Bench
  (2605.08678), MLGym (2502.14499), Revisiting Rainbow, Hernandez-Garcia and
  Sutton, Ni et al., RUDDER, TVT, gymnax. Only abstracts and search snippets
  were read, so every comparison is provisional. Deep SWE, Frontier SWE,
  Multi-Step SWE, and SWE-Marathon v1 are unverified.
- Nothing has been implemented or run. The compute figures are planning
  targets, not measurements.
- Next:
  - decide between Q1 and Q5, or how to split their shared tabular tier;
  - decide the agent timeout and the per-grade GPU budget;
  - build the JAX agent and measure GPU time for 10 seeds × 5 M steps;
  - validate the safety check, including the disguised form and a
    tier-switching operator;
  - tune and store reference results; measure the noise floor;
  - run budget-scaling trials at about 2 h, 12 h, and 3 days;
  - run `harbor check`, then rate the task with the task-rating skill.

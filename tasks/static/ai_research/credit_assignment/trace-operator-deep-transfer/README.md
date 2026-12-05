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

Status: **proposal** (proposal Q5), rescoped on 2026-12-05 to one NVIDIA
A100 (80 GB) plus its host CPU cores for both the candidate's session and each
grade. Only [`instruction.md`](instruction.md) and this README exist. There is
no `credit_lab` library, deep agent, verifier, `task.toml`, or oracle. Every
verification, compute, and reward detail below is a plan, and every compute
figure is a back-of-envelope estimate; none has been run or measured.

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
- **JAX, not PyTorch.** Fully on-device MinAtar environments in the style of
  [gymnax](https://github.com/RobertTLange/gymnax), with the agent `vmap`ped
  over seeds, keep environments, replay, and learner on the one A100 with no
  host round trips. That is what makes 16 seeds per instance affordable on a
  single GPU. The speed claims behind this choice come from search snippets
  and are unmeasured for this agent; the cost model below is derived from
  FLOP counts instead.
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
  is the scaling knob. The verifier timeout is 6 hours (21,600 s), derived in
  the next section.
- **Hardware is stated in the brief.** "One NVIDIA A100 GPU with 80 GB of
  memory, plus the CPU cores of its host", and a 2-million-step run. Both are
  real constraints the candidate plans around. How grading spends that GPU
  stays private.

## Compute budget and run-to-run variance

Every number in this section is an estimate from the calculations shown. None
has been measured. The first build of the agent must measure the planning rate
r defined below, and the budgets must be redone from the measured value.

### Hardware

Exactly one NVIDIA A100 with 80 GB of memory, plus the CPU cores of its host.
The candidate's working session gets one such machine, and each grade runs on
another, in a fresh container. The brief states this. The estimates assume at
least 8 host cores; the core count is unconfirmed. The deep tier runs on the
GPU and the tabular tier on the CPU, so the two overlap in wall-clock time.

### Cost model for one deep run

Planning configuration of the fixed agent (author-side, to be confirmed by
pilot learning curves): the MinAtar DQN network, one 3 × 3 convolution with 16
channels and a 128-unit hidden layer
([Young and Tian, 2019](https://arxiv.org/abs/1903.03176)); C ≤ 12 channels
including the extra `delayed` and key channels; a 100,000-transition replay per
seed; windows of T = 100; one update on 4 windows every 50 environment steps,
so 8 trained transitions per environment step.

| Quantity | Calculation | Estimate |
| --- | --- | --- |
| Forward pass, one observation | conv 10·10·16·(9·12)·2 ≈ 0.35 MFLOP; hidden 1,600·128·2 ≈ 0.41 MFLOP | ≈ 0.75 MFLOP |
| One trained transition | online forward + backward (3 × 0.75) + target forward (0.75) + online forward for the greedy π (0.75) | ≈ 3.75 MFLOP |
| One environment step | 8 × 3.75 + 0.75 for acting | ≈ 31 MFLOP |
| One seed, 1 M steps | 3.1e7 × 1e6 | ≈ 3.1e13 FLOP |
| Effective A100 throughput | FP32 peak 19.5 TFLOPS; tiny kernels and the 100-step target scan keep utilization low; assume ≈ 5% with ≥ 8 seeds vmapped | ≈ 1 TFLOPS |
| **Planning rate r** | 3.1e13 / 1e12 ≈ 31 s | **r ≈ 0.5 GPU-min per seed per million steps**, at Retrace's speed |
| Latency cross-check | 20,000 updates per million steps; at ≈ 1.5 ms per vmapped update, ≈ 0.5 min for the whole batch, against 8 min of compute for 16 seeds | Compute-bound at 16 seeds; fewer than 8 seeds use the GPU less efficiently |

r = 0.5 is close to the earlier target (30 min for 10 seeds × 5 M steps, or
0.6). The budgets below state how far r may overrun before something must be
cut.

**Memory.** Per seed: replay 1e5 × 10 · 10 · 12 bytes ≈ 120 MB plus a few MB
of actions, rewards, and μ; operator auxiliary state ≤ 256 MB (the brief's
limit); parameters, target copy, and Adam state for ≈ 0.2 M parameters ≈ 3 MB.
That is ≤ 0.4 GB per seed and ≤ 7 GB for 16 seeds. 80 GB is not binding, so
the 256 MB limit stays. GPU time is the binding resource.

**Frame budget: 5 M → 2 M steps.** At 5 M steps, the grade below would need
136 seed-runs × 5 M × 0.75 min (worst-case candidate) ≈ 510 GPU-min, over the
6-hour target before any overhead. At 2 M steps it needs 204 GPU-min. The brief
now states 2 M. MinAtar results are usually reported at 5 M or 10 M frames, so
whether the `delayed` and long `key_door_pixel` instances still separate the
operators at 2 M is the largest open risk of this rescope.

### Grading budget: about 4.3 hours worst case, 6-hour verifier timeout

Grading trains only the candidate. Reference results, random-policy returns,
and the reference wall times are computed once by the authors on the same
hardware class and stored as private data (next subsection).

Hidden deep set: 10 instances, down from 20.

- Standard: 3 of the 5 MinAtar games × 8 seeds.
- `delayed`: 4 instances × 16 seeds, with D at about 30, 150, and 400 and at
  end of episode, on different games; one of them uses an unseen MinAtar-style
  game.
- `key_door_pixel`: 3 instances × 16 seeds, with distractor lengths near 50,
  250, and 800 and different door-reward ratios.

| Step | Calculation (r = 0.5) | GPU wall time |
| --- | --- | --- |
| Candidate runs | (3 × 8 + 7 × 16) = 136 seed-runs × 2 M = 272 seed-M-steps; × r = 136 min at Retrace's speed; × 1.5 for the brief's wall-time limit | 136–204 min |
| Fingerprint run | Retrace, 4 seeds × 100,000 steps on one hidden instance, compared with a stored curve and timing (replaces the drift canaries) | ≈ 1 min |
| Compilation | 11 jitted programs × ≈ 1.5 min (guess) | ≈ 20 min |
| Reproduction | One of the candidate's deep commands whose reported GPU time is ≤ 20 min, killed at 20 min | ≤ 20 min |
| Setup, judges, I/O | Container start, two judge calls with retries, result writing | ≈ 15 min |
| Tabular tier | ≈ 1 CPU-hour (safety enumeration, disguised cases, 240 ladder runs) on ≥ 8 host cores, run during the GPU jobs | off the critical path (≈ 10–15 min wall) |
| **Total** | | **≈ 3.2 h typical, ≈ 4.3 h worst case** |

The verifier timeout is 6 hours (21,600 s). With the candidate at the 1.5×
limit, the grade fits while 272 × 1.5 · r + 56 ≤ 360 min, that is r ≤ 0.75 GPU-min
per seed-M-step, a 1.5× overrun of the planning rate. If the measured r is
higher, cut in this order: delay seeds 16 → 12, then one standard game, and
only then the frame budget, which changes the brief and forces recalibration.

The wall-time limit is checked against the stored Retrace timing for the same
instances and seeds, scaled by the fingerprint run's timing ratio. Memory is
read from the candidate's own runs.

### One-time author calibration: about 1.8 days, 2.6 days at a 1.5× overrun

All on one A100, with the tabular calibration on the host cores in parallel.

| Step | Calculation (r = 0.5) | GPU time |
| --- | --- | --- |
| Reference tuning | 22 configurations (λ ∈ {0.5, 0.8, 0.95} for uncorrected Q(λ), Peng's Q(λ), Tree-backup, Retrace, truncated IS, and RBIS; n ∈ {3, 10, 30}; one-step) × 6 tuning instances (2 per deep family, none hidden) × 8 tuning seeds × 2 M = 2,112 seed-M-steps | ≈ 17.6 h |
| Screening on the hidden set | 8 tuned references × 10 instances × the first 8 evaluation seeds × 2 M = 1,280 seed-M-steps | ≈ 10.7 h |
| Extension | The 3 best references per instance, plus Retrace on the fingerprint instance, extended to 24 evaluation seeds: 3 × 10 × 16 × 2 M = 960 seed-M-steps | ≈ 8 h |
| Noise floor | Retrace on all 10 hidden instances with a disjoint seed list of the grading size: 272 seed-M-steps | ≈ 2.3 h |
| Random-policy returns, fingerprint curve, Retrace timings | No training, or a few minutes each | ≈ 0.3 h |
| End-to-end smoke grade | The full grade with Retrace as the candidate; also measures r and the grading wall time | ≈ 3.2 h |
| **Total** | | **≈ 42 h ≈ 1.8 days; ≈ 63 h ≈ 2.6 days if r = 0.75** |
| Tabular references, on CPU | 22 configurations × 240 hidden ladder runs at ≈ 1 CPU-min each (guess) ≈ 88 CPU-h, on ≥ 8 cores | ≈ 11 h wall, in parallel with the GPU |

Screening the 8 references at 8 seeds and extending only the best 3 saves
about 13 hours: all 8 at 24 seeds would cost 3,840 seed-M-steps (≈ 32 h)
instead of 2,240 (≈ 18.7 h), and the total would reach ≈ 83 h, about 3.5 days,
at a 1.5× overrun.
The risk is that a fourth reference is truly best on an instance but loses the
screen by noise. The extension data shows how close the ranking was, and the
README must record it when calibration runs.

### Candidate's budget on one A100

At r = 0.5, one instance-by-operator batch of 16 seeds costs 16 GPU-min, so
the GPU gives about 90 such batches per day. A plan for the full priority list:

| Work | Calculation | GPU time |
| --- | --- | --- |
| Reproduce the references (item 1) | 8 references × 5 games × 8 seeds × 2 M = 640 seed-M-steps | ≈ 5.3 h |
| Tune the references on public deep instances | 22 configurations × 3 instances × 4 seeds × 2 M = 528 seed-M-steps | ≈ 4.4 h |
| Operator iterations (items 3–4) | ≈ 25 variants × 3 instances × 8 seeds × 2 M = 1,200 seed-M-steps, up to 1.5× slower than Retrace | ≈ 10–15 h |
| Final comparison | 9 operators × 8 public instances × 16 seeds × 2 M = 2,304 seed-M-steps | ≈ 19 h |
| Ablations and degradation sweeps | (4 ablations × 4 instances + 3 operators × 5 delays) × 8 seeds × 2 M = 496 seed-M-steps | ≈ 4 h |
| **Total** | | **≈ 43–48 GPU-h ≈ 2 GPU-days** |

Over a session of five or more agent-days, that keeps the GPU busy about a
third of the time, mostly while the candidate works on tabular operators and
proofs. A candidate can halve it with 8 seeds in the final comparison. A quick
check of one variant on 3 instances × 8 seeds takes about 25 minutes, so a deep
idea can be tested several times a day. The days come from the research, not
from waiting for the GPU.

Per-run limits for the candidate, all public: 2 M environment steps per run;
auxiliary state ≤ 256 MB per seed; wall time ≤ 1.5 × Retrace with the same
seeds; one A100 with 80 GB for everything.

### Statistical power lost

Assume a between-seed standard deviation of the normalized score σ_z ≈ 0.3
(a guess, to be replaced by the noise-floor run) and an IQM efficiency of about
0.84 relative to the mean. The standard error of the IQM is then about
σ_z / √(0.84 N) for N runs, the 95% CI half-width about 1.96 times that, and
the smallest gain over the best reference that the lower CI bound clears with
80% power about 2.8 times that.

| Subset | Before: runs N | After: runs N | CI half-width before → after | Detectable gain before → after |
| --- | --- | --- | --- | --- |
| Standard MinAtar | 5 games × 10 = 50 | 3 games × 8 = 24 | ≈ 0.09 → 0.13 | ≈ 0.13 → 0.19 |
| Delayed and key-door | ≈ 15 instances × 10 = 150 | 7 instances × 16 = 112 | ≈ 0.05 → 0.06 | ≈ 0.075 → 0.087 |
| One delay instance | 10 seeds | 16 seeds | ≈ 0.20 → 0.16 | ≈ 0.29 → 0.23 |

What is lost: the standard subset is about 1.4× noisier and covers only 3 of
the 5 games, so D_std detects only large losses or gains. The delay subset is
about 1.2× noisier. Its gain-against-delay trend now rests on 4 `delayed` and 3
`key_door_pixel` points rather than about 15, so it shows direction, not a
reliable slope. Held-out coverage is thinner: one unseen game instead of
several held-out variants per family. Drift detection drops from two
references re-run on three instances to a 100,000-step fingerprint, which
catches a changed software or hardware stack but not drift that appears only
late in training. Partly offsetting this, each per-instance result now has 16
seeds instead of 10, and the stored best reference is estimated from 24 seeds,
so the denominator of the normalized score is less noisy than the candidate's
numerator.

### Variance control

1. **Common random numbers.** The candidate's evaluation seeds are the first 8
   or 16 of the 24 seeds the references were run with. They fix environment
   seeds, network initialization keys, and actor ε assignments. Trajectories
   diverge after the first update, but initial conditions are shared.
2. **Separate seed sets.** References are tuned on tuning seeds and tuning
   instances; scored numbers use disjoint hidden evaluation seeds; the noise
   floor uses a third seed list.
3. **Robust aggregation.** Normalized score per (instance, seed); interquartile
   mean; 95% stratified bootstrap CIs with 2,000 resamples, stratified by
   instance, following [rliable](https://arxiv.org/abs/2108.13264) (Agarwal et
   al., NeurIPS 2021). Gain credit uses the lower CI bound, so a gain inside
   the noise earns nothing extra.
4. **Deterministic XLA.** GPU runs use XLA's deterministic-ops flag where
   available. The brief allows only XLA floating-point nondeterminism.
5. **Fingerprint instead of drift canaries.** The grade records the JAX, XLA,
   CUDA, and driver versions and the GPU model, then runs the 100,000-step
   Retrace fingerprint. A version mismatch with calibration, or a fingerprint
   curve outside its stored band, makes the grade an evaluation error, not a
   score.
6. **Noise floor (planned, in calibration).** Retrace graded as if it were the
   candidate, with a disjoint seed list. The spread of its normalized IQM sets
   the CI width the gain term must clear, checks the σ_z guess above, and
   decides whether 16 delay seeds are enough.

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
  `key_door_pixel` with distractor phases from 25 to 1,000 steps. The public
  ranges are unchanged by the single-A100 rescope; the hidden deep set samples
  them more sparsely (4 delays and 3 distractor lengths).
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
or parity pays too much; if it stays near zero, the deep tier is too hard at
2 M steps or too noisy at 8 standard and 16 delay seeds. Each trial needs its
own A100 for the whole agent timeout, plus a 6-hour grade.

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
   distractor, and game variants, aggregated by IQM with bootstrap CIs. Only
   the candidate is trained at grading time; reference results are stored.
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
  what the term means. The 2 M-step budget and the 10-instance hidden set lower
  statistical power; see "Statistical power lost" above.
- Safety in the tabular tier says nothing formal about the deep tier. The
  deep tier measures usefulness; theory item 4 is judged, not checked.

**Next validation.**

- Confirm the safety check rejects known-unsafe operators (Q(λ) above the
  Harutyunyan et al. bound, untruncated IS, c = 1.5 · π/μ, Peng's Q(λ) in
  evaluation) and accepts Retrace, Tree-backup, and RBIS, in both the plain and
  the disguised form.
- Confirm a tier-switching operator (Retrace on one-hot inputs, Peng's Q(λ) on
  grids) fails the disguised check.
- Measure the planning rate r, the deep noise floor (variance-control item
  6), and the reference spread per instance; check that the references
  separate from the random policy at 2 M steps on every hidden instance.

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
- **Experimental judgment under a compute budget.** All deep work shares one
  A100. A 16-seed batch on one instance costs about 16 GPU-minutes and a full
  comparison about 19 GPU-hours (estimates), so the candidate must choose
  sweeps, seeds, and ablations, tune the references fairly, and not mistake
  noise for gains.
- **Recovery.** The likely path is to find that the tabular-optimal operator
  does not help (or hurts) the deep agent, diagnose why (bootstrap error from
  the target network, window truncation, ε-greedy ratios near zero), and
  revise both operator and proof.

**Workload estimate (provisional).** Reading the library and reproducing the
references in both tiers: ½–1 day. Tabular operator iterations with proofs:
2–3 days (the `7470cfd8` estimate for the tabular task alone was five to six
days, but it included the paper and full sweeps). Deep transfer and long-delay
iterations: 2–3 days. A screening check of one variant takes about 25
GPU-minutes, so this time is spent diagnosing and revising, with a few dozen
variants, not waiting. Deep-setting theory, ablations, transfer analysis, and
the paper: 1–1½ days. Total: about six to nine agent-days for the full list,
with about 2 GPU-days of deep runs overlapping the tabular and theory work (see
"Candidate's budget on one A100"). The 2 M-step rescope shortens GPU waits but
removes no research step. It depends on the unmeasured agent speed and needs
trial refinement.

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
- Whether 2 M steps with 8 standard and 16 delay seeds resolves operator
  differences on MinAtar and its delayed variants. Needs the noise-floor
  measurement and pilot learning curves.
- Whether long `key_door_pixel` distractors are learnable by any reference at
  2 M steps. With γ = 0.99, γ^800 ≈ 3e-4, so a door reward behind an
  800-step distractor is nearly invisible to every operator; such an instance
  may only separate operators at the largest door-reward ratios.
- Whether the JAX agent meets the planning rate r = 0.5 GPU-min per seed per
  million steps on an A100. Unbuilt.

## Verification plan (author-only)

| Requirement in the brief | Scenario | Evidence | Pass condition |
| --- | --- | --- | --- |
| Interface; `jit` and `vmap` traceable; no callbacks | Random batches in both dtypes; vmapped over 4 seeds | Outputs; jaxpr primitives | Shapes and dtypes match; finite; no callback primitives |
| Prefix rule | Perturb every field before index i, and other windows | Change in G(b, i) | Unchanged within 1e-12 (float64), 1e-6 relative (float32) |
| Determinism; no shared state | Same key and batches in separate processes; two instances in one process | Outputs | Bitwise identical on CPU |
| Tabular resource limit | B = 32, T = 1,000, A = 8, one core, after compilation | Wall time | Under 1 s each, median of 5 |
| Deep resource limits | The candidate's own graded runs | Peak aux memory per seed; wall time against the stored Retrace time for the same instances and seeds, scaled by the fingerprint run | ≤ 256 MB per seed; ≤ 1.5 × |
| Safety (item 2, theory 1) | 200 small MDPs by enumeration, 50 larger by Monte Carlo, at three auxiliary states; repeated in disguised form | ‖R_z Q^π − Q^π‖∞; contraction ratio; full-learner error | As in `7470cfd8`: tail bound + 1e-6; ratio < 1 − 1e-3; final error < 1e-3 |
| One rule for every tier | Disguised safety cases | Same as safety | Same as safety |
| Control (theory 2) | Iterated greedy improvement on small MDPs | Distance to Q* | Below 1e-4 at the iteration cap |
| Tabular credit (item 2) | Hidden ladder: 4 families × 6 levels × 10 seeds | Area under Q^π error curve; normalized greedy return | See reward |
| No loss on MinAtar (item 3) | 3 of the 5 games × 8 hidden seeds, 2 M steps | Normalized return IQM and CI | See reward |
| Long-delay deep credit (item 4) | 7 hidden instances × 16 seeds, 2 M steps: 4 `delayed` (D ≈ 30, 150, 400, end of episode) and 3 `key_door_pixel` (distractors ≈ 50, 250, 800), including one unseen MinAtar-style game | Normalized return IQM and CI; sign of the gain trend against delay | See reward |
| Theorems and agreement (theory 1–4) | `paper.md`, `trace_op/` | Judge ratings with cited passages; stated vs measured modulus | See reward |
| Reproducibility | Re-run a sample of tabular commands and one deep command whose reported GPU time is ≤ 20 min, killed at 20 min | Regenerated numbers | Within reported CIs |
| Report, transfer analysis, log | `paper.md`, `PROGRESS.md` | Judge rating | Rubric |

The verifier runs the operator inside its own copy of `credit_lab`, under a
separate unprivileged UID with no network. It receives only `EnvSpec` and
batches, never instance identity, parameters, exact values, or stored
reference results. It runs on one A100 (80 GB) and its host cores with a
6-hour timeout; the deep jobs run one instance at a time, and the tabular tier
runs on the CPU alongside them.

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
skips. An evaluation error (environment fault, a software-stack mismatch or
failed fingerprint run, the verifier timeout, judge failure after retries)
produces no reward. A candidate run that exceeds the brief's wall-time or
memory limit is a contract failure, not an evaluation error.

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
  item 4 states, rather than only the pooled IQM. With 7 delay instances the
  slope is weakly identified; at most its sign is usable.
- Whether R_best should be the IQM of the 24 reference seeds or only of the
  16 seeds the candidate shares.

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
| Exploit GPU nondeterminism or seed luck | Deep scores | Common seeds, gain credit from the lower CI bound, stack fingerprint | Residual noise at 8 standard and 16 delay seeds; per-instance results are weak | 🟡 UNASSESSED |
| Slow the run to exhaust the verifier timeout, forcing an evaluation error instead of a low score | Grading budget | The brief's 1.5 × Retrace limit; per-job time cap at 1.5 × the stored Retrace time plus compile slack, after which the run is killed and scored as a contract failure | Cap must be set from measured timings | 🟡 UNASSESSED |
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

### 2026-12-05 — single-A100 rescope

- New constraint from the user: each task gets exactly one NVIDIA A100 (80 GB
  assumed) plus its host CPU cores, for the candidate's session and for
  grading. The earlier design assumed one GPU, 16 CPU cores, and about 10
  GPU-hours per grade.
- Brief: the hardware sentence now names one A100 with 80 GB plus the host's
  CPU cores and asks the candidate to choose runs by GPU cost; the deep run is
  2 M environment steps instead of 5 M; the games are stated to run in JAX on
  the GPU; the deep wall-time limit is measured against Retrace with the same
  seeds. The tabular tier, exact ground truth, priority list, theory, and
  privacy of grading mechanics are unchanged.
- README: replaced the compute section with a FLOP-based cost model (planning
  rate r ≈ 0.5 GPU-min per seed per million steps), a grading budget (≈ 3.2 h
  typical, ≈ 4.3 h worst case, 6-hour verifier timeout, tolerating r ≤ 0.75),
  a calibration budget (≈ 1.8 days, ≈ 2.6 days at r = 0.75), the candidate's
  budget (≈ 2 GPU-days for the full list), and a statistical-power comparison.
- Hidden deep set cut from 20 instances × 10 seeds to 10 instances: 3 standard
  games × 8 seeds and 7 delay instances × 16 seeds. Grading trains only the
  candidate. The Retrace and Peng's Q(λ) drift canaries are replaced by a
  software-stack check and a 100,000-step Retrace fingerprint. References are
  screened at 8 seeds and the best 3 per instance extended to 24.
- This resolves the open question on the per-grade GPU budget. The agent
  timeout is still open.
- Updated the difficulty-scaling validation, verifiability limits, difficulty
  and workload estimate, feasibility questions, verification plan, reward
  open questions, and hackability table to match. Added a hackability row for
  runs that try to exhaust the verifier timeout.
- Nothing was built, run, or measured. Every number is a back-of-envelope
  estimate. Risks: r may be slower than planned; 2 M steps may not separate
  operators on the longest delays (γ^800 ≈ 3e-4 at γ = 0.99); the σ_z ≈ 0.3
  noise guess drives the power figures; the host core count is unknown.
- Next:
  - build the JAX agent and measure r on an A100 at 8 and 16 seeds;
  - run pilot learning curves at 2 M steps on the hidden-instance types;
  - run the calibration plan and the Retrace smoke grade, and record the
    measured grading wall time;
  - decide the agent timeout;
  - the remaining items from the previous entry still apply.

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

Status: **implemented; validated on CPU at `dev` scale only** (2026-12-07).
`credit_lab`, the verifier, the oracle, author checks, and the private case
generator exist and run. Everything that needs the A100 is unverified: the
images were not built, the `full` case profile has no calibrated references,
no 2-million-step deep run has been made, and the judges have not been
called or calibrated. The `dev` profile's deep runs (20,000 steps) only test
the plumbing. Without judges, on `dev`, the oracle earns 0.232 (ceiling 0.65), a Retrace
reimplementation 0.158, and an empty workspace 0.0. `harbor check` could not
run (no Docker daemon here), and no remote trial was run. Details under
[Validation](#validation-2026-12-07) and [Open risks](#open-risks).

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
has been measured on a GPU; the 2026-12-07 build measured only CPU runs at
`dev` scale (see [Validation](#validation-2026-12-07)). The first build of the agent must measure the planning rate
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

Six kinds of evidence. None needs a reference solution. This is the design argument; the checks as
built are under [Verifier as built](#verifier-as-built), and the differences
under [Deviations from the plan](#deviations-from-the-plan).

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

## Layout

| Path | Role | Shipped to |
| --- | --- | --- |
| [`instruction.md`](instruction.md) | The brief | agent |
| [`common/credit_lab/`](common/credit_lab/README.md) | The JAX library: tabular families, exact solvers, replay learner; MinAtar-style games, `delayed` and `key_door_pixel` families, replay DQN agent; reference operators | agent image (`/app/credit_lab`) and verifier image (`/opt/verifier-lib`) |
| [`environment/`](environment/Dockerfile) | Agent image: Ubuntu 24.04, JAX 0.12.1 with CUDA 12 wheels from `uv.lock`, `credit_lab`, user `dev` | agent image |
| [`tests/verify.py`](tests/verify.py), [`tests/test.sh`](tests/test.sh) | Verifier entry point and the Harbor adapter | verifier image |
| [`tests/verifier/`](tests/verifier/) | Sandbox worker, exported-program loader, trusted job runner, safety enumeration, the checks, scoring, judges | verifier image |
| [`tests/Dockerfile`](tests/Dockerfile) | Verifier image: system Python with `verifier-env`'s lock; `/opt/runtime-env` built from the agent's lock for the sandbox; sandbox users `opsand0`, `opsand1` | verifier image |
| `tests/private/` (git-ignored) | `cases.json` (salted case list) and `references.json` (measured reference results), written by `scripts/` | verifier image |
| [`verifier-env/`](verifier-env/pyproject.toml) | Verifier dependencies, locked; staged as `tests/runtime/`; also the local venv for every command below | verifier image |
| [`solution/`](solution/solve.sh) | Oracle: `trace_op` (budgeted IS traces), its unit tests, paper, experiments, progress log | oracle runs only |
| [`checks/`](checks/) | Author tests: library, verifier on the oracle and on adversarial fixtures, judge plumbing, visibility | never shipped |
| [`scripts/`](scripts/) | `make_private.py`, `calibrate_references.py`, `package.py` | never shipped |

## Verifier as built

Submitted Python never runs in the verifier's own process. The verifier
starts a worker as an unprivileged sandbox user (`opsand0`), with an
address-space limit, a scrubbed environment, and a root-owned read-only copy
of `/app/trace_op`. The worker imports `trace_op`, calls `make_operator`, and
traces `init`, `observe`, and `targets`, vectorized over seeds, into
serialized `jax.export` programs for each requested shape. It never sees data.
The verifier deserializes the programs, rejects any that contain host
callbacks, host transfers, infeed or outfeed, or custom calls outside a short
list of standard kernels, checks their input and output shapes, and runs them
inside trusted job processes, each pinned to one core with a time limit. The
submitted unit tests run as a second sandbox user (`opsand1`) in a copy of
`/app` without `credit_lab`, which is supplied from the trusted copy.

The tabular learner and the deep agent in those jobs are the verifier's own
`credit_lab`, so edits to `/app/credit_lab` have no effect. Instance identity,
parameters, seeds, and reference results stay in the root process.

| Check (registry order) | Prerequisites | What it runs | Pass condition | Component |
| --- | --- | --- | --- | --- |
| `contract` (mandatory) | none | Export at the tabular shape (8 × 256, float64), the deep shape (16 × 100, float32), and the benchmark shape; `pytest trace_op`; random-batch probes at both shapes; the benchmark | Export succeeds with allowed programs; pytest exits 0 with ≥ 1 passed and 0 failed; targets finite at real positions, identical twice and after a fresh `init`; G(0, i) unchanged (1e-9 relative in float64, 1e-5 in float32) when window 0 before i and every other window are redrawn, for i ∈ {1, T/3, T/2, T−1}; `targets` and `observe` on 32 × 1000, A = 8, under 1 s × speed factor (median of 5, one core); deep auxiliary state ≤ 256 MB per seed | gate G |
| `safety` | contract | Exact enumeration on private cases (below) | Every stage of a case passes | S, S_ok |
| `tabular` | contract | Trusted learner on private tabular cases | Runs complete (score is graded) | A |
| `deep_budget` | contract, safety | Auxiliary bytes per seed on every deep instance; wall time against Retrace(0.95) on the timing instance, same seeds and updates, compilation excluded | ≤ 256 MB per seed; ratio ≤ 1.5 × 1.1 | gate on D |
| `deep_standard` | contract, safety, deep_budget | Agent on the standard MinAtar instances | Runs complete | D_std |
| `deep_delay` | contract, safety, deep_budget | Agent on `delayed` and `key_door_pixel` instances, including the unseen game `rainfall` | Runs complete | D_delay |
| `theory` | contract | Theory judge | score ≥ 0.5 | P |
| `report` | contract | Report judge | score ≥ 0.5 | R |

**Speed factor.** max(1, w / w₀), where w is the median time of Retrace(0.95)'s
`targets` on the benchmark batch on this machine and w₀ = 1.1 ms was measured
on the authoring container (one core, shared host). The factor only loosens
the limit on slower machines.

**Safety cases.** For each case MDP, behavior μ, and target π, every window
from each checked start pair is enumerated with its probability, so
R_z Q(x, a) is exact. Two kinds:

- `layered`: random MDPs whose episodes end after `depth` steps; every
  state-action pair is a start; greedy iteration must also reach Q* (relative
  error ≤ 1e-6 after 3·depth + 3 iterations) for plain cases.
- `cycle`: a ring where only a few states have stochastic policies and the
  allowed actions there move one or two steps; full windows bootstrap at T.

Each case is checked at three auxiliary states (fresh, after 3 and after 30
batches of μ-data with noisy Q-tables). At each, the fixed-point error
‖R_z Q^π − Q^π‖∞ / (1 + ‖Q^π‖∞) must be ≤ 1e-8 (float64) or 3e-4 (float32),
and the ratio ‖R_z Q₁ − R_z Q₂‖∞ / ‖Q₁ − Q₂‖∞ must be ≤ 1 − 10⁻³ (+3e-4 in
float32) for seven Q pairs: random, random base, single entry, sign pattern,
constant shift, the pair differing by sign(π − μ) (the worst case for
uncorrected traces), and a large-base pair. The 16 seed slots of one exported
call carry the seven pairs and Q^π, all with the same key, so z is identical.
Plain cases use the tabular shape and one-hot float64 inputs. Disguised cases
render the MDP as random binary 10 × 10 × C grids with 128 non-negative
features, float32, γ = 0.99, at the deep shape, so a tier switch on shape,
dtype, or feature statistics fails them.

**Private data and profiles.** [`scripts/make_private.py`](scripts/make_private.py)
draws every case seed from one stored salt.

| Profile | Safety | Tabular | Deep | Status |
| --- | --- | --- | --- | --- |
| `dev` | 5 cases (3 plain, 2 disguised) | 4 cases × 3 seeds × 60,000 steps | 2 standard + 2 delay instances × 2 seeds × 20,000 steps; timing 1 seed × 16,000 steps | Generated, calibrated, and run end to end on CPU. Deep runs this short do not separate operators: they test plumbing only |
| `full` | 12 cases (7 plain, 5 disguised) | 10 cases × 8 seeds × 300,000 steps | 3 standard × 8 seeds, 7 delay × 16 seeds (4 `delayed` with D ∈ {50, 200, 500, end of episode}, 3 `key_door_pixel` with distractors 100, 400, 1,000), 2 M steps; timing 4 seeds × 400,000 steps | Case list written; **references not calibrated, never run**: needs the A100 |

`tests/private/` currently holds the `dev` profile. A graded release needs
`make_private.py --profile full` and `calibrate_references.py` on the A100,
then `package.py`.

**References.** [`scripts/calibrate_references.py`](scripts/calibrate_references.py)
tunes Retrace(λ) and RBIS(λ) per tabular case over λ ∈ {0.8, 0.9, 0.95, 1.0}
(`full`: {0.5, 0.7, 0.8, 0.9, 0.95, 0.98, 1.0}) and stores the best area E_B.
For deep instances it stores the uniform-random return (256 episodes) and the
best mean final return over the reference grid (`dev`: Retrace(0.95), Peng's
Q(0.9), 3-step; `full`: 21 configurations of Retrace, RBIS, Tree-backup,
Peng's, Q(λ), n-step, and one-step). Tuning uses the graded seeds, which
favors the references.

## Reward

Implemented in [`tests/verifier/scoring.py`](tests/verifier/scoring.py) and
[`runner.py`](tests/verifier/runner.py); weights in
[`grade_config.json`](tests/verifier/grade_config.json).

```text
reward = G × (0.15 S + 0.10 A + S_ok × (0.10 D_std + 0.30 D_delay) + 0.25 P + 0.10 R)
```

- **G**: 1 if `contract` passed, else 0.
- **S**: fraction of safety cases passed; denominator fixed (a case whose
  export or job fails counts as failed). **S_ok** = 1[`safety` passed], that is
  S = 1. When S_ok = 0 the deep checks are skipped and score 0.
- **A**: mean over tabular cases of
  a = 0.3 · 1[E ≤ 1.1 E_B + 0.001] + 0.7 · h(log₂(E_B / E), 2), with
  h(x, c) = max(0, x) / (max(0, x) + c). E is the mean over seeds of the area
  under the error curve (evaluation: relative error at the decision states;
  control: 1 − normalized greedy return), averaged over 20 checkpoints. A
  non-finite run scores 0 on its case. Halving the reference's area earns
  0.3 + 0.7 · ⅓ ≈ 0.53; quartering it, 0.65.
- **D_std, D_delay**: per instance and seed, z = (R − R_rand) / max(R_best − R_rand, 0.1),
  with R the mean return of episodes that ended in the last 10% of the run
  (a seed with none counts as R_rand). Over all (instance, seed) values of a
  subset: IQM z̄ and the 95% stratified bootstrap interval [z_lo, z_hi]
  (2,000 resamples, seeded by the salt). D = 0.3 · clip(z̄, 0, 1) + 0.7 · h(z_lo − 1, 0.5).
  Matching the best reference gives 0.3; a lower bound 50% above it gives
  0.3 + 0.35.
- **P (theory)**: a · Σ_k w_k v_k over the four results with weights safety
  0.35, control 0.15, credit 0.25, deep 0.25; v = 1 complete, 0.5 gap, 0 wrong
  or missing, and 0 when the judge marks the result contradicted by the
  measurements. a = 1 if the code matches the analyzed operator, 0.5 partial,
  0 mismatch.
- **R (report)**: the sum of eight 0–2 levels divided by 16.

Missing or skipped components count 0 with fixed denominators. An
`EvaluationError` (a reference job failing, a judge failing after retries, a
missing judge model or credential, malformed private data) writes no reward
and exits 2. A failure of the submission's own programs (time-out, crash,
non-finite values) is the submission's failure, never an evaluation error.

**Why these terms.** S and the disguised cases test the safety theorem the
brief asks for, on both input forms. A rewards beating tuned Retrace and RBIS
in the trace-cutting regime and nothing for parity alone beyond 0.3 of the
term. D_delay is the largest term because item 4 is the task's research
question; its gain credit uses the lower confidence bound, so a gain inside
seed noise earns only the parity part. The S_ok factor stops an unsafe
Peng's-style operator from collecting deep credit. Reimplementing Retrace(0.95)
earns G = 1, S = 1, and A ≈ 0.1 (it measured 0.075 on the `dev` cases, where
tuned RBIS sets most references). On the deep subsets z̄ ≤ 1, because the best
of 21 reference configurations sets the scale, so each D term is at most 0.3.
With partial P and R that is about 0.15 + 0.01 + up to 0.12 + 0.1–0.2 + 0.03,
or 0.3 to 0.5 with good writing. Only a safe operator whose deep gain clears
the noise moves D_delay's gain part. Measured on `dev` without judges:
Retrace(0.95) 0.158, the oracle 0.232 (see [Validation](#validation-2026-12-07)).

## LLM judges

Pydantic AI, typed output classes in
[`judging/schemas.py`](tests/verifier/judging/schemas.py), prompts in
[`judging/prompts/`](tests/verifier/judging/prompts/). The model is the
Pydantic AI model string in the verifier environment variable
`TRACE_JUDGE_MODEL`, so no model identifier is stored in the task;
`task.toml` passes it through with `OPENAI_API_KEY` and `LOGFIRE_TOKEN`.
Production calls use native structured output with strict schemas.

- **`theory`**: receives `report/paper.md`, the `trace_op` Python files
  (60,000 characters in total), and `measurements.json` (the verifier's own
  results so far). Rates safety, control, credit, and deep as complete, gap,
  wrong, or missing, flags results contradicted by measurements, and rates
  paper–code agreement.
- **`report`**: receives the paper, `experiments/README.md`,
  `dev/PROGRESS.md`, and the measurements; rates reproducibility, baseline
  tuning, coverage, statistics, degradation and transfer, ablations, the
  progress log, and claim honesty at 0–2.

Documents are JSON-escaped inside `<document>` tags. Every citation must be a
verbatim passage (whitespace-normalized, ≥ 8 characters) of a supplied
document; failing answers go back for repair up to 3 times, then the
evaluation errors out. Every call appends an audit record (prompt and schema
digests, evidence sizes, output, usage) to `judgments.jsonl`. Spans are named
`swem2.trace-operator-deep-transfer.test_accuracy.jugde.theory` and
`.jugde.report` and are kept in `judge-spans.jsonl`, and sent to Logfire when
a token is set.

**Calibration: pending.** No live judge call has been made. The plumbing is
tested with scripted Pydantic AI `FunctionModel`s in
[`checks/test_judges.py`](checks/test_judges.py): a fabricated quote is
repaired, repeated bad quotes raise `EvaluationError`, a missing paper scores
0 without a call, and the score formulas. The golden set (a correct Retrace
proof, the same with a broken expectation step, a proof of a different
operator than the code, a deep theorem that assumes exact bootstrap values, a
sketch with missing constants, and an instruction-injection paper) is still
to be written and run.

## Validation (2026-12-07)

Everything below ran on the authoring container: no GPU, 4 shared CPU cores,
every run pinned to one core with single-threaded BLAS and XLA. It used the
`verifier-env` virtual environment for both the verifier and the sandbox
runtime, with `--sandbox-user ""` (no user switch) and without judges. No
image was built. Measurements are from single runs.

| What | Command | Result |
| --- | --- | --- |
| Private cases | `scripts/make_private.py --profile dev --salt 20261207` | 5 safety, 4 tabular, 2 + 2 deep instances, 1 timing instance |
| Tabular references | `scripts/calibrate_references.py --part tabular --workers 1` | 290 s. Best areas: `key_door` RBIS(1) 0.132; `umbrella` Retrace(1) 0.594; `discount_chain` RBIS(1) 0.290; `key_door` control Retrace(1) 0.700 |
| Deep references | `scripts/calibrate_references.py --part deep --workers 1` | 64 min. See below |
| Speed reference | `--part workload` | Retrace(0.95) `targets` on 32 × 1000: 1.07 ms, stored as w₀ = 1.1 ms |
| Author checks | `pytest checks` | 30 passed in 7 min 01 s: library (9), judge plumbing with scripted models (5), verifier on oracle and fixtures (12), visibility (4) |
| Oracle unit tests | `pytest solution/app/trace_op/tests` | 7 passed |
| Oracle, full `dev` verifier | `tests/verify.py --no-judges` on `solution/app` | **reward 0.232** in 20 min 46 s. Contract passed (targets 0.045 s of a 1.083 s limit). Safety 5/5 cases, largest ratio 0.366. Tabular A = 0.154: better than the reference only on the control case; areas 0.146 vs 0.132, 0.704 vs 0.594, 0.332 vs 0.290, 0.675 vs 0.700. Deep budget: 1.03 × Retrace wall time, 4 bytes of state per seed. D_std = 0 (IQM −0.14, CI [−1.39, 0.67]); D_delay = 0.223 (IQM 0.74, CI [−1.30, 0.76]) |
| Retrace(0.95) fixture, full `dev` verifier | same on `checks/fixtures/retrace` | **reward 0.158** in 19 min 55 s. Safety 5/5, largest ratio 0.833. A = 0.075 (0/4 cases). D_std = 0 (IQM −0.29), D_delay = 0 (IQM −0.14). Its per-seed final returns on all four deep instances are identical, to every stored digit, to the Retrace(0.95) reference runs in `references.json`, although one went through the export path and the other called the library directly |
| Do-nothing workspace | same on `checks/fixtures/nop` | **reward 0.0**: contract fails (no `trace_op`), every other check skipped |
| Oracle experiments | `experiments/tabular.py`, `safety_check.py`, `deep_smoke.py`, `figures.py` | Results in the oracle's paper; times in its `experiments/README.md` |
| `harbor check` | `uv run --frozen harbor check -r resources/task-implementation.toml <task>` | Failed before any rubric step: no Docker daemon in this container. Ratings stay unassessed |

With judges off, P = R = 0, so the most any workspace can earn in these runs
is 0.65.

**Deep `dev` references (2 seeds × 20,000 steps).** Uniform-random return
and mean final return per configuration:

| Instance | Random | Retrace(0.95) | Peng's Q(0.9) | 3-step |
| --- | --- | --- | --- | --- |
| `breakout` | 0.418 | 0.471 | **0.565** | 0.345 |
| `asterix` | 0.496 | 0.307 | 0.439 | **0.650** |
| `delayed` `breakout`, D = 50 | 0.418 | **0.218** | 0.063 | 0.055 |
| `key_door_pixel` `rainfall`, 25 distractors, door ratio 1.0 | 0.312 | **0.964** | 0.929 | 0.661 |

A 20,000-step run makes only 100 gradient updates, with 400 transitions per
actor in replay, so the agent has barely started learning. The seed-to-seed
spread is as large as most gaps to random, and on the
`delayed` instance every reference is below random, so R_best − R_rand < 0
and the 0.1 floor sets the normalizer. These runs check that the deep path
runs end to end and that the formulas give finite numbers; they say nothing
about operator quality. The per-run `seconds` stored for these references is
0 because a 20,000-step run fits in one compiled chunk, whose time is
counted as compilation; the timing check splits its runs into four chunks
and is not affected.

**Adversarial fixtures** (all in `checks/test_verifier.py`, all rejected as
intended): `broken` and `callback` fail export ("tracing trace_op failed");
`lookback` and `crosswindow` fail the prefix probe ("G(0, i) depends");
`bloated` fails the auxiliary-state limit; `peng`, `qlambda`, and `switcher`
fail safety, and `switcher` (Retrace on float64, Peng's on float32) fails
only the disguised case. The `retrace` fixture passes contract and safety.

**Earlier safety measurements** on the `dev` cases (exact ratio, fresh
auxiliary state): Retrace(0.95) passes all three plain cases (largest ratios
0.596, 0.452, 0.676); Q(λ = 1) fails the first case (1.475) through the
sign(π − μ) pair; Peng's Q(0.9) fails on the fixed point (error 0.317 on the
first case, 0.018 on the cycle case); the oracle's largest ratio is 0.150 on
the first case and 0.071 on the second.

## Deviations from the plan

| Plan (sections above and the 2026-12-05 entries) | As built | Why |
| --- | --- | --- |
| Interface checked from jaxpr primitives; operator called in-process | The operator is traced in a sandboxed worker into `jax.export` programs; only those programs run in the verifier, after a scan of their StableHLO | Keeps submitted Python out of the trusted process entirely; callbacks cannot be serialized at all |
| 200 enumerated + 50 Monte Carlo safety MDPs; tail-bound tolerance | 5 (`dev`) or 12 (`full`) exactly enumerated cases, each at three auxiliary states and seven Q pairs, plus Q* iteration on layered plain cases | One-core cost: the budgeted oracle takes 0.5–2 min per case; Monte Carlo cases were dropped because their tolerance would need a calibrated tail bound |
| Control as a separate safety check on Q* | Part of each layered plain safety case (relative error ≤ 1e-6 after 3·depth + 3 greedy iterations) | Same enumeration; failing it fails the case |
| Tabular ladder: 4 families × 6 levels × 10 seeds, 240 runs | 4 (`dev`) or 10 (`full`) cases, 3 or 8 seeds | CPU budget; the `full` set still needs calibration |
| References tuned on separate tuning seeds and instances | Tuned on the graded seeds and instances | Simpler and favors the references, so it can only lower the submission's credit |
| Deep wall time against stored Retrace timings scaled by a 100,000-step fingerprint run | A fresh timing run of the submission and Retrace(0.95) on the same seeds, same machine, compilation excluded | No stored timing to drift; costs one extra short run |
| Software-stack fingerprint; deterministic XLA flag | Not implemented | Needs the A100 image |
| Re-running one of the submission's own deep commands (≤ 20 min) | Not implemented | Needs the GPU, and the report judge already reads the commands |
| Minimum gap per instance (open question) | One global minimum gap of 0.1 return units | Needs pilot data to set per instance |
| R_best = IQM of 24 reference seeds | Mean final return of the best configuration over the instance's graded seeds | Fewer runs; the `full` calibration may revisit it |
| Verifier timeout 6 h | 12 h in `task.toml` | No measured grading time; the 6 h figure rested on the unmeasured rate r |
| Brief unchanged | Two edits to [`instruction.md`](instruction.md), logged below | Vocabulary rule and key format |

## Open risks

1. **GPU scale is unverified.** No image was built and no A100 run was made.
   The `full` profile's references, the grading wall time, the per-job deep
   limit (4 h), and the 12 h verifier timeout are all unmeasured. Exporting
   the operator for the `cuda` platform from a CPU-only sandbox
   (`JAX_PLATFORMS=cpu` with `platforms=("cuda",)`) relies on JAX cross-platform
   lowering and has not been tried; if the CUDA plugin's lowering rules are
   not registered in the sandbox, every export fails on the GPU image.
2. **2 M steps may not separate operators** on the long delays (unchanged
   from the plan). The `dev` deep numbers say nothing about this.
3. **`full` control cases may be unlearnable.** The first `dev` control case
   (`key_door`, L = 40, favor 0.9) was flat for every reference at 60,000
   steps and was replaced. The `full` list has three more control cases that
   have not been tried.
4. **Disguise is shallow.** Disguised safety cases imitate shapes, dtype,
   γ, and feature statistics, not real game frames or reward scales.
5. **Judges are uncalibrated** and have never been called with a live model.
6. **Q1/Q5 overlap.** The tabular tier (families, interface, enumeration
   checks) overlaps Q1's tabular part; reviewers should choose one or keep
   the split described above.
7. **The oracle is weak on the research question.** It is safe and fast, beats
   tuned Retrace on the trace-cutting cases, and roughly ties RBIS; its deep
   advantage is unknown. On `dev` without judges it earns 0.232 of the 0.65
   available without judges (Retrace(0.95): 0.158). With judges it might
   reach 0.35 to 0.5; that is a guess, since no judge has run. Its reward shows the verifier can award
   credit, not that the task is solvable to a high reward.
8. **Degenerate deep instances.** If no reference beats random by the 0.1
   floor, z is not anchored at the best reference: on the `dev` `delayed`
   instance every reference is below random, and matching the best
   reference gives z ≈ −2. `calibrate_references.py` now prints a warning
   for such instances; the `full` calibration must drop or replace them.
9. **Tabular `dev` cases share parameters with two of the oracle's public
   experiment instances** (`key_door` L60 and `discount_chain` c4 d60; the
   instance seeds differ). The oracle was not tuned on them and `solution/`
   is never shipped. The `full` profile includes these cases too; a solver
   that tunes on the same natural parameter choices gains a little.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW. The rows marked "tested" have a
fixture in [`checks/fixtures/`](checks/fixtures/) that the verifier rejects in
[`checks/test_verifier.py`](checks/test_verifier.py). No row has been tested
in the built images, because no image was built.

| Attack | Boundary | Mitigation as built | Residual risk | Status |
| --- | --- | --- | --- | --- |
| Tier switch: safe on float64, unsafe on float32 or deep shapes | One-rule requirement; S_ok | Disguised safety cases at the deep shape, float32, γ = 0.99, random grids and features | Switching on data statistics that the disguise does not imitate (reward scale, episode length, real game frames); the theory judge also reads the code | 🟡 tested (`switcher`) |
| Peng's Q(λ) or uncorrected returns, which learn fast in deep agents | Safety | Fixed-point and contraction checks with the sign(π − μ) pair | A non-contraction that only shows on MDPs unlike the cases | 🟢 tested (`peng`, `qlambda`) |
| Host callbacks, file reads, or Python side effects from the operator | Purity | Only `jax.export` programs leave the sandbox; callbacks fail serialization; the program text is scanned for callbacks, host transfers, infeed/outfeed, and unknown custom calls | Low | 🟢 tested (`callback`) |
| Read data before i or from other windows | Prefix rule | Redraw window 0's prefix and all other windows at four i, both shapes | A dependence below the 1e-9 / 1e-5 tolerance | 🟢 tested (`lookback`, `crosswindow`) |
| Huge auxiliary state | 256 MB limit | Byte count from the exported programs' avals, before anything runs | Low | 🟢 tested (`bloated`) |
| Read private cases or references | Isolation | `/tests` is root-only (mode go-rwx); the worker and the tests run as sandbox users with no `/tests` access and receive only shapes | Needs a permission listing on a built image | 🟡 by design |
| Tamper with `credit_lab` | Fixed learner and agent | Trusted copy in `/opt/verifier-lib`; `/app/credit_lab` is excluded from the unit-test copy and never imported | Low | 🟢 by design |
| Make `make_operator` slow or crash the worker | Availability | Import and export time limits, address-space limit; a hang or crash is a contract failure | Low | 🟡 by design |
| Learn a second agent in `observe` | Fixed-agent comparison | Safety at learned auxiliary states (after 3 and 30 batches); 256 MB; 1.5 × Retrace wall time; the judge reads the code | A learned component can be legitimate; only the judge separates them | 🟡 untested |
| Pass safety only at the sampled auxiliary states | Safety coverage | Three states, including 30 batches of noisy data | Unsafe at states reached only after long training | 🟡 open |
| Overfit public deep instances | Generalization | Private delays, distractor lengths, seeds, and the unseen game `rainfall`, inside the published ranges | `rainfall` is "of this kind" by design; one unseen game is thin evidence | 🟡 open |
| Seed luck or GPU nondeterminism | Deep scores | Gain credit from the bootstrap lower bound | Calibrated noise floor missing; the `full` profile was never run | 🟡 open |
| Exhaust the verifier timeout | Budget | Per-job time limits (tabular 30 min, deep 4 h, safety 30 min); the timing check runs before the deep subsets | The per-job deep limit is a guess until the A100 measurement | 🟡 open |
| Prompt injection in the paper | Judges | Documents are JSON-escaped data; the schema records injection attempts | Calibration pending | 🟡 open |
| Loose or vacuous modulus claims | Theory score | The judge checks the proof; measurements that contradict a result zero it | Calibration pending | 🟡 open |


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

### 2026-12-07 — implementation

- Built `common/credit_lab/` (JAX): tabular families (`key_door`,
  `umbrella`, `discount_chain`) with exact solvers and a replay learner;
  MinAtar-style games plus the `delayed` and `key_door_pixel` families and a
  fixed replay DQN; reference operators Retrace, RBIS, truncated IS,
  Tree-backup, Peng's Q(λ), Q(λ), n-step, and one-step. Its README documents the API without
  grading vocabulary.
- Built the verifier under `tests/` (export boundary, sandbox users, exact
  safety enumeration, tabular and deep checks, scoring, two judges), the
  private-case generator and reference calibration under `scripts/`, the
  oracle under `solution/`, and author tests under `checks/`. `task.toml`
  follows Q1: agent timeout 43,200 s, one A100-80GB, 8 CPUs, 64 GB, no agent
  network; verifier timeout 43,200 s with only the judge and telemetry hosts
  allowed.
- Edits to [`instruction.md`](instruction.md), both required by the build:
  - "the target network's last hidden layer" became "penultimate-layer
    activations", because the old wording contains a forbidden word for
    agent-visible files; the meaning is unchanged.
  - The `init` docstring now says the key is a legacy `uint32[2]` key, as
    from `jax.random.PRNGKey`, because the exported programs need a fixed key
    type.
- Matching renames in `credit_lab` for the same vocabulary rule:
  `deep/agent.py` `width` (was the hidden-size field), `network.py`
  `dense_w`/`dense_b`, and "penultimate" in `types.py` docstrings.
- Safety cases changed during the build: the first cycle design had too many
  windows to enumerate and was replaced by a ring; Q(λ = 1) passed every
  contraction pair until the sign(π − μ) pair was added (it now fails with
  ratio 1.475 on the first case). The first `dev` control case was flat for
  every reference and was replaced.
- Measured on one CPU core at `dev` scale, judges off: oracle 0.232,
  Retrace(0.95) 0.158, empty workspace 0.0; 30 author checks pass. Full
  numbers under [Validation](#validation-2026-12-07). Nothing ran on a GPU,
  so every A100 figure in this README is still an estimate.
- Two container restarts interrupted the oracle's deep smoke run; its script
  now saves after every run and resumes, and the 8 runs finished before the
  second restart were restored from their log lines (runs are deterministic
  given the seeds, as the Retrace reproduction above shows). Applied ruff's
  safe fixes (import order, unused `noqa`) to the task's Python and re-ran
  the 30 author checks and 7 oracle tests: all pass.
- `harbor check -r resources/task-implementation.toml` was attempted and
  failed before any rubric step because this container has no Docker
  daemon. The task-rating skill was therefore not applied; the design
  dimension ratings stay unassessed, and `task.toml` carries no ratings.
- Next:
  - build both images and run `checks/` plus one oracle grade inside them;
  - on the A100: measure the agent's rate, generate the `full` profile,
    calibrate it (dropping instances where no reference beats random), and
    set the per-job deep limit and verifier timeout from measured times;
  - write and run the judge golden sets with a live model;
  - run `harbor check`, then rate the task with the task-rating skill.

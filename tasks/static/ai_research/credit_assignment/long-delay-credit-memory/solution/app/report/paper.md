# Event-memory planning: credit assignment across 2,000-step delays without bootstrapping

## Summary

`delay_agent` is a model-based agent with an explicit, discrete memory. It hashes
each observation to a symbol, remembers the first step and every step where the
symbol changes ("events", at most 8 per episode, with the action taken there),
and counts the steps since the last event. Over these information states it fits
a transition model and a pooled, additive reward model, and computes action
values with one exact backward pass. Credit for a decision made 2,000 steps
before its payoff reaches the decision in that single pass; distractor rewards
are pooled across histories, so their noise cancels when two decisions are
compared instead of growing with the delay.

Priority items completed: 1 (agent, tests; the passive/active contrast for the
references is only partly reproduced, see Limitations), 2, 3, and most of 4 and 5.
Not completed: tuned reference maps (two reference agents were run once each,
untuned, on four small T-mazes), and the active T-maze without shaping, which
the agent fails on every seed.

On 31 public instances with three seeds each (`report/tables.md`), the agent
solves (median normalized return ≥ 0.9) 30. That includes credit-assignment lengths
of 2,000 with distractor noise σ = 1 (marked delayed T-maze, key-to-door, causal
switch with 4 or 8 switches, jittered delays, split payoffs) and memory up to
3,000 steps combined with credit up to 2,000 (unmarked delayed T-maze at
m = 1,000, c = 2,000). It fails the active T-maze without shaping at L = 250 on
all three seeds. Individual seeds fail on 5 other instances. All runs use one CPU
core and take 0–71 s of training (median per instance).

## 1. Method

Notation: an episode is `o_0, a_0, r_0, o_1, ...`; `A` actions; `T` =
`max_episode_steps`. All settings below are the single configuration
(`delay_agent/config.py`) used for every instance.

**Symbols** (`tokens.py`). `x_t = hash(o_t)`, an integer per distinct
observation vector (exact float32 bits). Observations in `delay_lab` are
noiseless encodings of a finite set of latent symbols, so this is lossless.

**Event memory** (`memory.py`). Step t is an event if t = 0 or `x_t != x_{t-1}`.
The memory node `m_t` is a node of a trie whose edges are `(x, a)`: the symbol at
an event and the action taken there. At most `E = 8` events per episode are
recorded; later changes are ordinary steps. The information state is
`s_t = (m_t, x_t, τ_t)` with `τ_t` the steps since the last event. Transitions
in this state space always increase `(depth(m), τ)` lexicographically, so the
state graph is acyclic.

**Data** (`store.py`). For every visited `(s, a, s')` (with `s'` = terminal when
the episode ends): count `N(s, a, s')`, reward sum and sum of squares.

**Reward model** (`rewards.py`). For each finest cell `c = (m, x, τ, a, e)`, `e`
= whether the transition ends the episode, an estimate `r̂(c)` is built level by
level. For a group `g` of cells with sample count `n_g`, mean `ȳ_g`, sample
variance `v_g`, and a prediction `p_g` with variance `v_p` from the previous
level, the group keeps its own mean iff

    n_g ≥ n_min  and  |ȳ_g − p_g| / sqrt(ν_g / n_g) > z_level,
    ν_g = 0 if n_g ≥ n_min and v_g = 0 (deterministic), else max((n_g v_g + w v_p)/(n_g + w), v_p),

and otherwise takes `p_g`. Levels: (1) per `e`, then symbol mean `μ(x, e)`
(z = 4.5); (2) action effect per `(x, a, e)` (z = 4.5); (3) steps effect per
`(x, τ, e)` on rewards with the action effect removed (z = 5.0); (4) memory
effect along trie ancestors, `(m_{≤1}, x, e) → (m_{≤2}, x, e) → … → (m, x, e)`,
on rewards with action and steps effects removed (z = 4.5 at each level);
(5) interactions memory × steps `(m, x, τ, e)` (z = 5.5) and memory × action
`(m, x, a, e)` (z = 4.5), combined additively, then the cell itself (z = 5.5).
`n_min = 3`, `w = 2`.

**Values** (`planner.py`). With `P̂(s'|s,a) = N(s,a,s') / N(s,a)`,

    Q(s, a) = Σ_{s'} P̂(s'|s,a) [ r̂(s, a, e(s')) + V(s') ],   V(terminal) = 0,
    V(s) = max over tried actions of Q(s, a),

undiscounted, computed exactly in one pass in decreasing `(depth, τ)` order.
Untried actions have no value. The returned policy is greedy in `Q` (ties: the
most-visited action, then the lowest index); at an ordinary step of a known
state whose previous action is untried there, it repeats the previous action.
Unknown states take the most common action of the symbol. `Policy.step` returns
`Q` with untried actions filled by the row minimum.

**Exploration** (`explore.py`), during the first 60% of the budget. At event
states: with probability 0.5 a uniform action, else greedy in an optimistic
`Q⁺` where actions tried fewer than 3 times at event states are valued at
`max Q + max(1, range of Q)`, propagated through the same backward pass. At
ordinary steps: with probability 0.25 per episode and symbol, repeat one random
action for the whole episode ("run continuation"); otherwise greedy in `Q⁺`,
repeating the previous action where it is untried. After 60% of the budget the
agent is greedy in `Q` (no optimism). The model is rebuilt after 64, 128, 256,
384, 512, 768, 1,024 episodes and every 256 after that, and once at the end
without optimism.

**What is the credit-assignment rule.** The pooled reward model and the
backward pass (`rewards.py`, `planner.py`). The sequence model is the event trie
(`memory.py`), the replay machinery is `store.py`, and the training loop is
`train.py`.

## 2. Theory

### 2.1 Setting for the analysis

A *delayed-decision chain*: at a decision state the agent picks option
`k ∈ {1, …, K}`; a path of `c` steps follows whose length does not depend on `k`.
Step `t` of the path pays `r_t = μ_t + σ ε_t`, and the last step also pays
`β_k + σ_p η`, with all `ε, η` independent standard normal. Assumptions:

- **(A1) Distractor independence.** `μ_t` does not depend on `k`.
- **(A2) Memory sufficiency.** The information state on the path records `k`
  (the decision is an event) and determines `t`.
- **(A3) Known noise.** The z-test uses the true standard error.
- **(A4) Data.** `n_k` episodes chose option `k`.

Let `Δ = β_1 − β_2` be the gap between two options and `Δ̂` the estimate of
the difference of their values.

### 2.2 Credit-assignment property

**Theorem 1 (variance of the decision gap).** Under (A1)–(A4), let the
distractor cells at path step `t` for options 1 and 2 be pooled unless the
z-test at threshold `z` rejects equality. Then

    Var(Δ̂) ≤ σ_p² (1/n_1 + 1/n_2) + 2c · σ² (1/n_1 + 1/n_2) · ρ(z),
    ρ(z) = 2 (z φ(z) + Φ̄(z)),

where `φ`, `Φ̄` are the standard normal density and upper tail. For `z = 4.5`,
`ρ ≈ 1.5 × 10⁻⁴`. Monte Carlo targets (λ = 1) and the batch one-step TD fixed
point with `k` in the state both give

    Var(Δ̂_MC) = Var(Δ̂_TD(0)) = (c σ² + σ_p²) (1/n_1 + 1/n_2).

*Proof.* The value of option `k` from the backward pass is `Q̂_k = Σ_t r̂_{t,k} +
β̂_k`, a sum of cell means along the deterministic path. Write `D_t = ȳ_{t,1} −
ȳ_{t,2}`, the difference of the two options' sample means at step `t`; under
(A1) `D_t ~ N(0, s_t²)` with `s_t² = σ²(1/n_1 + 1/n_2)`. If the cells are
pooled, both take the same estimate and contribute 0 to `Δ̂`; if the test
rejects, they contribute `D_t`. Under (A3) the test on the pair rejects iff
`|D_t| > z s_t` (testing each cell against the pooled prediction is a
reparametrization of the same statistic up to a constant absorbed in `z`).
Hence the contribution is `D_t 1{|D_t| > z s_t}`, with mean 0 by symmetry and
second moment `s_t² E[Z² 1{|Z| > z}] = s_t² · 2(zφ(z) + Φ̄(z))` (integration by
parts). Contributions of different steps are independent of each other and of
the payoff cells, which contribute `σ_p²(1/n_1 + 1/n_2)` (the payoff cells are
kept separately once the gap is detected, and pooled with variance no larger
otherwise). Summing the `c` steps gives the bound; the factor 2 covers the
steps-effect level, a second test on the same cells. For Monte Carlo, `Δ̂_MC`
is the difference of two means of independent returns with variance
`cσ² + σ_p²`. For batch TD(0) on a tabular state space, the fixed point is the
certainty-equivalence estimate (Sutton, 1988); with `k` in the state the cells of
the two options are disjoint, so the certainty-equivalence value of option `k`
is `Σ_t ȳ_{t,k} + ȳ_{payoff,k}`, which is the Monte Carlo estimate. ∎

**Corollary (episodes needed).** For the decision to be correct with
probability `1 − δ` it suffices that the standard deviation of `Δ̂` be at most
`Δ / Φ̄⁻¹(δ)`. With `n` episodes per option, Monte Carlo needs
`n ≥ 2 (cσ² + σ_p²) Φ̄⁻¹(δ)² / Δ²`, linear in `c σ²`; the pooled estimator needs
`n ≥ 2 (σ_p² + 2cσ²ρ(z)) Φ̄⁻¹(δ)² / Δ²`, in which the delay enters only through
`2cρ(z) ≈ 0.6` at `c = 2,000`. At `c = 2,000`, `σ = 1`, `Δ = 1`, `σ_p = 0`,
`δ = 0.01`: Monte Carlo needs about 21,600 episodes per option, more than the
whole budget; the pooled estimator needs about 7. In addition the payoff cell
itself must pass its own test: with `σ_p > 0` this needs
`n ≥ (z σ_p / Δ)²` samples in the payoff cell (Theorem 2).

**One-step and λ-return targets, incrementally.** With a step size and
synchronous sweeps, one-step TD changes `Q(decision)` only after the payoff's
effect has propagated through `c` successive states, so at least `c` sweeps are
needed before the decision's value depends on the payoff at all, and each
intermediate state's estimate adds its own noise. A λ-return target puts weight
`λ^{c−1}` on the payoff directly (for `λ = 0.95`, `c = 1,000`:
`5 × 10⁻²³`); the rest must arrive by bootstrapping, as for one-step TD. With
function approximation the outcome depends on how the network generalizes
across `k`, which the theorem does not cover. Our pass needs no sweeps: the
acyclic order makes one pass exact for any `c`.

### 2.3 Consistency and bias

**Theorem 2 (consistency).** Suppose (B1) the information state
`s = (m, x, τ)` is sufficient: the distribution of the next symbol, the episode
end, and the expected reward given the history depend on the history only
through `s` and the action (then `delay_lab`'s POMDP is an MDP on `s`); (B2)
every `(s, a)` reachable by an optimal policy is visited infinitely often as the
number of episodes grows; (B3) rewards have finite variance. Then the estimated
`Q` converges almost surely to `Q*` on those pairs, and the greedy policy is
optimal once the estimation error is below half the smallest nonzero action gap.

*Proof.* By the strong law of large numbers `P̂(s'|s,a) → P(s'|s,a)` and every
group mean converges. Take a cell whose true mean differs from its
prediction's limit by `d ≠ 0`: its z-statistic grows like `|d| √n / σ` and
eventually exceeds `z`, after which the cell keeps its own (consistent) mean. A
cell with `d = 0` takes either the prediction or its own mean, both of which
converge to the true mean. The level predictions are themselves cell means of
coarser groups, so by induction over the levels every `r̂(c)` converges. The
backward pass is a finite composition of continuous functions of the estimates
over an acyclic graph, hence `Q̂ → Q*`. ∎

**Bias.** Three sources, each with the condition under which it changes the
greedy decision:

1. *Pooling at finite n.* A true effect `d` with `|d| ≤ z σ_g / √n_g` is
   replaced by its prediction. If the payoff difference between options is
   pooled away, all options get equal values and the tie-break decides. The
   decision is therefore resolved only once the payoff cell has
   `n ≥ (z σ_g / Δ)²` samples, where `σ_g` includes any distractor noise at the
   payoff step. A payoff split into `P` payments of `Δ/P` raises this to
   `n ≥ (z σ_g P / Δ)²` per payment cell, unless the payments are detected
   jointly (they are not; each is a separate cell).
2. *Insufficient memory.* If (B1) fails, the model is that of an aliased
   process and the backward pass computes values of the Markov approximation.
   The decision changes when histories that share an information state need
   different actions: more than 8 events before the cue matters, or relevant
   information that never changes the symbol.
3. *Exploration.* Optimism covers event states only. A path that requires a
   specific, rarely repeated action at ordinary steps may never be visited, and
   then (B2) fails.

### 2.4 Interaction with memory

What the credit rule needs from the memory: (M1) the cue and the decision are
events (they change the symbol or happen at the first step); (M2) they are
among the first 8 events; (M3) the number of distinct event sequences leading to
the payoff is small enough that the memory chain from the cue to the payoff has
at least `n_min` samples per node and enough to pass the z-tests.

- *A memory failure that looks like a credit failure.* If irrelevant actions are
  taken at event states (for example a blank phase whose symbol changes once, at
  which any of `A` actions is taken), each action creates a trie branch, and the
  payoff data for each cue splits across up to `A^j` memory chains. The
  ancestor back-off recovers some of this, but each level must pass its own
  test. The decision's value gap is then not detected, so the agent acts at
  chance at the decision: the symptom (gap 0, correct memory of the cue
  available in principle) is that of a credit failure, while the cause is the
  memory's representation. The credit twin keeps the same fragmentation and also
  fails, which the twin test labels "both".
- *A credit failure that looks like a memory failure.* With a split or very
  noisy payoff, the payoff cells are pooled away (bias 1 above); the agent then
  ties at the decision exactly as if it had forgotten the cue. The memory twin
  (payoff at once, one cell) succeeds, so the twin test labels it "credit".
- *Neither.* The event memory recalls a cue after any number of steps as long
  as (M1)–(M2) hold, so memory length itself (up to 3,000 steps here) is not a
  failure mode; long corridors do not add events.

### 2.5 How the implementation differs from the analysis

The analysis assumes Gaussian noise with known variance (the implementation
estimates it, shrinks toward the parent's variance, never goes below it, and
treats zero-variance groups as deterministic), a deterministic path length (the
jittered and split variants violate this; `τ` then splits the payoff cells by
delay), a single test per cell (the implementation runs up to 7 levels, so the
union bound over levels and cells grows accordingly), and no exploration
(Theorem 2 assumes (B2) rather than proving it).

## 3. Experiments

All runs: standard budget (3,000 episodes, 64 copies), evaluation on 1,000
episodes, CPU, one core and one thread per numerical library. Commands are in
`experiments/README.md`; raw records are in `experiments/out/`, and
`report/results.json` holds all of them. Normalized returns are computed from the
expected return of each evaluation episode (noise removed), as `delay_lab`
reports it. The 95% half-widths in `report/tables.md` are per-run evaluation
intervals. Three training seeds per instance are too few for intervals over
seeds; I report the min and max instead.

### 3.1 Success map

![success map](figures/success_map.png)

![return against credit length](figures/return_vs_credit.png)

The full table with memory and credit lengths, median and range of the
normalized return, decision accuracy, value gap, training time, and failure
labels is `report/tables.md`. Highlights (median over 3 seeds; min in brackets
where a seed failed):

| Family | Instances | Result |
| --- | --- | --- |
| passive T-maze | L = 10, 100, 500, 1,500 | all 1.0 |
| active T-maze (shaped) | L = 10, 100, 500, 1,500 | all 1.0 |
| active T-maze, no shaping | L = 250 | 0.020: fails on all seeds |
| delayed T-maze, marked, σ 1 | c = 100, 500, 1,000, 2,000 | all 1.0 (c = 500: one seed −2.02) |
| delayed T-maze, unmarked, σ 0.5 | (m, c) = (250, 100), (250, 500), (250, 2,000), (1,000, 1,000), (1,000, 2,000) | all medians 1.0; one seed fails at (250, 100), (250, 500), and (1,000, 1,000) |
| key-to-door, scale 1 | D = 98 to 1,998, inventory shown or not; D = 498 at scale 2 | all 1.0 |
| causal switch, σ 1 | 4 switches, D = 99, 999, 1,999; jitter 500–1,000 and 1,000–1,999 | all 1.0 |
| causal switch, 8 switches, σ 2 | D = 1,999 | 1.0 |
| causal switch, 4 payments | D = 1,999 | 1.0 (one seed −0.33) |

Degradation with delay, noise, aliasing, and jitter: within the ranges tested,
the median does not degrade with delay or noise. Failures are isolated seeds,
spread over c = 100 to 1,000, not concentrated at the longest delays. The value
gap at the decision is where noise shows: it is 0.96–1.0 with 4 switches at σ 1
but 0.40 with 8 switches at σ 2, and 0.52–0.62 for the unmarked T-maze with
long memory, against an exact gap of 1.0. The decisions are still correct, but
the values are shrunk toward the pooled prediction. Training time grows roughly
linearly with episode length (key-to-door: 1 s at D = 98, 17 s at D = 1,998;
unmarked T-maze: 71 s at m = 1,000, c = 2,000).

### 3.2 Value estimates against exact values

On the passive and active T-mazes and the key-to-door instances, the agent's
value gap at the decision equals the exact gap (1.00 against 1.00) on every seed.
On noisy instances it is lower (above). Normalized return against episodes was
not recorded; the agent rebuilds its model on a fixed schedule, and I did not
log intermediate evaluations.

### 3.3 Ablations (2 seeds each; with two seeds the median is the mean)

![ablations](figures/ablations.png)

| Variant | active T-maze L100 | marked T-maze c500 σ1 | key-door D498 | switch D999 |
| --- | --- | --- | --- | --- |
| full | 1.00 | −0.51 (1.00, −2.02) | 1.00 | 1.00 |
| no optimism | 0.02 | 1.00 | 1.00 | 1.00 |
| no pooling | 1.00 | −0.50 | 0.00 | −0.33 |
| one event | −1.07 | −2.98 | 1.00 | 1.00 |

- **Pooling is the credit mechanism.** Without it, the agent fails key-to-door at
  D = 498 and the switch at D = 999, where the delay carries distractor noise.
  This matches Theorem 1.
- **Optimism is what solves the active T-maze**: without it the agent never
  learns to step back to the cue (0.02). It is not needed where the decision
  is at the first step.
- **Memory beyond the first event** is needed when the cue and the decision are
  different events (T-mazes). Key-to-door and the switch need only the first
  event, so `one_event` solves them.
- The `full` result on the marked T-maze at c = 500 includes seed 1, which fails
  (−2.02) in the full variant and is solved without optimism. Optimism is not
  free.

### 3.4 Reference agents

I ran `ddqn_lstm` and `ppo_gae` once (seed 0) on the CPU with the standard budget
and no time limit:

| Agent | passive L10 | passive L50 | active L10 | active L50 |
| --- | --- | --- | --- | --- |
| `ddqn_lstm` | 1.00 | 0.02 | 0.02 | −0.02 |
| `ppo_gae` | −1.18 | −1.04 | −1.80 | −1.16 |
| `delay_agent` | 1.00 | — | 1.00 | — |

`ddqn_lstm` solves the passive T-maze at L = 10 and fails the active one, which is
the start of the pattern Ni et al. report. It also fails the passive T-maze at
L = 50, which they report as solved; at the default configuration, without tuning,
on the CPU, that comparison is not fair to the references. `ppo_gae` fails
everything, with negative values from the shaping penalty. I did not tune the
references or run `ddqn_gpt`, `retrace`, or `rbis`. These results do not
support a claim that the agent "beats every reference at its tuned best". They
only show it solves instances that the untuned references fail.

### 3.5 Cost

Training time per run (median over seeds) ranges from under 1 s to 74 s on one
core; the limit is 1.4 to 13.6 minutes. The largest process resident memory I saw
was about 2.1 GB (the unmarked T-maze at m = 1,000, c = 2,000). `Policy.step` takes about 0.2 ms for
256 copies. The `peak_rss_mb` field in the records is the maximum over the whole
experiment process, not per run. No GPU is used.

## 4. Failure diagnosis

For each run below 0.9 the experiment script trains the memory twin and the
credit twin with the same seed and labels the failure (`failure` in
`results.json`): `credit` if only the memory twin is solved, `memory` if only the
credit twin is, `both` otherwise. Both twins solved while the instance fails is
labeled `both` too; I describe these as interaction failures below.

| Instance | Seeds failing | Memory twin | Credit twin | Label | Reading |
| --- | --- | --- | --- | --- | --- |
| active T-maze L250, no shaping | 3 of 3 | 1.0 | ~0.02 | credit | Without shaping, stepping back to the cue earns nothing until the turn 252 steps later. With the cue shown at every step (credit twin) it still fails, so the cause is exploration and credit, not recall. Optimism covers event states, and the step back is an ordinary step. |
| marked T-maze c500 σ1 | 1 of 3 | 1.0 | −2.02 | credit | The seed failing in the full and credit twin, with NR −2.02, means the agent wanders on the arm and pays the shaping penalty. The payoff difference was pooled away for that seed (bias 1 of section 2.3). |
| split payoff, 4 payments | 1 of 3 | 1.0 | −0.33 | credit | NR −0.33 = always a non-causal switch. Each payment is 0.25 against σ = 1 at its step, so each payment cell needs about (4.5 · 4)² ≈ 324 samples to pass its test (section 2.3). One seed did not reach that. |
| unmarked T-maze (250, 500) | 1 of 3 | −0.03 | 1.0 | memory | The memory twin fails too, so the cue-to-turn chain was not resolved on that seed: memory fragmentation (section 2.4). |
| unmarked T-maze (250, 100) and (1,000, 1,000) | 1 of 3 each | 1.0 | 1.0 | both (interaction) | Both twins pass. The failure needs cue memory and the delayed payoff together. The joint cells (cue × arm × time) have fewer samples than either twin's. |

The failures do not grow with delay: there is none at c = 2,000. They are
seed-level failures of the z-gated pooling when a needed cell is near its
detection threshold, plus one systematic failure (no shaping), which comes from
exploration.

Where my diagnosis may be wrong: twin runs use one seed per failure. The labels
of the interaction cases rest on the twins passing, which they did, but I did not
run cue-swap tests.

## 5. Limitations

- **The method is tabular.** It relies on observations being exact encodings of
  finitely many symbols. Any observation noise, continuous features, or a large
  symbol set would break the hashing and the counts. On such tasks the agent would
  need a learned discretization, and none of the guarantees above would apply.
- **Event memory is hand-designed.** "An event is a symbol change" fits every
  family here. It fails when the relevant information arrives without a change,
  or when more than 8 changes precede the decision. Irrelevant actions at event
  states fragment the memory (section 2.4).
- **Split payoffs.** Each payment is a separate reward cell tested against the
  noise at its own step, so splitting the payoff raises the samples needed by
  the square of the number of payments (section 2.3). One of three seeds fails
  the 4-payment switch.
- **References.** I did not tune or map the reference agents. `ddqn_lstm` and
  `ppo_gae` ran once each, untuned, on the CPU, on four small T-mazes (section
  3.4). The passive/active contrast is reproduced only at L = 10, and any
  comparison with the references rests on that and on Ni et al.'s published
  results, not on a tuned comparison.
- **Exploration.** Optimism covers event states only, so the active T-maze
  without shaping fails (section 4).
- **Compute.** All runs were on one CPU core. The agent never uses the GPU, so
  the GPU limits do not bind it. Its time is mostly model rebuilds, and they
  grow with the number of distinct information states.
- **Seeds.** Three seeds per instance give a median, but the 95% intervals in the
  tables are per-run evaluation intervals, not intervals over training seeds.

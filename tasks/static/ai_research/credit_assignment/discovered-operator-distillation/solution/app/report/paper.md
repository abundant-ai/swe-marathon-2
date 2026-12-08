# A meta-learned trace that ignores the ratio, and what it takes to make it safe

## Summary

I meta-learned a per-step trace coefficient for off-policy multi-step returns with evolution strategies on the
small end of the five training families, using one CPU core. The learned trace is close to 1 almost everywhere,
including on actions the target policy never takes. On a held-out validation pool it learns faster than
Retrace(1), but no faster than Q(0.9) or its own initialization within the noise, and it is unsafe: it expands
sup-norm distances by up to about 2× on 2–3 layer MDPs. A 45-node closed form reproduces the trace with R² =
0.992. Truncating that trace at π/μ gives an operator with fixed point Q^π and modulus at most γ for every
evaluation instance in the brief's range. In control it is not a contraction, because greedy policies jump at
ties. I prove the one-sided bound T Q − Q* ≤ γ ‖Q − Q*‖ and show that the other side fails, for Retrace(1) too.

Priority items completed: 1 (pipeline), 4 (distillation), 5 (safety in evaluation). Partly: 2 and 3 (the learned
rule beats tuned Q(λ) on most training families but the best tuned reference on only one of seven instances, and
transfers worse than the references to both held-out families; see Experiments), 6 (control: a one-sided bound
and counterexamples, no convergence proof for the stochastic learner).

## Method

**Rule family.** Every rule here computes the return recurrence

G_t = r_t + g_t (v_{t+1} + c_{t+1} (G_{t+1} − q_{t+1})),  G_{T−1} = r_{T−1} + g_{T−1} v_T,

with unit weights, where v_T is the bootstrap value after the last transition (0 if terminal). Only the trace
coefficient c_t = c(π_t, μ_t) differs between rules; π_t and μ_t are the target and behavior probabilities of the
taken action. Retrace(λ) is c = λ min(1, π/μ), Tree-backup is c = λπ, Q(λ) is c = λ.

**Learned rule.** c_θ = 1.5 σ(f_θ(π, μ, clip(log(π/μ), −6, 6)/3)), f_θ a 3-32-32-1 tanh MLP with 1,217 parameters
(`rule_discovery/model.py`). The network sees no rewards, no Q values and no discount (see Theorem 1 and its
remark for why the discount is excluded).

**Meta-training.** Antithetic evolution strategies (`rule_discovery/meta_train.py`): 8 perturbation pairs per
generation with σ = 0.05, centered ranks, Adam with step 0.02, 40 generations. The training pool has 40 instances
drawn from the small end of the five families (corridors and chains of 10–60 states, sparse random MDPs of 20–100
states, γ ∈ {0.95, 0.99, 0.999}, ε ∈ [0.1, 0.6], favor ∈ [0.3, 0.7]). Each generation scores every perturbed
network on 6 pool instances with one shared sampler seed and 40,000 environment steps per lifetime. The fitness
is the negative mean of log((A + 0.001)/(A_ret + 0.001)), where A is the error area and A_ret the area of
Retrace(0.9) on the same instance and seed. Total compute: 776 s on one CPU core, about 4 × 10^7 environment
steps. No GPU was used.

**Distillation.** The learned part of the rule is the function c_θ(π, μ), so I distilled that function. I fitted
eight closed forms by least squares on 20,000 (π, μ) pairs drawn as they occur under ε-soft behavior
(`rule_discovery/distill.py`) and kept the best:

c_F(π, μ) = clip(0.87139 + 0.15497 π + 0.08633 μ − 0.02004 clip(log(π/μ), −6, 6) − 0.06893 π μ, 0, 1.5).

**Operators.** The faithful operator is the recurrence with c_F (45 nodes, 10 constants). The safe operator uses

c_S = max(0, min(c_F, π/μ))

(51 nodes, 11 constants). Over π ∈ [0, 1] and μ ∈ [0.005, 1], c_F ranges over [0.827, 1.078]. Hence
c_S ≥ 0.827 min(1, π/μ) everywhere, and c_S > min(1, π/μ) wherever c_F > 1 and π/μ > 1.

## What the learned rule computes

- **Trace.** c_θ stays within [0.81, 1.04]. It is a long trace that barely depends on the ratio. At π = 0 it is
  about 1.0, so it does not cut traces after off-policy actions. The largest variation is in π: near-greedy
  actions get slightly longer traces than actions with π ≈ 0.3.
- **Correction.** There is no importance correction. The only off-policy correction is the expected bootstrap
  v_{t+1} − c_{t+1} q_{t+1}, as in Q(λ) and Retrace.
- **Bootstrap.** v (the π-expectation of Q) at every step and at the end; the learned part never touches it.
- The closed form needs the log ratio. Without it the best fit has R² = 0.68 (a quadratic in π and μ). Forms built
  on min(1, π/μ) fit badly (R² ≤ 0.01). The log-ratio term, clipped at −6, is what raises the trace for π = 0.
- Gap between faithful and learned: the largest pointwise trace difference over the grid above is 0.108, at
  extreme ratios that are rare under ε-soft behavior.

## Theory

Notation. An episode starts at (x_0, a_0) = (x, a) and follows μ. T is the number of transitions until
termination; episodes have at most H steps (H ≤ 1,500 in the brief), and a cut episode bootstraps with v.
F_t = σ(x_0, a_0, …, x_t, a_t). For a table Q, V_Q(x) = Σ_b π(b|x) Q(x, b), V_Q(terminal) = 0, and
δ_t = r_t + g_t V_Q(x_{t+1}) − Q(x_t, a_t). Write C_0 = 1 and C_t = Π_{s=1}^{t} c_s.

**Lemma 1 (expansion of the target).** For every Q,
G_0 − Q(x_0, a_0) = Σ_{t=0}^{T−1} γ^t C_t δ_t.

*Proof.* From the recurrence, G_t − q_t = δ_t + g_t c_{t+1} (G_{t+1} − q_{t+1}) for t < T − 1 and
G_{T−1} − q_{T−1} = δ_{T−1}. Before the last transition no transition has terminated, so g_t = γ for t < T − 1.
Unrolling from t = 0 gives the sum. ∎

Since w ≡ 1, E[w_0] = 1 > 0 and (T_R Q)(x, a) = Q(x, a) + E[Σ_{t<T} γ^t C_t δ_t].

**Theorem 1 (fixed point).** Let c be any finite function of (π_t, μ_t). For every finite episodic MDP, every
target policy π, every behavior μ, and every γ < 1, T_R Q^π = Q^π. This covers the learned rule, the faithful
operator and the safe operator, and in particular the whole claimed evaluation region.

*Proof.* C_t depends on (π_s, μ_s) for s ≤ t, so it is F_t-measurable, and so is the event {t < T}. With
Q = Q^π, E[δ_t | F_t] = Σ_{x'} P(x' | x_t, a_t) (r(x_t, a_t, x') + γ V^π(x')) − Q^π(x_t, a_t) = 0 by the Bellman
equation, where a terminal x' has V^π = 0, and the same holds at a cut step because the cut step bootstraps with
γ V^π. The sum has at most H terms, each integrable (|C_t| ≤ 1.5^H and rewards have finite mean), so
E[Σ_t γ^t C_t δ_t] = Σ_t γ^t E[C_t 1{t < T} E[δ_t | F_t]] = 0. ∎

*Remark (why the discount is not a feature).* The step input g_t is 0 exactly when transition t terminates, so
it depends on x_{t+1}. A trace c_t that reads g_t makes C_t depend on x_{t+1}, C_t is no longer F_t-measurable,
and E[C_t δ_t] ≠ 0 in general when termination is random. My first learned trace read log(1 − g), and its
distillation had a −0.005 log(1 − g) term; that operator is biased on MDPs with stochastic termination. I
removed the discount from the features (PROGRESS.md, step 2).

**Theorem 2 (contraction).** If 0 ≤ c(π, μ) ≤ π/μ for every taken action, then in evaluation mode
‖T_R Q − T_R Q′‖_∞ ≤ η ‖Q − Q′‖_∞ with η = max_{x,a} η(x, a) ≤ γ, where
η(x, a) = E[Σ_{t=1}^{T−1} γ^t (C_{t−1} − C_t)]. The safe operator satisfies the condition, so its modulus is at
most γ, which is the claimed `g_max`.

*Proof.* T_R is affine in Q, so with Δ = Q − Q′, Lemma 1 gives
(T_R Q − T_R Q′)(x, a) = Δ(x_0, a_0) + E[Σ_{t<T} γ^t C_t (g_t V_Δ(x_{t+1}) − Δ(x_t, a_t))].
The term −Δ(x_0, a_0) at t = 0 cancels the first term. Regrouping the bootstrap at step t − 1 with the
correction at step t:
(T_R Q − T_R Q′)(x, a) = E[Σ_{t=1}^{T−1} γ^t C_{t−1} (V_Δ(x_t) − c_t Δ(x_t, a_t))],
where V_Δ(x_T) = 0 at termination removes the last bootstrap. Condition on F_{t−1} and x_t: a_t ∼ μ(·|x_t), so
E[V_Δ(x_t) − c_t Δ(x_t, a_t) | F_{t−1}, x_t] = Σ_b α_b Δ(x_t, b), α_b = π(b|x_t) − μ(b|x_t) c(π(b|x_t), μ(b|x_t)).
The condition c ≤ π/μ gives α_b ≥ 0, and Σ_b α_b = 1 − E[c_t | F_{t−1}, x_t]. So the linear part of T_R has
nonnegative coefficients whose sum in row (x, a) is E[Σ_{t=1}^{T−1} γ^t C_{t−1} (1 − c_t)] = η(x, a). By
summation by parts,
η(x, a) = γ − E[Σ_{t=1}^{T−2} (γ^t − γ^{t+1}) C_t + γ^{T−1} C_{T−1}] ≤ γ,
because C_t ≥ 0 and γ^t ≥ γ^{t+1}. ∎

The bound does not need a lower bound on μ or an upper bound on π/μ, so the claim region is the whole
evaluation range: γ ≤ 0.999, `min_behavior_prob` 0, `max_ratio` null, `reward_bound` 10.

**Theorem 3 (convergence of the learner).** Assume (i) each state-action pair is visited at most once per
episode (for example, the MDP is acyclic, or time is part of the state), (ii) episodes have at most H steps and
rewards have bounded variance, and (iii) μ(a|x) > 0 for every action at every state reachable under μ. Then the
fixed learner with the safe operator converges almost surely to Q^π on every pair reachable under μ.

*Proof.* Fix a batch k and a pair (x, a). By (i) each episode contributes at most one target for (x, a), and by
the Markov property the episode's suffix after the visit has the law of a fresh episode started at (x, a),
independently of whether and when the visit happened. So, conditioned on the past and on the set of episodes
that visit (x, a), the batch mean Ĝ_k(x, a) is an average of i.i.d. variables with mean (T_R Q_k)(x, a). Write
the update as Q_{k+1}(x, a) = Q_k(x, a) + α (T_R Q_k(x, a) − Q_k(x, a) + ε_k(x, a)), with
α = (1 + n_k(x, a))^{−0.6} when (x, a) is visited and 0 otherwise, so E[ε_k | past, visit] = 0. By (ii),
|C_t| ≤ 1.08^H, and G is affine in Q with bounded coefficients, so E[ε_k² | past] ≤ K (1 + ‖Q_k‖²_∞). By (iii)
every reachable pair is visited in infinitely many batches with probability one, so Σ α = ∞ and Σ α² < ∞ (the
exponent 0.6 lies in (0.5, 1]). T_R is a γ-contraction in the sup norm on reachable pairs (Theorem 2; Q values at
unreachable pairs never enter a reachable target). These are the conditions of the asynchronous
stochastic-approximation theorem of Tsitsiklis (1994, Theorem 3), which gives Q_k → Q^π with probability one. ∎

Without (i) the learner averages every visit of a pair in a batch. The number of visits then depends on the
suffix of the first visit, the batch mean is a biased estimate of T_R Q, and the learner's limit can differ from
Q^π. I did not measure the size of this bias. It applies equally to the reference rules.

**Theorem 4 (credit assignment).** Let c and c′ both satisfy 0 ≤ c ≤ c′ ≤ π/μ pointwise. Then
η_{c′}(x, a) ≤ η_c(x, a) for every pair: the longer admissible trace contracts at least as fast. In particular
η_S(x, a) ≤ η_{Retrace(λ)}(x, a) for every λ ≤ 0.827, and η_S(x, a) ≤ η_{Retrace(1)}(x, a) for every pair whose
episodes only take actions with c_F ≥ 1 or π/μ ≤ c_F.

*Proof.* By the formula in Theorem 2, η(x, a) = γ − E[Σ_{t=1}^{T−2} (γ^t − γ^{t+1}) C_t + γ^{T−1} C_{T−1}], and each
C_t = Π c_s is nondecreasing in every c_s when c_s ≥ 0. For the comparison, c_S = min(c_F, π/μ) ≥
min(0.827, π/μ) ≥ λ min(1, π/μ) for λ ≤ 0.827. If c_F ≥ 1 then min(c_F, π/μ) ≥ min(1, π/μ), and if
π/μ ≤ c_F then c_S = π/μ ≥ min(1, π/μ); in both cases c_S dominates the Retrace(1) trace. ∎

Interpretation. Iterating the expected operator, ‖T^k Q − Q^π‖ ≤ η^k ‖Q − Q^π‖, so η is the per-iteration factor by
which errors shrink. When traces are long, the error a delay of D steps introduces is cut by about
γ^D Π c instead of being passed back one step per iteration. The theorem is about the expected operator.
It says nothing about the variance of the targets, which grows with the trace length. The experiments measure
the net effect.

**Theorem 5 (control).** Let π = greedy(Q) with ties split evenly and μ = (1 − ε) π + ε b with ε > 0.

(a) The safe operator is not a sup-norm contraction in control: there are tables Q, Q′ with
‖T_R Q − T_R Q′‖_∞ > ‖Q − Q′‖_∞, and the ratio is unbounded as Q′ → Q across a greedy tie.

(b) For every table Q and every pair, (T_R Q − Q*)(x, a) ≤ η(x, a) ‖Q − Q*‖_∞ ≤ γ ‖Q − Q*‖_∞, where η is the
row sum of Theorem 2 under the policies that Q induces. The other side has no such bound: there are tables with
(Q* − T_R Q)(x, a) > γ ‖Q − Q*‖_∞, for Retrace(1) as well.

*Proof of (a).* The counterexamples in `safety/counterexamples.json` with rule `safe` and mode `control` are
exact instances with ratios between 26 and 51. In general, if x has two tied greedy actions, raising one of them
by h changes π(·|x) from (1/2, 1/2) to (1, 0) and μ accordingly. The bootstrap V_Q(x) and the trace c_S at every
visit of x jump by amounts that do not vanish as h → 0, while ‖Q − Q′‖ = h. Table 3 measures ratios near 690 at
h = 10⁻³.

*Proof of (b).* Let π = greedy(Q), μ the matching ε-soft policy, Δ = Q − Q*, and π* any greedy policy of Q*. The
rewards satisfy E[r_t | F_t] = Q*(x_t, a_t) − γ E[V*(x_{t+1}) | F_t] with V* = π*Q* (0 at termination). Put this
into Lemma 1 and regroup as in the proof of Theorem 2:
(T_R Q − Q*)(x, a) = E[Σ_{t=1}^{T−1} γ^t C_{t−1} (V_Q(x_t) − V*(x_t) − c_t Δ(x_t, a_t))].
Since Q* is maximized by π*, V*(x) ≥ Σ_b π(b|x) Q*(x, b), so V_Q(x) − V*(x) ≤ Σ_b π(b|x) Δ(x, b). Conditioning on
x_t as before gives
E[V_Q(x_t) − V*(x_t) − c_t Δ(x_t, a_t) | F_{t−1}, x_t] ≤ Σ_b α_b Δ(x_t, b) ≤ (1 − E[c_t | F_{t−1}, x_t]) ‖Δ‖_∞,
using α_b = π(b) − μ(b) c(b) ≥ 0 from c_S ≤ π/μ. Summing as in Theorem 2 gives η(x, a) ‖Δ‖_∞ ≤ γ ‖Δ‖_∞.
For the other side the same steps give only V_Q − V* ≥ Σ_b π*(b) Δ(b), and the coefficients π*(b) − μ(b) c(b)
are negative on actions that are greedy for Q but not for Q*, so the row bound is 1 + E[c] instead of 1 − E[c].
Table 3 shows the lower side exceeding γ by up to 0.13 for the safe operator on random tables near Q*. On a
larger probe (40 instances, 20 tables each, `experiments/safety_table.py` settings with seed 1) Retrace(1)
exceeds it by up to 0.49 as well, so this is not specific to the learned trace. ∎

An earlier draft of this section claimed the two-sided bound ‖T_R Q − Q*‖_∞ ≤ γ ‖Q − Q*‖_∞ as a sketch. The
measurement above refutes it, so I replaced it with the one-sided statement. Munos et al. (2016, Theorem 2)
prove convergence in control under further assumptions, including targets that become increasingly greedy and
a pessimistic initialization, which together keep the lower side under control. I did not check whether their
argument carries over to c_S, whose trace exceeds 1 on greedy actions.

What remains open: convergence of the stochastic learner in control. Theorem 3 needs a fixed contraction, and (a)
rules that out. By (b), one exact application leaves an error above Q* of at most γ times the current error,
but nothing I proved bounds the error below Q* the same way, and the learner applies T_R through noisy batch means with
greedy policies that switch. I have no proof that either converges to Q*.

**Unsafety of the learned rule and the faithful operator.** Both satisfy Theorem 1, so neither is biased: every
fixed-point residual I measured is at rounding level. Both violate c ≤ π/μ: for an action with π = 0 their
traces are about 1. The row sum of Theorem 2 then contains negative α_b = −μ(b) c(b) terms, the coefficients'
absolute sum can exceed 1, and the operators expand distances. The counterexamples with rule `learned` and
`faithful` are exact expansion cases on 4–6 state acyclic MDPs with deterministic targets and ε ∈ [0.3, 0.6],
with distance ratios up to about 2. Expansion needs off-policy actions with π = 0 and a long remaining horizon.
With π > 0 on every action and c ≤ π/μ (for instance near-on-policy behavior) the same proof applies.

## Experiments

Every number below comes from a command in `experiments/README.md`, run on one CPU core. Lower areas are better.
Standard errors are over seeds (Table 2) or instances (Table 1).

**Table 1: meta-training compute and validation** (`experiments/meta_compute.py`). Mean log area ratio to
Retrace(0.9) on 16 validation instances that meta-training never used (same distribution as the training pool,
60,000 steps, seed 7). The paired column is the mean over instances of (rule − submitted rule).

| Rule | Mean log ratio | Paired difference to the submitted rule |
| --- | --- | --- |
| initial network (0 generations) | −0.200 ± 0.070 | +0.053 ± 0.054 |
| 5 generations | −0.168 ± 0.135 | +0.085 ± 0.052 |
| 15 generations | −0.231 ± 0.095 | +0.022 ± 0.032 |
| 40 generations (submitted, 776 s) | −0.254 ± 0.114 | 0 |
| Q(0.9) | −0.213 ± 0.078 | +0.040 ± 0.047 |
| Retrace(1) | −0.050 ± 0.115 | +0.204 ± 0.101 |

More meta-training helped little. The initial network already outputs a trace between 0.83 and 0.96 (median
0.89) over π ∈ [0, 1], μ ∈ [0.005, 1], close to Q(0.9). Forty generations widened it to [0.81, 1.04] (median
0.96), and the validation gain is smaller than the noise of this pool. The validation loss in
the meta-training log is not monotone (−0.28 after generation 0, −0.45 at the end, with values between).

**Table 2: transfer to larger instances** (`experiments/compare.py`, 500,000 steps, 3 seeds). The five training
families at sizes well beyond the meta-training pool, and two families I built that the rule never saw
(`experiments/heldout.py`): a slow chain with a sparse reward at the end and a depth-8 tree with noisy rewards.
Each reference is tuned over the grid in `compare.py` on seed 0 and then run on all three seeds; the best
reference is the one with the lowest three-seed mean, which favors the references slightly.

| Instance | Learned | Faithful | Safe | Best tuned reference | Tuned Q(λ) |
| --- | --- | --- | --- | --- | --- |
| key_door L=200 | 0.313 ± 0.099 | 0.305 ± 0.109 | 0.867 ± 0.002 | n-step, n=16: 0.318 | 0.530 |
| umbrella L=100, σ=0.3 | 0.227 ± 0.009 | 0.231 ± 0.010 | 0.229 ± 0.010 | Q(0.9): 0.171 | 0.171 |
| discount_chain 6×200 | 0.466 ± 0.024 | 0.453 ± 0.031 | 0.631 ± 0.003 | n-step, n=16: 0.156 | 0.481 |
| distractor_corridor L=200, 8 actions | 0.465 ± 0.013 | 0.440 ± 0.014 | 0.866 ± 0.003 | n-step, n=16: 0.299 | 0.545 |
| sparse_random 300 states | 0.459 ± 0.016 | 0.451 ± 0.016 | 0.816 ± 0.002 | RBIS(1): 0.609 | 0.619 |
| slow_chain (held out) | 0.395 ± 0.044 | 0.450 ± 0.047 | 0.476 ± 0.036 | RBIS(1): 0.184 | 0.212 |
| noisy_tree (held out) | 0.305 ± 0.003 | 0.307 ± 0.003 | 0.243 ± 0.003 | n-step, n=1: 0.185 | 0.199 |

![Mean area per instance for the three rules and the best tuned reference](figures/areas.svg)

What this shows:

- The learned rule beats every tuned reference on sparse_random (0.459 against 0.609) and ties the best on
  key_door. It beats tuned Q(λ) on four of five training families (on discount_chain only within noise). It loses clearly to tuned n-step returns on
  discount_chain and distractor_corridor, and to every reference on both families it never saw. On those two the
  best references bootstrap more (n = 1 on the noisy tree), so a trace pinned near 1 adds variance there.
- The faithful operator stays within 0.03 of the learned rule everywhere except slow_chain, where it is worse
  by 0.055.
- The safe operator pays for safety. Truncating at π/μ cuts the trace after every off-policy action, so on
  ε = 0.5 instances with long delays it learns about as slowly as Retrace (0.87 against Retrace's 0.86 on
  key_door). It is the best of the three rules only on the noisy tree, where short traces help.

**Table 3: exact safety measurements** (`experiments/safety_table.py`). Thirty random layered MDPs (3 layers of
2 states, 2–3 actions, random termination up to 0.3, γ ∈ [0.90, 0.996], ε ∈ [0.05, 0.6], 40% deterministic
targets); control columns on the first 10. "Modulus" is the exact sup-norm Lipschitz constant in evaluation.
"Tie ratio" is the largest ‖T Q − T Q′‖ / ‖Q − Q′‖ for tables 10⁻³ apart across a greedy tie. The last two
columns are the largest one-sided ratios max(T Q − Q*) / ‖Q − Q*‖ and max(Q* − T Q) / ‖Q − Q*‖ minus γ, over 20
random tables near Q* per instance.

| Rule | Max residual | Max modulus − γ | Modulus > 1 | Tie ratio | Above Q*, − γ | Below Q*, − γ |
| --- | --- | --- | --- | --- | --- | --- |
| learned | 4.4e−16 | +0.326 | 6 of 30 | 616 | −0.338 | +0.201 |
| faithful | 6.7e−16 | +0.334 | 6 of 30 | 620 | −0.365 | −0.263 |
| safe | 4.4e−16 | −0.380 | 0 of 30 | 690 | −0.553 | +0.127 |
| Retrace(1) | 4.4e−16 | −0.375 | 0 of 30 | 686 | −0.587 | −0.222 |
| Q(1) | 5.6e−16 | +0.365 | 6 of 30 | 604 | −0.298 | −0.194 |

Every rule is unbiased (Theorem 1). The safe operator and Retrace(1) contract with modulus below γ (Theorem 2);
the learned rule, the faithful operator and Q(1) expand distances on the same 6 instances (numbers 0, 6, 10,
14, 23 and 27 in `results/safety.json`). In control every rule
is discontinuous at ties, as Theorem 5(a) says. The "above" column is below 0 for every rule, as Theorem 5(b)
says for the safe operator. The "below" column is positive for the safe operator and the learned rule, which is
why 5(b) is one-sided.

The counterexamples in `rule_discovery/safety/counterexamples.json` come from `rule_discovery/search.py`: 10
expansion cases for the learned rule (ratios up to 2.05), 10 for the faithful operator (up to 1.87), and 5 control
cases for the safe operator (26–51).

## Limitations

- Scale. Meta-training used one CPU core for 13 minutes, a pool of 40 small instances and 40,000-step lifetimes.
  The brief's budget allows a GPU run several hundred times larger; I did not try one, so I cannot say whether
  more compute finds a rule that is better than tuned n-step returns.
- The learned rule's gain is narrow: it beats tuned Q(λ) on most training families but not the best tuned
  reference, and it transfers worse than the references to both held-out families.
- References in Table 2 were tuned on a coarse grid (19 points) and on the same instances they are scored on;
  the rules were not tuned per instance.
- The safety guarantee is for evaluation only. In control I prove a one-sided bound and nothing about the
  stochastic learner.
- Theorem 3 needs at most one visit per pair per episode. I did not measure the every-visit bias on MDPs with
  revisits.

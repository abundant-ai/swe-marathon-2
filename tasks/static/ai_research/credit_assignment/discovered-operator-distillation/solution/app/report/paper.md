# A meta-learned trace that ignores the ratio, and what it takes to make it safe

## Summary

I meta-learned a per-step trace coefficient for off-policy multi-step returns with evolution strategies on the
small end of the five training families, using one CPU core. The learned trace is close to 1 almost everywhere,
including on actions the target policy never takes. It learns slightly faster than a tuned Q(λ) and faster than
Retrace on the validation pool, and it is unsafe: it expands sup-norm distances by up to about 2× on 2–3 layer
MDPs. A 45-node closed form reproduces the trace with R² = 0.992. Truncating that trace at π/μ gives an operator
with fixed point Q^π and modulus γ for every evaluation instance in the brief's range. In control it is not a
contraction in the brief's sense, because greedy policies jump at ties; I prove the weaker Munos et al.
property and give counterexamples for the stronger one.

Priority items completed: 1 (pipeline), 4 (distillation), 5 (safety). Partly: 2 and 3 (the learned rule's gain over
tuned references is small and not uniform; see Experiments), 6 (control: a characterization, not a convergence
proof for the stochastic learner).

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

(b) For every table Q, ‖T_R Q − Q*‖_∞ ≤ γ ‖Q − Q*‖_∞ (the property behind Munos et al. 2016, Theorem 2, with
exactly greedy targets).

*Proof of (a).* The counterexamples in `safety/counterexamples.json` with rule `safe` and mode `control` are
exact instances with ratios between 26 and 51. In general, if x has two tied greedy actions, raising one of them
by h changes π(·|x) from (1/2, 1/2) to (1, 0) and μ accordingly. The bootstrap V_Q(x) and the trace c_S at every
visit of x jump by amounts that do not vanish as h → 0, while ‖Q − Q′‖ = h.

*Proof of (b), outline.* With π greedy in Q, the identity in the proof of Theorem 2 holds with Q′ = Q*, except
that V_{Q*} now uses π rather than π*: write V_Q − V_{Q*} = (π Q − π* Q*) and use π* Q* ≥ π Q* (optimality)
and π Q ≥ π* Q (greediness) to get π(Q − Q*) ≤ V_Q − V_{Q*} ≤ π*(Q − Q*). Combined with α_b ≥ 0 from
c_S ≤ π/μ this bounds each row by the same η(x, a) ≤ γ. Munos et al. give the full argument for increasingly
greedy sequences; I checked the inequality numerically (Experiments, Table 3) but did not write out every
step for this operator, so I count (b) as a sketch.

What remains open: convergence of the stochastic learner in control. Theorem 3 needs a fixed contraction, and (a)
rules that out. Exact iteration converges geometrically by (b), but the learner applies T_R through noisy batch
means with greedy policies that switch, and I have no proof that it converges to Q*.

**Unsafety of the learned rule and the faithful operator.** Both satisfy Theorem 1, so neither is biased: every
fixed-point residual I measured is at rounding level. Both violate c ≤ π/μ: for an action with π = 0 their
traces are about 1. The row sum of Theorem 2 then contains negative α_b = −μ(b) c(b) terms, the coefficients'
absolute sum can exceed 1, and the operators expand distances. The counterexamples with rule `learned` and
`faithful` are exact expansion cases on 4–6 state acyclic MDPs with deterministic targets and ε ∈ [0.3, 0.6],
with distance ratios up to about 2. Expansion needs off-policy actions with π = 0 and a long remaining horizon.
With π > 0 on every action and c ≤ π/μ (for instance near-on-policy behavior) the same proof applies.

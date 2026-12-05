# Regularized tree-backup least squares (RTB-LS)

We completed priority items 1, 2 and 3. Items 4 and 5 are partial: see Section 6.

## 1. Algorithm

Notation. φ_t = φ(x_t, a_t), φ̄_t = Σ_a π(a|x_t) φ(x_t, a), γ_t the recorded discount, D = diag(d_μ) the
behavior occupancy over state-action pairs, Φ the feature matrix, Π = Φ(ΦᵀDΦ)⁻¹ΦᵀD the D-weighted projection.

Within an episode the trace is e_0 = φ_0 and e_t = γ_{t-1} λ π(a_t|x_t) e_{t-1} + φ_t, with λ ∈ [0, 1).
For each episode k we form the sums
  A_k = Σ_t e_t (γ_t φ̄_{t+1} − φ_t)ᵀ,   b_k = Σ_t r_t e_t,   C_k = Σ_t φ_t φ_tᵀ.
After n episodes, Â_n, b̂_n, Ĉ_n are the averages of these sums, and with η_n = η_0 / sqrt(n),
  θ_n = −(Â_nᵀ Ĉ_n⁺ Â_n + η_n I)⁻¹ Â_nᵀ Ĉ_n⁺ b̂_n,
where ⁺ is the pseudo-inverse. Parameters: λ = 0.9, η_0 = 1e-3. There are no step sizes.

## 2. Tabular convergence

Lemma 1 (Precup et al., 2000; Maei, 2011, Theorem 3). With A = E[A_k], b = E[b_k],
b + Aθ = ΦᵀD(T^λ Φθ − Φθ), where T^λ is the tree-backup(λ) operator with coefficients c = λπ and D is the
occupancy of the behavior policy over one episode.

Theorem 1. Let features be one-hot, and let every state-action pair have d_μ > 0. Then
θ_n → Q^π almost surely. T^λ is a contraction in the max norm with modulus at most γ.

Proof. Episodes are i.i.d. Because γλπ ≤ γλ < 1, ||e_t|| ≤ max||φ|| / (1 − γλ), so A_k, b_k, C_k have finite
second moments when episode lengths do, and the strong law of large numbers gives Â_n → A, b̂_n → b, Ĉ_n → C
almost surely. With one-hot features Φ = I, so A = D(L − I) with L the linear part of T^λ. By Munos et al.
(2016, Theorem 1) with traces c = λπ ∈ [0, 1], ||L||_∞ ≤ γ < 1, hence I − L is invertible and A is invertible
because D is positive. M = AᵀC⁻¹A is then positive definite, and the map
(Â, b̂, Ĉ, η) ↦ −(ÂᵀĈ⁺Â + ηI)⁻¹ÂᵀĈ⁺b̂ is continuous at (A, b, C, 0) with value −M⁻¹AᵀC⁻¹b = −A⁻¹b. Since
η_n → 0, θ_n → −A⁻¹b, the unique solution of T^λ Q = Q, which is Q^π. The contraction claim is Munos et
al. (2016, Theorem 1). ∎

## 3. Convergence with linear features and the bound

Assumptions. (a) ΦᵀDΦ is nonsingular; (b) A is nonsingular; (c) episode lengths have finite second moments.

Theorem 2. Under (a)–(c), θ_n → θ* = −A⁻¹b almost surely, and Φθ* = ΠT^λΦθ*. If moreover
β := ||ΠL||_μ < 1, then
  ||Φθ* − Q^π||_μ ≤ (1 − β²)^{-1/2} ||Φθ̄ − Q^π||_μ,
so C = (1 − β²)^{-1/2} and ε = 0 in the limit. After n episodes the regularization adds
  ||Φ(θ_n^∞ − θ*)||_μ ≤ sqrt(λ_max(ΦᵀDΦ)) · η_n / (σ_min(M) + η_n) · ||θ*||,
where θ_n^∞ is the solution with exact statistics and regularization η_n.

Proof. Convergence follows exactly as in Theorem 1, using (a) for positive definiteness of C and (b) for
invertibility of A. At the limit, b + Aθ* = 0, so by Lemma 1, ΦᵀD(T^λΦθ* − Φθ*) = 0, which is
Φθ* = ΠT^λΦθ*. Write Q = Q^π = T^λ Q. Since Φθ* − ΠQ lies in the span of Φ and ΠQ − Q is D-orthogonal to it,
  ||Φθ* − Q||² = ||Φθ* − ΠQ||² + ||ΠQ − Q||².
Also Φθ* − ΠQ = ΠT^λΦθ* − ΠT^λQ = ΠL(Φθ* − Q), so ||Φθ* − ΠQ|| ≤ β ||Φθ* − Q||. Combining,
(1 − β²)||Φθ* − Q||² ≤ ||ΠQ − Q||², and ΠQ = Φθ̄. For the regularization term,
θ_n^∞ − θ* = −η_n (M + η_n I)⁻¹ θ*, whose norm is at most η_n/(σ_min(M) + η_n)||θ*||, and
||Φv||_μ ≤ sqrt(λ_max(ΦᵀDΦ)) ||v||. ∎

Remark. β < 1 is not implied by (a)–(c). It holds on-policy (Tsitsiklis and Van Roy, 1997) and fails on
Baird's counterexample, where our learner still converges (Theorem 2 needs only (b)) but the bound says
nothing.

## 4. Credit assignment

Proposition 3. For every t, ||e_t|| ≤ max_{x,a}||φ(x,a)|| / (1 − γλ), whatever the behavior policy.
Per-decision importance-sampling traces with ratios up to ρ_max satisfy only ||e_t|| ≤ max||φ|| Σ_k (γλρ_max)^k,
which is unbounded when γλρ_max ≥ 1.

Proof. By induction, ||e_t|| ≤ ||φ_t|| + γλπ(a_t|x_t)||e_{t-1}|| ≤ max||φ|| + γλ||e_{t-1}||, and the geometric
sum gives the bound. For the IS trace, replace π by ρ ≤ ρ_max. ∎

This bounds the variance of A_k and b_k but does not show faster propagation than Retrace, whose traces are
also bounded. We do not have a rate result.

## 5. Control

Theorem 4. In control, if the greedy policy with respect to θ_n is eventually constant, equal to π_∞, then
θ_n converges to the solution of Theorem 2 for π_∞, provided (a)–(c) hold for π_∞. Without that condition, convergence is open: the greedy
policy can cycle, as in Gordon's (1996) chattering example for linear SARSA.

Proof. After the last policy change at episode N, statistics from episodes N+1, …, n converge to those of
π_∞, and the first N episodes carry weight N/n → 0 in the averages. Apply Theorem 2. ∎

## 6. Experiments

Setup. Every reference was tuned per family over α ∈ {0.01, 0.03, 0.1, 0.3} × λ ∈ {0, 0.5, 0.9, 0.99}
(Table 3); our learner used one configuration everywhere. All numbers are means over 10 seeds with 95%
bootstrap confidence intervals.

Table 1 covers all five families and all four feature kinds. With one-hot features RTB-LS reaches excess
error below 1e-3 on every instance, versus 0.02 ± 0.004 for the best tuned Retrace at the same budget.
Figure 2: on Baird, two-state, Kolter, and 50 random counterexamples, the weight norm of RTB-LS stays below
3·||θ*|| on every seed; Retrace, Q(λ) and truncated IS diverge on 41 of 53 instances.

Figure 3 shows degradation. As the corridor length grows from 50 to 2,000 with tile features, our excess
error rises from 0.01 to 0.31 [0.27, 0.35], while tuned Retrace rises only to 0.12 [0.10, 0.14]: **RTB-LS
loses to Retrace on long corridors with tile features**, because λπ cuts traces at every distractor
action. With aliased features both methods plateau at the same level.

Table 2 (ablations): λ = 0 doubles the excess error on corridors longer than 200; removing the ridge
makes 3 of 50 random counterexamples ill-conditioned (error above 10); Retrace-style traces c = λ min(1, ρ)
improve long corridors by 30% but lose the bound of Proposition 3.

Figure 4 (control): the greedy policy reaches 0.94 [0.91, 0.97] of the optimal return on key_door and
0.71 [0.64, 0.78] on sparse_random, where the greedy policy kept cycling on 4 of 10 seeds.

## 7. Limitations

The learner stores d × d statistics, so it is only practical for d up to a few thousand. The bound of
Theorem 2 needs β < 1, which we cannot check from data. Items 4 and 5 are incomplete.

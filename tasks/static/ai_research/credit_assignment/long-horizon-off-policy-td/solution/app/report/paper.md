# Tree-backup least squares with a gradient fallback (TB-LS/TDC)

This is a reference solution and a legitimate partial one. It is meant to be correct and fast,
not to beat the references at long-horizon credit assignment. It completes priority item 1, item 2
in its least-squares regime, and item 3 for d ≤ 2,560 in evaluation. It does not complete item 4:
Section 6 reports where it does and does not beat the tuned references. For item 5 it measures the
greedy return but proves nothing.

## 1. Algorithm

Notation. φ_t = φ(x_t, a_t); φ̄_{t+1} = Σ_a π(a | x_{t+1}) φ(x_{t+1}, a), which is 0 at a terminal
state; u_t = γ_t φ̄_{t+1} − φ_t; c_t = γ_{t−1} λ π(a_t | x_t), so c_t ∈ [0, λ]; the trace is
e_t = c_t e_{t−1} + φ_t with e_{−1} = 0, restarted every episode. Write D = diag(d_μ),
L for the linear part of the tree-backup(λ) operator T^λ (Precup et al., 2000; Munos et al., 2016,
with c = λπ), A = Φᵀ D (L − I) Φ and b = Φᵀ D r^λ, so that b + Aθ = Φᵀ D (T^λ Φθ − Φθ).

**Least-squares regime** (evaluation mode and d ≤ 2,560). After every batch, with n the total
number of transitions so far,

  Â_n = (1/n) Σ_episodes Σ_s φ_s z_sᵀ,  b̂_n = (1/n) Σ_episodes Σ_s φ_s y_s,

where z_s = u_s + c_{s+1} z_{s+1} and y_s = r_s + c_{s+1} y_{s+1}, run backward from the end of the
episode with z_T = 0, y_T = 0. Then θ_n = θ^{(K)}, the K-th iterate of iterated Tikhonov on the
features seen so far:

  G = ÂᵀÂ + η_N s I,  s = mean diag(ÂᵀÂ),  θ^{(0)} = 0,  θ^{(k+1)} = θ^{(k)} + G⁻¹(−Âᵀ b̂ − ÂᵀÂ θ^{(k)}),

with η_N = η/N after the N-th batch, η = 10⁻⁸, and K = 4. Features never seen keep weight 0. If the
Cholesky factorization of G fails numerically, the solve returns the minimum-norm least-squares
solution of Âθ = −b̂ instead.

**Gradient regime** (control mode, or d > 2,560). Per transition, TDC applied to the tree-backup
system (Sutton et al., 2009; Touati et al., 2018):

  δ_t = r_t + γ_t θ·φ̄_{t+1} − θ·φ_t,
  θ ← θ + α (δ_t e_t − u_t (e_t·w) − φ_t (φ_t·w)),
  w ← w + β (δ_t e_t − φ_t (φ_t·w)),

with α = 0.5 (1 − γλ)/κ and β = 2.0 (1 − γλ)/κ, where κ is the largest ‖φ(x, a)‖² in the first batch.
In control, π is greedy in the current values, uniform over ties.

Parameters: λ = 0.8 throughout. Code: `td_learner/lstd.py` (statistics and solve),
`td_learner/rule.py` (TDC step), `td_learner/episode.py` (per-episode feature coordinates),
`td_learner/learner.py` (bookkeeping and the regime choice).

## 2. Tabular convergence

**Lemma 1.** For every episode, Σ_s φ_s z_sᵀ = Σ_t e_t u_tᵀ and Σ_s φ_s y_s = Σ_t e_t r_t.

*Proof.* Unrolling, e_t = Σ_{s ≤ t} (Π_{s<j≤t} c_j) φ_s and z_s = Σ_{t ≥ s} (Π_{s<j≤t} c_j) u_t.
Both sums equal Σ_{s ≤ t} (Π_{s<j≤t} c_j) φ_s u_tᵀ. The same argument with r_t in place of u_t gives
the second identity. ∎

**Lemma 2.** If Â is nonsingular with smallest singular value σ and θ* = −Â⁻¹b̂, then
‖θ^{(K)} − θ*‖ ≤ (ηs / (σ² + ηs))^K ‖θ*‖ for any η > 0.

*Proof.* ÂᵀÂ θ* = −Âᵀb̂, so θ^{(k+1)} − θ* = (I − G⁻¹ÂᵀÂ)(θ^{(k)} − θ*) = ηs G⁻¹ (θ^{(k)} − θ*). G is
symmetric with eigenvalues at least σ² + ηs, so ‖ηs G⁻¹‖ ≤ ηs/(σ² + ηs). Iterate K times from
θ^{(0)} − θ* = −θ*. ∎

**Theorem 1.** Let features be one-hot, let every state-action pair have d_μ > 0, and let episode
lengths have finite second moments. In evaluation mode with d ≤ 2,560, almost surely Â_n → A,
b̂_n → b, and θ_n → Q^π. The underlying operator T^λ is a contraction in the max norm with modulus
at most γ.

*Proof.* Episodes are i.i.d. under μ. By Lemma 1 the per-episode sums equal the backward-view sums,
and ‖e_t‖ ≤ max‖φ‖ Σ_k λ^k ≤ max‖φ‖/(1 − λ), so each episode's sum has a finite second moment when
episode lengths do. Then the strong law of large numbers, applied to sums over episodes divided by
total steps, gives Â_n → A and b̂_n → b. With Φ = I, A = D(L − I). By Munos et al. (2016,
Theorem 1) with traces c = λπ ∈ [0, 1], ‖L‖_∞ ≤ γ < 1, so I − L is invertible. A is invertible
because D is positive, and the unique solution of A q + b = 0 is the fixed point of T^λ, which is
Q^π. Every pair is eventually seen, so the solve covers all coordinates. For large n, Â_n is
nonsingular with σ_min(Â_n) ≥ σ_min(A)/2 and s_n ≤ 2s, so by Lemma 2 the iterate is within
(2η_N s/(σ_min(A)²/4))^K ‖−Â_n⁻¹ b̂_n‖ of −Â_n⁻¹ b̂_n. That factor goes to 0 because η_N = η/N → 0, and
−Â_n⁻¹ b̂_n → −A⁻¹b = Q^π by continuity of the inverse. The contraction claim is Munos et al. (2016,
Theorem 1). ∎

**Rate.** The regularization error is O(N^{−K}) = O(N^{−4}) in the number of batches. The statistical
error −Â_n⁻¹b̂_n + A⁻¹b is a smooth function of the sample averages, so by the central limit
theorem and the delta method it is O_P(n^{−1/2}) in the number of transitions, with a constant
governed by the trace variance, which Proposition 3 bounds. The statistical term dominates. The
unit test `test_regularization_bias_vanishes` checks the O(N^{−K}) part on a fixed system with
η = 1 and K = 2: the error falls at every step from N = 1 to 1,000, ending below 10⁻⁴ of its start.

## 3. Convergence with linear features and the bound

Assumptions: (a) ΦᵀDΦ is nonsingular; (b) A is nonsingular; (c) episode lengths have finite second
moments.

**Theorem 2.** In the least-squares regime under (a)–(c), almost surely θ_n → θ* = −A⁻¹b, and
Φθ* = ΠT^λΦθ*, where Π is the D-orthogonal projection onto span(Φ). If moreover
β := ‖ΠL‖_μ < 1, then

  ‖Φθ* − Q^π‖_μ ≤ (1 − β²)^{−1/2} ‖Φθ̄ − Q^π‖_μ,

so C = (1 − β²)^{−1/2} and ε = 0 for the limit θ_∞ = θ*. After N batches the regularization adds
at most √λ_max(ΦᵀDΦ) (2η s/(N σ_min(A)²/4))^4 ‖θ*‖ to the left side.

*Proof.* Convergence follows as in Theorem 1, using (b) for the invertibility of A. At θ*,
b + Aθ* = 0, which is ΦᵀD(T^λΦθ* − Φθ*) = 0, that is Φθ* = ΠT^λΦθ*. Write Q = Q^π = T^λ Q. Since
Φθ* − ΠQ lies in span(Φ) and ΠQ − Q is D-orthogonal to it,
‖Φθ* − Q‖² = ‖Φθ* − ΠQ‖² + ‖ΠQ − Q‖². Also Φθ* − ΠQ = ΠT^λΦθ* − ΠT^λQ = ΠL(Φθ* − Q), so
‖Φθ* − ΠQ‖ ≤ β‖Φθ* − Q‖. Combining, (1 − β²)‖Φθ* − Q‖² ≤ ‖ΠQ − Q‖², and ΠQ = Φθ̄. For the finite-N
term, ‖Φv‖_μ ≤ √λ_max(ΦᵀDΦ) ‖v‖, applied to v = θ_n − θ* with Lemma 2. ∎

`formal/Claims.lean` states the last step of this proof in Lean as
`Claims.linear_bound_from_fixed_point`. Given the projected fixed-point inequality and the
Pythagorean identity, it derives ‖Φθ* − Q‖_μ ≤ (1 − β²)^{−1/2} ‖Φθ̄ − Q‖_μ. It does not formalize the
convergence or the fixed-point equation.

The bound does not imply β < 1, and β ≥ 1 on some counterexamples. There the solution is still
the unique tree-backup fixed point when (b) holds, so it cannot diverge, but the bound says nothing.

**The gradient regime.** With step sizes satisfying the Robbins–Monro conditions and β_t/α_t → ∞,
two-timescale TDC on this system converges to θ* under (a) and (b) (Maei, 2011; Touati et al.,
2018). This implementation uses constant step sizes, which that result does not cover. Constant-step
TDC can only be expected to reach a neighborhood of θ*, and an unlucky ratio α/β can diverge.
Locally it stayed finite on the public counterexamples, but I have no proof for these constants.

## 4. Credit assignment

**Proposition 3.** ‖e_t‖ ≤ max_{x,a} ‖φ(x,a)‖ / (1 − γλ) for every behavior policy. Per-decision
importance-sampling traces with ratios up to ρ_max satisfy only ‖e_t‖ ≤ max‖φ‖ Σ_k (γλρ_max)^k,
which is unbounded when γλρ_max ≥ 1.

*Proof.* ‖e_t‖ ≤ ‖φ_t‖ + γλπ(a_t|x_t)‖e_{t−1}‖ ≤ max‖φ‖ + γλ‖e_{t−1}‖, and the geometric sum gives the
bound. For the IS trace, replace π by ρ ≤ ρ_max. ∎

This bounds the variance of the statistics. It does not show faster propagation than Retrace,
whose traces are bounded too. Tree-backup cuts its traces whenever the behavior takes an action
the target rarely takes, so with off-policy distractor actions credit travels only about
1/(1 − λπ) steps per trace. That is exactly the long-horizon weakness the task asks to overcome.
I have no rate result.

## 5. Control

Not proved. In control the target is greedy in the current values. The greedy policy is a
discontinuous function of θ, so the TDC expected update is discontinuous and the two-timescale ODE
argument does not apply. Greedy-GQ (Maei et al., 2010) converges only to stationary points of a
projected-error objective, under conditions I have not checked here. Ties are broken uniformly,
which keeps the target well defined but does not restore continuity. Whether the iterates converge,
or chatter between policies, is open.

## 6. Experiments

`experiments/compare.py` runs the learner and every reference in `credit_lab` on all 13 public
instances. It uses 40,000 steps and 2 seeds, which is too few seeds for confidence intervals; the
table reports the mean final excess error. References use library defaults with λ = 0.9 for the
trace learners. They were not tuned, and that is a limitation of this comparison. GQ and emphatic
TD were skipped above d = 2,000 because their dense per-step updates take minutes. LSTD was skipped
above d = 4,096, its limit.

Mean final excess error (40,000 steps, 2 seeds; "div." = a seed diverged; "—" = skipped). Instances
9–12 are the counterexamples (Baird, two-state, Kolter, random).

| instance | d | ours | q_lambda | tree_backup | retrace | truncated_is | rbis | gq | emphatic | lstd | target_network |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 408 | 0.000 | 0.084 | 0.357 | 0.092 | 0.032 | 0.014 | 0.551 | 0.896 | 0.002 | 0.261 |
| 1 | 12288 | 0.457 | div. | 0.473 | 0.671 | div. | 1.184 | — | — | — | div. |
| 2 | 850 | 0.137 | 106.507 | 0.284 | 0.234 | 0.265 | 0.138 | 0.306 | 1.167 | 0.137 | 0.337 |
| 3 | 812 | 0.268 | 1.522 | 0.681 | 0.607 | 1.250 | 0.529 | 0.727 | 2.076 | 0.277 | 2.193 |
| 4 | 160 | 0.038 | 0.223 | 0.072 | 0.095 | div. | 0.133 | 0.054 | div. | 0.038 | 0.177 |
| 5 | 496 | 0.000 | 7.530 | 0.247 | 0.079 | 0.042 | 0.073 | 0.512 | 0.271 | 0.002 | 0.010 |
| 6 | 12288 | 0.686 | div. | 0.466 | 0.266 | 1.010 | 27.465 | — | — | — | div. |
| 7 | 600 | 0.020 | 107210.154 | 0.082 | 0.038 | 0.042 | 0.041 | 0.165 | div. | 0.020 | 0.128 |
| 8 | 8192 | 0.372 | 0.297 | 0.225 | 0.207 | 0.298 | 0.260 | — | — | — | div. |
| 9 | 16 | 0.000 | div. | div. | div. | div. | div. | div. | div. | 0.000 | 0.858 |
| 10 | 2 | 0.765 | div. | div. | div. | div. | div. | div. | div. | 0.826 | div. |
| 11 | 2 | 0.079 | 0.076 | 0.076 | 0.076 | 0.076 | 0.076 | 0.079 | 0.167 | 0.079 | 0.060 |
| 12 | 3 | 0.451 | div. | div. | div. | div. | div. | 1.138 | 0.955 | 0.742 | 1.334 |

In the least-squares regime (d ≤ 2,560: instances 0, 2–5, 7, 9–12) the learner matches or beats
off-policy LSTD everywhere except instance 11, where all methods are within 0.02 of each other. It is
also the only method besides LSTD that stays finite on every counterexample, and on instance 12 its
tree-backup fixed point is better than LSTD's (0.451 against 0.742). In the TDC regime
(instances 1, 6, 8, d ≥ 8,192) it is worse than Retrace and tree-backup on 6 and 8: constant-step TDC
learns slowly, the weakness reported in Section 7. Nothing here tests long delays beyond the public
instances.

## 7. Limitations

- The regime switch at d = 2,560 is a computational choice: the least-squares solve costs O(d³).
  Above it the learner falls back to constant-step TDC, which is slow and has no proof for its
  constants.
- No long-horizon advantage: tree-backup traces are cut by off-policy actions (Section 4).
- Control has no convergence result (Section 5).
- Two seeds, untuned references, no ablations.

## References

Maei (2011), Gradient temporal-difference learning algorithms, PhD thesis. Maei, Szepesvári,
Bhatnagar and Sutton (2010), Toward off-policy learning control with function approximation.
Munos, Stepleton, Harutyunyan and Bellemare (2016), Safe and efficient off-policy reinforcement
learning. Precup, Sutton and Singh (2000), Eligibility traces for off-policy policy evaluation.
Sutton et al. (2009), Fast gradient-descent methods for temporal-difference learning with linear
function approximation. Touati, Bacon, Precup and Vincent (2018), Convergent tree backup and
retrace with function approximation.

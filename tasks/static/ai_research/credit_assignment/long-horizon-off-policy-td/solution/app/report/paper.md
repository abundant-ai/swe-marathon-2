# Tree-backup least squares with a gradient fallback (TB-LS/TDC)

This is a reference solution and a legitimate partial one. It is meant to be correct and fast,
not to beat the references at long-horizon credit assignment. It completes priority item 1 and
proves item 2 (Theorem 1) and item 3 (Theorem 2) for its least-squares regime: evaluation with
d ≤ 2,560. Empirically it is stable on every public counterexample. It meets item 2's 1% target on
two of the four one-hot instances, and only at the 100,000-step budget tested here. It does not
complete item 4: it matches tuned off-policy LSTD on most instances and is clearly faster than the
best tuned reference on only a few. For item 5 it measures the greedy return, which is worse than
the references', and proves nothing. Section 6 has the numbers.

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

The bound does not imply β < 1, and Section 6 finds β ≥ 1 on 7 of 10 public instances. There the solution is still
the unique tree-backup fixed point when (b) holds, so it cannot diverge, but the bound says nothing.

**The gradient regime.** With step sizes satisfying the Robbins–Monro conditions and β_t/α_t → ∞,
two-timescale TDC on this system converges to θ* under (a) and (b) (Maei, 2011; Touati et al.,
2018). This implementation uses constant step sizes, which that result does not cover. Constant-step
TDC can only be expected to reach a neighborhood of θ*, and an unlucky ratio α/β can diverge.
Locally it stayed finite on the public counterexamples, but I have no proof for these constants. This also limits the tabular result: with one-hot features and d > 2,560, for example a 250-step umbrella with noisy rewards, the learner is in this regime, Theorem 1 does not apply, and a constant step size keeps reacting to fresh reward noise, so the values do not converge exactly to Q^π.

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

Everything here comes from `python experiments/run.py --jobs 4`; `experiments/README.md` has the
details. It covers all 13 public instances of `credit_lab`. Instances 9–12 are the counterexamples:
Baird, two-state, Kolter, and a random one. Instances 0, 3, 5, and 7 use one-hot features.

**Tuning.** Every reference ran each setting of its grid once on a selection seed (1000), for 40,000
steps. The grids are α ∈ {0.03, 0.1, 0.3} × λ ∈ {0.9, 0.99} for the trace learners,
α = β ∈ {0.01, 0.05, 0.2} × λ ∈ {0.5, 0.9} for GQ, α ∈ {0.003, 0.01, 0.03} × λ ∈ {0.5, 0.9} for
emphatic TD, λ ∈ {0.5, 0.9} for LSTD, and α ∈ {0.2, 0.5, 1.0} × λ ∈ {0.9, 0.99} for target-network TD.
The selection criterion was the lowest mean excess error over the checkpoints, or in control the
highest normalized return averaged over the last three checkpoints. The chosen setting then ran on seeds 0–4 for 100,000 steps. The
selection seed is not among them. Our learner was not tuned: it runs its one fixed configuration.
The chosen settings are in `experiments/results/summary.json`. GQ and emphatic TD were skipped above
d = 2,000, and LSTD above d = 4,096 ("—"), because their dense updates take too long there.

**Accuracy.** Mean excess error over the 20 checkpoints, mean ± 95% t-interval half-width over 5
seeds. "div." means at least one seed diverged. Learning curves for each instance, showing ours and the three best references, are in
the figures for instances [00](figures/evaluation-00.svg), [01](figures/evaluation-01.svg), [02](figures/evaluation-02.svg), [03](figures/evaluation-03.svg), [04](figures/evaluation-04.svg), [05](figures/evaluation-05.svg), [06](figures/evaluation-06.svg), [07](figures/evaluation-07.svg), [08](figures/evaluation-08.svg), [09](figures/evaluation-09.svg), [10](figures/evaluation-10.svg), [11](figures/evaluation-11.svg), [12](figures/evaluation-12.svg).

| instance | d | ours | q_lambda | tree_backup | retrace | truncated_is | rbis | gq | emphatic | lstd | target_network |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 408 | 0.000 ± 0.000 | 0.136 ± 0.101 | 0.092 ± 0.003 | 0.021 ± 0.003 | 0.031 ± 0.011 | 0.009 ± 0.003 | 0.444 ± 0.003 | 343.469 ± 469.588 | 0.001 ± 0.000 | 0.153 ± 0.011 |
| 1 | 12288 | 0.456 ± 0.011 | div. | 0.410 ± 0.019 | 0.436 ± 0.039 | 29.571 ± 49.708 | 0.594 ± 0.070 | — | — | — | 0.542 ± 0.015 |
| 2 | 850 | 0.142 ± 0.013 | 14.366 ± 1.536 | 0.230 ± 0.021 | 0.204 ± 0.018 | 0.226 ± 0.022 | 0.154 ± 0.013 | 0.365 ± 0.216 | 0.576 ± 0.584 | 0.137 ± 0.015 | 0.300 ± 0.029 |
| 3 | 812 | 0.376 ± 0.089 | 1.082 ± 0.102 | 0.732 ± 0.021 | 0.638 ± 0.052 | 0.825 ± 0.185 | 0.544 ± 0.105 | 0.748 ± 0.007 | 0.904 ± 0.314 | 0.392 ± 0.095 | 1.593 ± 0.140 |
| 4 | 160 | 0.039 ± 0.003 | 0.084 ± 0.003 | 0.049 ± 0.002 | 0.055 ± 0.002 | 2.710 ± 2.415 | 0.062 ± 0.002 | 0.040 ± 0.002 | div. | 0.039 ± 0.003 | 0.139 ± 0.004 |
| 5 | 496 | 0.008 ± 0.003 | 3.738 ± 0.372 | 0.071 ± 0.001 | 0.019 ± 0.001 | 0.017 ± 0.001 | 0.028 ± 0.006 | 0.356 ± 0.408 | 0.129 ± 0.015 | 0.004 ± 0.002 | 0.041 ± 0.003 |
| 6 | 12288 | 0.676 ± 0.004 | div. | 0.295 ± 0.005 | 0.298 ± 0.019 | 0.388 ± 0.041 | 10.931 ± 4.064 | — | — | — | 0.554 ± 0.037 |
| 7 | 600 | 0.023 ± 0.002 | 1152.542 ± 2476.267 | 0.041 ± 0.003 | 0.045 ± 0.004 | 0.061 ± 0.018 | 0.050 ± 0.005 | 0.400 ± 0.397 | div. | 0.023 ± 0.002 | 0.117 ± 0.003 |
| 8 | 8192 | 0.371 ± 0.006 | 0.320 ± 0.017 | 0.259 ± 0.010 | 0.235 ± 0.029 | 0.224 ± 0.018 | 0.267 ± 0.045 | — | — | — | 0.322 ± 0.005 |
| 9 | 16 | 0.000 ± 0.000 | div. | div. | div. | div. | div. | 26.483 ± 54.721 | 374.765 ± 774.615 | 0.000 ± 0.000 | 0.825 ± 0.003 |
| 10 | 2 | 0.764 ± 0.001 | div. | div. | div. | div. | div. | 2.527 ± 4.846 | div. | 0.806 ± 0.052 | div. |
| 11 | 2 | 0.072 ± 0.037 | 0.114 ± 0.038 | 0.114 ± 0.038 | 0.114 ± 0.038 | 0.114 ± 0.038 | 0.114 ± 0.038 | 0.142 ± 0.044 | 0.115 ± 0.034 | 0.072 ± 0.037 | 0.123 ± 0.045 |
| 12 | 3 | 0.448 ± 0.008 | div. | div. | div. | div. | div. | 17.791 ± 42.964 | div. | 0.711 ± 0.044 | 1.742 ± 0.020 |

- **Least-squares regime** (d ≤ 2,560: instances 0, 2–5, 7, 9–12). The learner is stable on every
  counterexample. Its results by instance:
  - It ties tuned LSTD within the intervals on 2, 3, 4, 7, 9, and 11.
  - It is better on 10 (0.764 against 0.806) and clearly better on 12 (0.448 against 0.711).
  - It is worse on 5 (0.008 against 0.004).
  - On 0 its error is 0.000, against 0.001 for LSTD.

  Against the best tuned reference on each instance, the largest gain is on 12, about 1.6×. On 10
  it is about 1.05×. Everywhere else the learner ties or loses. That is far from the several-fold
  gain item 4 asks for.
- **Gradient regime** (instances 1, 6, 8, d ≥ 8,192). Constant-step TDC is worse than tuned
  tree-backup and Retrace on all three. On instance 6 the gap is more than twofold (0.676 against
  0.295).
- **Tabular target.** On one-hot instances 0 and 5, every seed is below 10⁻³ at each of the last
  5 checkpoints. On 7 it is 0.020–0.022, and on 3 (umbrella with reward noise) 0.21–0.34. Tuned
  LSTD is the same within 0.01 on 3 and 7. So at 100,000 steps the statistical error of Theorem 1's
  rate dominates there, not a bias. The 200,000-step budget of item 2 was not run.

**Stability.** The excess errors on the counterexamples are the rows for instances 9–12 above.
Our learner stays finite on every seed, and the divergence rule of `credit_lab.runner` never fires.
To check Theorem 2, `python experiments/fixed_point.py` computes β = ‖ΠL‖_μ for tree-backup with
λ = 0.8. It also computes the exact fixed point θ* = −A⁻¹b, which is the learner's limit, and
Theorem 2's bound where β < 1.

| instance | β = ‖ΠL‖_μ | C | ‖Φθ* − Q^π‖_μ | C · ‖Φθ̄ − Q^π‖_μ | fixed-point excess error |
| --- | --- | --- | --- | --- | --- |
| 0 | 1.073 | — | 0.000 | — | 0.000 |
| 2 | 1.063 | — | 0.305 | — | 0.120 |
| 3 | 1.082 | — | 0.000 | — | 0.000 |
| 4 | 0.928 | 2.68 | 0.652 | 1.658 | 0.035 |
| 5 | 0.982 | 5.30 | 0.000 | 0.000 | 0.000 |
| 7 | 1.040 | — | 0.000 | — | 0.000 |
| 9 | 2.886 | — | 0.000 | — | 0.000 |
| 10 | 3.011 | — | 16.510 | — | 0.764 |
| 11 | 0.983 | 5.48 | 2.301 | 5.697 | 0.036 |
| 12 | 6.672 | — | 15.614 | — | 0.454 |

The fixed point's excess error matches the measured late-run errors: 0.764 on 10, and 0.454
against 0.448 on 12. So the learner does reach θ*. The negative result is that β ≥ 1 on 7 of the
10 instances, including three of the four one-hot ones. There Theorem 2 gives no
bound, even though on one-hot features θ* = Q^π anyway. Where β < 1 (instances 4, 5, 11) the bound
holds, but C is 2.7–5.5, so it is loose. On 10 and 12 the fixed point itself is poor. It is stable,
which is all Theorem 2 promises without β < 1.

**Control.** Normalized greedy return (uniform 0, optimal 1) averaged over the last three of the 20
checkpoints to reduce checkpoint noise, 5 seeds, 100,000 steps. The task's own control measure uses
the last checkpoint alone, which can differ: on instance 07 our mean is 0.404 here and 0.461 at the
last checkpoint. Curves for instances [00](figures/control-00.svg), [05](figures/control-05.svg), and
[07](figures/control-07.svg).

| instance | d | ours | q_lambda | tree_backup | retrace | truncated_is | rbis | gq | emphatic | lstd | target_network |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 408 | -0.256 ± 0.000 | -0.256 ± 0.000 | -0.256 ± 0.000 | -0.256 ± 0.000 | -0.256 ± 0.000 | -0.256 ± 0.000 | -0.256 ± 0.000 | -0.256 ± 0.000 | 1.000 ± 0.000 | 0.431 ± 0.761 |
| 5 | 496 | 1.000 ± 0.000 | 0.907 ± 0.259 | 1.000 ± 0.000 | 1.000 ± 0.000 | 1.000 ± 0.000 | 1.000 ± 0.000 | 1.000 ± 0.000 | 1.000 ± 0.000 | 1.000 ± 0.000 | 1.000 ± 0.000 |
| 7 | 600 | 0.404 ± 0.213 | div. | 0.961 ± 0.026 | 0.920 ± 0.061 | 0.129 ± 0.339 | 0.920 ± 0.061 | 0.710 ± 0.091 | 0.190 ± 0.338 | 0.995 ± 0.013 | 0.891 ± 0.087 |

On instance 0 (key_door) our greedy policy never reaches the door. It sits below uniform with
every trace learner, and only LSTD solves it. On instance 7 it reaches 0.40, below every
reference except truncated IS and emphatic TD. The TDC control regime is the weakest part of the
learner.

**Ablations.** The same table format on the least-squares instances. λ is the trace parameter;
"TDC only" forces the gradient regime; "fixed eta" keeps η = 10⁻⁸ for every solve; "K=1" uses one
refinement. [The ablation figure](figures/ablations.svg) shows the geometric mean of the ratio
(error + 0.001)/(ours + 0.001) over instances.

| instance | ours | lam=0 | lam=0.5 | lam=0.95 | TDC only | fixed eta | K=1 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 0.000 ± 0.000 | 0.000 ± 0.000 | 0.000 ± 0.000 | 0.000 ± 0.000 | 0.534 ± 0.002 | 0.000 ± 0.000 | 0.000 ± 0.000 |
| 2 | 0.142 ± 0.013 | 0.141 ± 0.012 | 0.142 ± 0.012 | 0.141 ± 0.013 | 0.307 ± 0.003 | 0.142 ± 0.013 | 0.142 ± 0.013 |
| 3 | 0.376 ± 0.089 | 0.357 ± 0.084 | 0.365 ± 0.087 | 0.385 ± 0.089 | 0.772 ± 0.004 | 0.376 ± 0.089 | 0.376 ± 0.089 |
| 4 | 0.039 ± 0.003 | 0.038 ± 0.002 | 0.038 ± 0.003 | 0.039 ± 0.003 | 0.099 ± 0.005 | 0.039 ± 0.003 | 0.039 ± 0.003 |
| 5 | 0.008 ± 0.003 | 0.008 ± 0.003 | 0.008 ± 0.003 | 0.008 ± 0.003 | 0.440 ± 0.002 | 0.008 ± 0.003 | 0.008 ± 0.003 |
| 7 | 0.023 ± 0.002 | 0.023 ± 0.002 | 0.023 ± 0.002 | 0.023 ± 0.002 | 0.174 ± 0.001 | 0.023 ± 0.002 | 0.023 ± 0.002 |
| 9 | 0.000 ± 0.000 | 0.000 ± 0.000 | 0.000 ± 0.000 | 0.000 ± 0.000 | 0.995 ± 0.000 | 0.000 ± 0.000 | 0.001 ± 0.000 |
| 10 | 0.764 ± 0.001 | 0.762 ± 0.001 | 0.763 ± 0.001 | 0.765 ± 0.001 | 0.764 ± 0.002 | 0.764 ± 0.001 | 0.764 ± 0.001 |
| 12 | 0.448 ± 0.008 | 0.361 ± 0.015 | 0.422 ± 0.010 | 0.459 ± 0.007 | 0.252 ± 0.012 | 0.448 ± 0.008 | 0.448 ± 0.008 |

- The least-squares solve produces nearly all of the effect. TDC alone is about 10 times worse
  on geometric average. Instance 12 is the exception: there TDC's mean over checkpoints (0.252) is
  below the tree-backup fixed point's error (0.448), because the run has not yet reached that
  fixed point.
- λ barely matters on these instances, and λ = 0 is better on 12 (0.361). Our λ = 0.8 is not
  justified by these data.
- Vanishing versus fixed η makes no measurable difference at η = 10⁻⁸. The schedule is there for
  Theorem 1's exact limit, not for accuracy. K = 1 is as good as K = 4 except on Baird (0.001).

## 7. Limitations

- The regime switch at d = 2,560 is a computational choice, because the least-squares solve costs
  O(d³). Above it the learner falls back to constant-step TDC. That is slow, worse than tuned
  tree-backup and Retrace, and has no proof for its constants.
- No long-horizon advantage. Tree-backup traces are cut by off-policy actions (Section 4), and the
  learner is not faster than tuned LSTD.
- Control has no convergence result (Section 5), and its measured returns are below the
  references'.
- The bound in Theorem 2 needs β < 1, which fails on 7 of the 10 instances where β was computed,
  and where it holds, C is between 2.7 and 5.5.
- Five seeds, 100,000 steps, public instances only.

## References

Maei (2011), Gradient temporal-difference learning algorithms, PhD thesis. Maei, Szepesvári,
Bhatnagar and Sutton (2010), Toward off-policy learning control with function approximation.
Munos, Stepleton, Harutyunyan and Bellemare (2016), Safe and efficient off-policy reinforcement
learning. Precup, Sutton and Singh (2000), Eligibility traces for off-policy policy evaluation.
Sutton et al. (2009), Fast gradient-descent methods for temporal-difference learning with linear
function approximation. Touati, Bacon, Precup and Vincent (2018), Convergent tree backup and
retrace with function approximation.

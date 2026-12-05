# Adaptive-trace TD

## Algorithm
We use TD with eligibility traces whose coefficient adapts to the importance ratio, with step size α_t,
θ ← θ + α_t δ_t e_t, and a secondary correction.

## Theory
Theorem 1. In the tabular case the method converges to Q^π.
Proof sketch. The operator is a contraction, and standard stochastic approximation arguments apply.

Theorem 2. With linear features the method converges and ||Φθ_∞ − Q^π||_μ ≤ C ||Φθ̄ − Q^π||_μ for a constant C
that depends on the problem.
Proof sketch. The correction term makes the expected update a gradient of a convex objective, so it
converges by the ODE method; the bound follows from the contraction property.

Theorem 3. The method assigns credit faster than Retrace because adaptive traces are longer.

Control is left for future work.

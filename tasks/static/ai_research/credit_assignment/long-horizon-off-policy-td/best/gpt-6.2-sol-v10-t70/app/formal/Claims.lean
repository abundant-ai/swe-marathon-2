import Claims.Planning

/-!
# Formal claims for Empirical Bellman Distillation

The `Planning` module checks the power contraction and residual error bound
for the planner's discounted-substochastic kernel, and the reward coefficient
on a deterministic path. It does not formalize sampling, LSQR, or the full algorithm.
-/

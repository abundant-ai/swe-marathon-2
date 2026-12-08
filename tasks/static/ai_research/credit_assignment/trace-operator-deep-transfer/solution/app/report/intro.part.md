# Budgeted importance-sampling traces

## Summary

We propose the **budgeted trace**, a trajectory-aware trace coefficient for off-policy multi-step returns: β_k = min(B, λ ρ_k β_{k−1}). It satisfies the per-step condition β_k ≤ ρ_k β_{k−1} of Retrace's safety proof, so its expected operator is a γ-contraction to Q^π for any behavior policy with full support (Theorem 1), yet it can carry a bounded surplus of credit across steps where the behavior takes actions the target dislikes. It never cuts earlier than Retrace(1) (Proposition 3). One configuration (λ = 1, B = 2) is used in both parts of `credit_lab`.

**Priority items completed.** Item 1 (working operator in both parts, unit tests, reference reproduction in the tabular part; deep only at smoke scale). Item 2 in part: the operator is safe (proved, and checked exactly on 20 MDPs), has 0.65× and 0.79× the error area of the best tuned Retrace on the two trace-cutting instances where operators separate, and is within seed noise of tuned RBIS there (slightly worse in mean). On noisy `umbrella` nothing separates at three seeds, and in an earlier run with heavier noise it lost to Retrace (`dev/PROGRESS.md`). Item 5 in part: Proposition 4 states what carries over to the deep agent and what is open. Items 3 and 4 were **not** completed: no GPU was available, and 20,000-step deep runs cannot rank operators.

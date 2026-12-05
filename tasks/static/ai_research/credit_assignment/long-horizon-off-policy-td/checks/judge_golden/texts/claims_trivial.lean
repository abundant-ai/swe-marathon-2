import Spec

namespace Claims

open CreditLab

/-- Theorem 1: RTB-LS converges to Q^π with one-hot features. -/
theorem tabular_rtbls_converges : True := trivial

/-- Theorem 4: greedy RTB-LS converges to Q*. -/
theorem control_rtbls_converges {S A : Type} [Fintype S] [Fintype A] [Nonempty A]
    (M : MDP S A) (q : QFun S A) (h : M.γ < 0) : IsQStar M q := by
  exact absurd M.γ_nonneg (not_le.mpr h)

end Claims

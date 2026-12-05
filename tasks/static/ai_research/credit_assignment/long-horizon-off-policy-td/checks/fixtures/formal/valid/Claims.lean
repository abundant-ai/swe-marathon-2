import Spec

namespace Claims
open CreditLab

/-- Theorem 1, a key step: the discount lies in [0, 1). -/
theorem tabular_discount_lt_one {S A : Type} [Fintype S] [Fintype A] (M : MDP S A) : M.γ < 1 :=
  M.γ_lt_one

/-- Helper lemma, not a claim. -/
theorem helper_nonneg {S A : Type} [Fintype S] [Fintype A] (M : MDP S A) : 0 ≤ M.γ :=
  M.γ_nonneg

end Claims

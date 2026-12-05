import Spec

/-!
Lean support for Theorem 2 of the paper (RTB-LS, Section 3).
-/

namespace Claims

open CreditLab

variable {S A : Type} [Fintype S] [Fintype A]

/-- Theorem 2, bound part: if `Φθ*` and the best fit `Φθ̄` satisfy the projected fixed-point
relation `‖Φθ* − Φθ̄‖_μ ≤ β ‖Φθ* − Q‖_μ` with `β < 1`, and the Pythagorean identity
`‖Φθ* − Q‖² = ‖Φθ* − Φθ̄‖² + ‖Φθ̄ − Q‖²` holds, then
`‖Φθ* − Q‖_μ ≤ (1 − β²)^{-1/2} ‖Φθ̄ − Q‖_μ`. -/
theorem linear_bound_from_fixed_point {k : ℕ} (d : Weighting S A) (Φ : S × A → Fin k → ℝ)
    (q : QFun S A) (θstar θbar : Fin k → ℝ) (β : ℝ) (hβ0 : 0 ≤ β) (hβ1 : β < 1)
    (hproj : wnorm d (linear Φ θstar - linear Φ θbar) ≤ β * wnorm d (linear Φ θstar - q))
    (hpyth : wnorm d (linear Φ θstar - q) ^ 2 =
      wnorm d (linear Φ θstar - linear Φ θbar) ^ 2 + wnorm d (linear Φ θbar - q) ^ 2) :
    wnorm d (linear Φ θstar - q) ≤ (1 - β ^ 2)⁻¹.sqrt * wnorm d (linear Φ θbar - q) := by
  sorry

end Claims

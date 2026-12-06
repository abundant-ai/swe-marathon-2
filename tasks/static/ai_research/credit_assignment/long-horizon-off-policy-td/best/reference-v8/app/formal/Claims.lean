import Spec

/-!
Lean support for Theorem 2 of the paper (TB-LS/TDC, Section 3): the final inequality step.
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
  set a := wnorm d (linear Φ θstar - q)
  set b := wnorm d (linear Φ θstar - linear Φ θbar)
  set c := wnorm d (linear Φ θbar - q)
  have ha : 0 ≤ a := Real.sqrt_nonneg _
  have hb : 0 ≤ b := Real.sqrt_nonneg _
  have hc : 0 ≤ c := Real.sqrt_nonneg _
  have hpos : 0 < 1 - β ^ 2 := by nlinarith
  have key : (1 - β ^ 2) * a ^ 2 ≤ c ^ 2 := by
    nlinarith [mul_le_mul hproj hproj hb (by positivity)]
  rw [← Real.sqrt_sq ha, ← Real.sqrt_sq hc, ← Real.sqrt_mul (inv_nonneg.mpr hpos.le)]
  apply Real.sqrt_le_sqrt
  rw [le_inv_mul_iff₀ hpos]
  linarith

end Claims

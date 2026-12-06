import Spec

namespace Claims

open scoped BigOperators

/-- The planner's already-discounted kernel, on observation states or on observation-action rows. -/
structure DiscountedKernel (I : Type) [Fintype I] where
  weight : I → I → ℝ
  gamma : ℝ
  gamma_nonneg : 0 ≤ gamma
  gamma_lt_one : gamma < 1
  weight_nonneg : ∀ i j, 0 ≤ weight i j
  row_bound : ∀ i, ∑ j, weight i j ≤ gamma

variable {I : Type} [Fintype I]

/-- `r + K v`, the linear Bellman sweep on a frozen evaluation model. -/
noncomputable def modelBackup (kernel : DiscountedKernel I) (reward v : I → ℝ) : I → ℝ :=
  fun i => reward i + ∑ j, kernel.weight i j * v j

/-- Theorem 1: one unprojected model backup is a γ-contraction, in pointwise max-bound form. -/
theorem tabular_model_backup_contraction (kernel : DiscountedKernel I)
    (reward u v : I → ℝ) {bound : ℝ} (bound_nonneg : 0 ≤ bound)
    (close : ∀ j, |u j - v j| ≤ bound) (i : I) :
    |modelBackup kernel reward u i - modelBackup kernel reward v i| ≤ kernel.gamma * bound := by
  simp only [modelBackup, add_sub_add_left_eq_sub]
  rw [← Finset.sum_sub_distrib]
  simp_rw [← mul_sub]
  calc
    |∑ j, kernel.weight i j * (u j - v j)| ≤ ∑ j, |kernel.weight i j * (u j - v j)| :=
      Finset.abs_sum_le_sum_abs _ _
    _ ≤ ∑ j, kernel.weight i j * bound := by
      apply Finset.sum_le_sum
      intro j _
      rw [abs_mul, abs_of_nonneg (kernel.weight_nonneg i j)]
      exact mul_le_mul_of_nonneg_left (close j) (kernel.weight_nonneg i j)
    _ = (∑ j, kernel.weight i j) * bound := Finset.sum_mul _ _ _ |>.symm
    _ ≤ kernel.gamma * bound := mul_le_mul_of_nonneg_right (kernel.row_bound i) bound_nonneg

/-- Theorem 1: on one frozen model, H sweeps have contraction factor γ^H. -/
theorem tabular_model_sweep_contraction (kernel : DiscountedKernel I)
    (reward lower upper : I → ℝ) {bound : ℝ} (bound_nonneg : 0 ≤ bound)
    (close : ∀ j, |lower j - upper j| ≤ bound) (sweeps : ℕ) :
    ∀ i, |Nat.iterate (modelBackup kernel reward) sweeps lower i -
          Nat.iterate (modelBackup kernel reward) sweeps upper i| ≤ kernel.gamma ^ sweeps * bound := by
  induction sweeps with
  | zero => simpa using close
  | succ count ih =>
    intro i
    rw [Function.iterate_succ_apply', Function.iterate_succ_apply']
    have nonneg : 0 ≤ kernel.gamma ^ count * bound :=
      mul_nonneg (pow_nonneg kernel.gamma_nonneg count) bound_nonneg
    calc
      _ ≤ kernel.gamma * (kernel.gamma ^ count * bound) :=
        tabular_model_backup_contraction kernel reward _ _ nonneg ih i
      _ = kernel.gamma ^ (count + 1) * bound := by rw [pow_succ]; ring

/-- Theorem 3: a Bellman residual certifies the error of a computed model solve. -/
theorem credit_model_residual_certificate [Nonempty I] (kernel : DiscountedKernel I)
    (reward v fixed : I → ℝ) (isFixed : modelBackup kernel reward fixed = fixed)
    {err : ℝ} (residual : ∀ i, |v i - modelBackup kernel reward v i| ≤ err) (i : I) :
    |v i - fixed i| ≤ err / (1 - kernel.gamma) := by
  obtain ⟨imax, _, max_at⟩ := Finset.exists_max_image Finset.univ
    (fun j => |v j - fixed j|) Finset.univ_nonempty
  let bound : ℝ := |v imax - fixed imax|
  have close (j : I) : |v j - fixed j| ≤ bound := max_at j (Finset.mem_univ j)
  have contract := tabular_model_backup_contraction kernel reward v fixed
    (abs_nonneg (v imax - fixed imax)) close imax
  rw [isFixed] at contract
  have peak : bound ≤ err + kernel.gamma * bound := calc
    bound = |(v imax - modelBackup kernel reward v imax) +
        (modelBackup kernel reward v imax - fixed imax)| := by
      rw [show (v imax - modelBackup kernel reward v imax) +
          (modelBackup kernel reward v imax - fixed imax) = v imax - fixed imax by ring]
    _ ≤ |v imax - modelBackup kernel reward v imax| +
        |modelBackup kernel reward v imax - fixed imax| := abs_add_le _ _
    _ ≤ err + kernel.gamma * bound := add_le_add (residual imax) contract
  refine (close i).trans ((le_div_iff₀ (sub_pos.mpr kernel.gamma_lt_one)).2 ?_)
  linarith only [peak]

#print axioms tabular_model_backup_contraction
#print axioms tabular_model_sweep_contraction
#print axioms credit_model_residual_certificate

end Claims

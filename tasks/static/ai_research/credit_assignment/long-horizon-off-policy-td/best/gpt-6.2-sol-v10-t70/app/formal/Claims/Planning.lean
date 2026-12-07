import Spec

namespace Claims

open scoped BigOperators

/-- The discounted state or action kernel in the planner, with missing and terminal mass removed. -/
structure PlanningKernel (Label : Type) [Fintype Label] where
  mass : Label → Label → ℝ
  discount : ℝ
  nonneg : ∀ row col, 0 ≤ mass row col
  discount_nonneg : 0 ≤ discount
  discount_lt_one : discount < 1
  rowBound : ∀ row, ∑ col, mass row col ≤ discount

variable {Label : Type} [Fintype Label]

/-- One actual EBD backup: the reward plus the discounted continuation. -/
noncomputable def planningBackup (kernel : PlanningKernel Label) (reward value : Label → ℝ) : Label → ℝ :=
  fun row => reward row + ∑ col, kernel.mass row col * value col

private lemma backup_sub (kernel : PlanningKernel Label) (reward left right : Label → ℝ) (row : Label) :
    planningBackup kernel reward left row - planningBackup kernel reward right row =
      ∑ col, kernel.mass row col * (left col - right col) := by
  simp only [planningBackup, mul_sub, Finset.sum_sub_distrib]
  ring

private lemma backup_bound (kernel : PlanningKernel Label) (reward left right : Label → ℝ)
    {radius : ℝ} (nonneg_radius : 0 ≤ radius) (le_radius : ∀ col, |left col - right col| ≤ radius)
    (row : Label) :
    |planningBackup kernel reward left row - planningBackup kernel reward right row| ≤
      kernel.discount * radius := by
  rw [backup_sub]
  calc
    |∑ col, kernel.mass row col * (left col - right col)| ≤
        ∑ col, |kernel.mass row col * (left col - right col)| := Finset.abs_sum_le_sum_abs _ _
    _ ≤ ∑ col, kernel.mass row col * radius := by
      apply Finset.sum_le_sum
      intro col _
      rw [abs_mul, abs_of_nonneg (kernel.nonneg row col)]
      exact mul_le_mul_of_nonneg_left (le_radius col) (kernel.nonneg row col)
    _ = (∑ col, kernel.mass row col) * radius := (Finset.sum_mul _ _ _).symm
    _ ≤ kernel.discount * radius := mul_le_mul_of_nonneg_right (kernel.rowBound row) nonneg_radius

/-- Theorem 1 and its tabular corollary: `sweeps` EBD backups contract any uniform difference
bound by `discount ^ sweeps`, on arbitrary nonnegative discounted substochastic rows. -/
theorem tabular_planning_power_contraction (kernel : PlanningKernel Label) (reward left right : Label → ℝ)
    {radius : ℝ} (nonneg_radius : 0 ≤ radius) (le_radius : ∀ col, |left col - right col| ≤ radius)
    (sweeps : ℕ) (row : Label) :
    |((planningBackup kernel reward)^[sweeps] left) row -
      ((planningBackup kernel reward)^[sweeps] right) row| ≤ kernel.discount ^ sweeps * radius := by
  induction sweeps generalizing row with
  | zero => simpa using le_radius row
  | succ steps induction_hypothesis =>
    rw [Function.iterate_succ_apply', Function.iterate_succ_apply']
    calc
      _ ≤ kernel.discount * (kernel.discount ^ steps * radius) :=
        backup_bound kernel reward _ _ (mul_nonneg (pow_nonneg kernel.discount_nonneg _) nonneg_radius)
          induction_hypothesis row
      _ = _ := by rw [pow_succ']; ring

/-- Theorem 1 (numerical planning clause): Bellman residual at most `radius` implies sup
error at most `radius / (1 - discount)` from a planner fixed point. -/
theorem tabular_planning_residual (kernel : PlanningKernel Label) (reward value fixed : Label → ℝ)
    [Nonempty Label] {radius : ℝ}
    (solution : planningBackup kernel reward fixed = fixed)
    (residual : ∀ row, |value row - planningBackup kernel reward value row| ≤ radius) (row : Label) :
    |value row - fixed row| ≤ radius / (1 - kernel.discount) := by
  let dist := fun label => |value label - fixed label|
  obtain ⟨max_row, _, hmax⟩ := Finset.exists_max_image Finset.univ dist Finset.univ_nonempty
  have hbound : ∀ label, |value label - fixed label| ≤ dist max_row :=
    fun label => hmax label (Finset.mem_univ label)
  have at_max : dist max_row ≤ radius + kernel.discount * dist max_row := by
    have hfix := congrFun solution max_row
    have hstep := backup_bound kernel reward value fixed (abs_nonneg _) hbound max_row
    calc
      dist max_row = |(value max_row - planningBackup kernel reward value max_row) +
                       (planningBackup kernel reward value max_row - fixed max_row)| := by
        dsimp [dist]; ring_nf
      _ ≤ _ := (abs_add_le _ _).trans (add_le_add (residual max_row) (by simpa only [hfix] using hstep))
  apply (hbound row).trans
  apply (le_div_iff₀ (sub_pos.mpr kernel.discount_lt_one)).mpr
  linarith

/-- Section 3's deterministic-path credit proposition: with the planner's exact fixed points,
perturbing the last reward by `amount` has coefficient `discount ^ delay` at the first path site. -/
theorem credit_planned_path (kernel : PlanningKernel Label)
    (oldReward newReward oldValue newValue : Label → ℝ)
    (oldFixed : planningBackup kernel oldReward oldValue = oldValue)
    (newFixed : planningBackup kernel newReward newValue = newValue)
    (path : ℕ → Label) (delay : ℕ) (amount : ℝ)
    (jump : ∀ step < delay, ∀ value : Label → ℝ,
      (∑ col, kernel.mass (path step) col * value col) = kernel.discount * value (path (step + 1)))
    (stop : ∀ value : Label → ℝ, (∑ col, kernel.mass (path delay) col * value col) = 0)
    (unchanged : ∀ step < delay, newReward (path step) = oldReward (path step))
    (rewardChange : newReward (path delay) - oldReward (path delay) = amount) :
    newValue (path 0) - oldValue (path 0) = kernel.discount ^ delay * amount := by
  have back : ∀ remaining start : ℕ, start + remaining = delay →
      newValue (path start) - oldValue (path start) = kernel.discount ^ remaining * amount := by
    intro remaining
    induction remaining with
    | zero =>
      intro start hend
      have start_eq : start = delay := by simpa using hend
      subst start
      have old_end := congrFun oldFixed (path delay)
      have new_end := congrFun newFixed (path delay)
      simp only [planningBackup, stop, add_zero] at old_end new_end
      rw [← old_end, ← new_end, pow_zero, one_mul, rewardChange]
    | succ steps induction_hypothesis =>
      intro start hend
      have lt_delay : start < delay := by omega
      have next := induction_hypothesis (start + 1) (by omega)
      have old_step := congrFun oldFixed (path start)
      have new_step := congrFun newFixed (path start)
      simp only [planningBackup, jump start lt_delay] at old_step new_step
      rw [← old_step, ← new_step, unchanged start lt_delay, pow_succ']
      rw [mul_assoc, ← next]
      ring
  exact back delay 0 (zero_add delay)

end Claims

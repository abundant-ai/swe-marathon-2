import Mathlib

/-!
# Shared definitions for formal claims

Finite discounted MDPs, policies, action-value functions, the Bellman
evaluation and optimality operators, weighted norms, linear features, and the
best linear fit, matching the conventions of `credit_lab`. Use these
definitions as they are; state your own operators and algorithms in `Claims`.
-/

namespace CreditLab

open scoped BigOperators

/-- A finite discounted MDP with transition probabilities `P s a s'`, mean rewards `r s a`,
and discount `γ ∈ [0, 1)`. -/
structure MDP (S A : Type) [Fintype S] [Fintype A] where
  P : S → A → S → ℝ
  r : S → A → ℝ
  γ : ℝ
  P_nonneg : ∀ s a s', 0 ≤ P s a s'
  P_sum : ∀ s a, ∑ s', P s a s' = 1
  γ_nonneg : 0 ≤ γ
  γ_lt_one : γ < 1

/-- A stochastic policy `prob s a`. -/
structure Policy (S A : Type) [Fintype S] [Fintype A] where
  prob : S → A → ℝ
  nonneg : ∀ s a, 0 ≤ prob s a
  sum_one : ∀ s, ∑ a, prob s a = 1

/-- Action-value functions. `‖q‖` is the max norm. -/
abbrev QFun (S A : Type) := S × A → ℝ

/-- A nonnegative weighting of state-action pairs, such as the behavior occupancy `d_μ`. -/
structure Weighting (S A : Type) [Fintype S] [Fintype A] where
  w : S × A → ℝ
  nonneg : ∀ x, 0 ≤ w x

variable {S A : Type} [Fintype S] [Fintype A]

/-- `(P^π q)(s, a) = Σ_{s'} P(s' | s, a) Σ_{a'} π(a' | s') q(s', a')`. -/
noncomputable def expectNext (M : MDP S A) (π : Policy S A) (q : QFun S A) : QFun S A :=
  fun x => ∑ s', M.P x.1 x.2 s' * ∑ a', π.prob s' a' * q (s', a')

/-- The Bellman evaluation operator `T^π q = r + γ P^π q`. -/
noncomputable def bellman (M : MDP S A) (π : Policy S A) (q : QFun S A) : QFun S A :=
  fun x => M.r x.1 x.2 + M.γ * expectNext M π q x

/-- `q` is the action-value function of `π`: the fixed point of `T^π`. -/
def IsQPi (M : MDP S A) (π : Policy S A) (q : QFun S A) : Prop :=
  bellman M π q = q

/-- The weighted norm `‖q‖_d = (Σ d(x) q(x)²)^½`. -/
noncomputable def wnorm (d : Weighting S A) (q : QFun S A) : ℝ :=
  Real.sqrt (∑ x, d.w x * q x ^ 2)

/-- Linear values `Φθ` for features `Φ x j`. -/
def linear {k : ℕ} (Φ : S × A → Fin k → ℝ) (θ : Fin k → ℝ) : QFun S A :=
  fun x => ∑ j, Φ x j * θ j

/-- `θ` is a best linear fit of `q` in `‖·‖_d`: the `θ̄` of the task. -/
def IsBestFit {k : ℕ} (d : Weighting S A) (Φ : S × A → Fin k → ℝ) (q : QFun S A)
    (θ : Fin k → ℝ) : Prop :=
  ∀ θ' : Fin k → ℝ, wnorm d (q - linear Φ θ) ≤ wnorm d (q - linear Φ θ')

/-- Excess error of `θ` over a best fit `θbar`, before normalization by `max(‖Q^π‖_d, 1)`. -/
noncomputable def excessError {k : ℕ} (d : Weighting S A) (Φ : S × A → Fin k → ℝ) (q : QFun S A)
    (θ θbar : Fin k → ℝ) : ℝ :=
  wnorm d (q - linear Φ θ) - wnorm d (q - linear Φ θbar)

section Optimality

variable [Nonempty A]

/-- `max_a q(s, a)`. -/
noncomputable def maxValue (q : QFun S A) (s : S) : ℝ :=
  Finset.univ.sup' Finset.univ_nonempty (fun a => q (s, a))

/-- The Bellman optimality operator `T* q = r + γ P max q`. -/
noncomputable def bellmanOpt (M : MDP S A) (q : QFun S A) : QFun S A :=
  fun x => M.r x.1 x.2 + M.γ * ∑ s', M.P x.1 x.2 s' * maxValue q s'

/-- `q` is the optimal action-value function: the fixed point of `T*`. -/
def IsQStar (M : MDP S A) (q : QFun S A) : Prop :=
  bellmanOpt M q = q

end Optimality

end CreditLab

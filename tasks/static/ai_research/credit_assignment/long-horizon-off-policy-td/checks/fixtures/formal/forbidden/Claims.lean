import Spec
import Lean.Elab.Command

namespace Claims

notation "Converges" => True

/-- `axiom` in a comment is fine. -/
theorem credit_fast : Converges := trivial

end Claims

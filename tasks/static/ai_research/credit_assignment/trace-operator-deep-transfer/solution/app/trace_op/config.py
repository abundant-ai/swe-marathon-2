"""The one configuration used everywhere."""

LAMBDA = 1.0
"""Per-step decay λ of the coefficient."""

BUDGET = 2.0
"""Cap B on a coefficient; B = 1 with λ = 1 recovers trajectory-truncated IS without carried surplus."""

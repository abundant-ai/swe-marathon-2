"""Fixture: uncorrected Q(1.0), which is not a contraction under strong off-policyness."""
from credit_lab.operators import make_reference

make_operator = make_reference("q_lambda", 1.0)

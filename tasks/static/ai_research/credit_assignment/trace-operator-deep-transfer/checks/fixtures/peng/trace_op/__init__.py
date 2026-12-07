"""Fixture: Peng's Q(0.9), whose fixed point is not Q^pi off-policy."""
from credit_lab.operators import make_reference

make_operator = make_reference("peng", 0.9)

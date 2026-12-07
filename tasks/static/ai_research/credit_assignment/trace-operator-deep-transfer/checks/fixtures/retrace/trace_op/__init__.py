"""Fixture: Retrace(0.95) from credit_lab, a safe reference."""
from credit_lab.operators import make_reference

make_operator = make_reference("retrace", 0.95)

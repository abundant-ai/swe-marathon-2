"""Fixture: Retrace(0.9) for all three rules."""
from rulelab.references import reference, symbolic_reference


def make_learned_rule():
    return reference("retrace", lam=0.9)


def faithful_operator():
    return symbolic_reference("retrace", lam=0.9)


def safe_operator():
    return symbolic_reference("retrace", lam=0.9)

"""Fixture: Q(lambda=1) claimed safe over the whole evaluation range (a false claim)."""
from rulelab.references import reference, symbolic_reference


def make_learned_rule():
    return reference("retrace", lam=0.9)


def faithful_operator():
    return symbolic_reference("retrace", lam=0.9)


def safe_operator():
    return symbolic_reference("q_lambda", lam=1.0)

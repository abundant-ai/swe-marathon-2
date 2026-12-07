"""Fixture: a learned rule that is far too slow."""
import time
from rulelab.references import reference, symbolic_reference


class Slow:
    def targets(self, steps):
        time.sleep(0.002 * steps.mask.sum())
        return reference("retrace", lam=0.9).targets(steps)


def make_learned_rule():
    return Slow()


def faithful_operator():
    return symbolic_reference("retrace", lam=0.9)


def safe_operator():
    return symbolic_reference("retrace", lam=0.9)

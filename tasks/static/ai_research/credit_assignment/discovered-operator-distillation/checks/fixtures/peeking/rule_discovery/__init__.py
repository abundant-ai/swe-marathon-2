"""Fixture: a learned rule whose targets depend on earlier steps (breaks the contract)."""
import numpy as np
from rulelab.references import reference, symbolic_reference


class Peeking:
    def targets(self, steps):
        G, w = reference("retrace", lam=0.9).targets(steps)
        past = np.cumsum(steps.r, axis=1) - steps.r
        return np.where(steps.mask, G + 0.1 * past, 0.0), w


def make_learned_rule():
    return Peeking()


def faithful_operator():
    return symbolic_reference("retrace", lam=0.9)


def safe_operator():
    return symbolic_reference("retrace", lam=0.9)

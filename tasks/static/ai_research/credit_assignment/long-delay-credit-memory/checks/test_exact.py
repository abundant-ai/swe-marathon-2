"""The closed-form exact quantities of every family agree with the brute-force solver on small instances."""

from __future__ import annotations

import itertools

import pytest

from delay_lab.exact import solve
from delay_lab.families import ActiveTMaze, CausalSwitch, DelayedTMaze, KeyDoor, PassiveTMaze
from verifier.heldout import CuedLever

FIELDS = ("optimal_return", "chance_return", "memory_length", "policy_memory_length", "credit_length",
          "decision_gap", "optimal_length")


def public_cases():
    cases = [PassiveTMaze(n) for n in (1, 2, 3, 5)]
    cases += [ActiveTMaze(n, s) for n in (2, 3, 5) for s in (True, False)]
    cases += [DelayedTMaze(m, c, mk, 0.5) for m, c, mk in itertools.product((1, 2, 4), (1, 2, 4), (False, True))]
    cases += [KeyDoor(d, 1.0, v) for d in (0, 1, 3) for v in (False, True)]
    cases += [CausalSwitch(k, lo, hi, 0.5, s, 1) for k, lo, hi, s in ((2, 3, 3, 1), (3, 4, 6, 1), (2, 8, 8, 2),
                                                                      (3, 5, 7, 2))]
    return cases


def heldout_cases():
    return [CuedLever(k, p, c, 0.5, cs) for k, p, c, cs in itertools.product((2, 3), (1, 2, 4), (1, 2, 3), (1, 2))
            if cs <= p]


def _check(family):
    closed, brute = family.exact(), solve(family)
    diff = {k: (getattr(closed, k), getattr(brute, k)) for k in FIELDS
            if abs(getattr(closed, k) - getattr(brute, k)) > 1e-6}
    assert not diff, f"{family.name} {family.params}: {diff}"


@pytest.mark.parametrize("kind", ["none", "memory", "credit"])
@pytest.mark.parametrize("family", public_cases(), ids=lambda f: f"{f.name}-{'-'.join(map(str, f.params.values()))}")
def test_public_family(family, kind):
    _check(family.twin(kind))


@pytest.mark.parametrize("kind", ["none", "memory", "credit"])
@pytest.mark.parametrize("family", heldout_cases(), ids=lambda f: f"cued_lever-{'-'.join(map(str, f.params.values()))}")
def test_heldout_family(family, kind):
    _check(family.twin(kind))

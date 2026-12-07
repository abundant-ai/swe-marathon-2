"""Smoke test: the factory builds an operator."""

from credit_lab.types import EnvSpec

from trace_op import make_operator


def test_builds() -> None:
    op = make_operator(EnvSpec(2, (3,), 3, 0.9))
    assert callable(op.targets)

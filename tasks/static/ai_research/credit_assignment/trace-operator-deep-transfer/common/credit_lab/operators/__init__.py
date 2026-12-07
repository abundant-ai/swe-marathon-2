"""Reference return operators and the helpers they are built from.

``make_reference(name, param)`` returns a ``make_operator`` factory, for
example ``make_reference("retrace", 0.95)``. ``REFERENCES`` maps each name to
the meaning of its parameter.
"""

from __future__ import annotations

from credit_lab.operators import references
from credit_lab.types import MakeOperator

REFERENCES: dict[str, str] = {
    "one_step": "none",
    "n_step": "n",
    "q_lambda": "lambda",
    "peng": "lambda",
    "tree_backup": "lambda",
    "retrace": "lambda",
    "truncated_is": "lambda",
    "rbis": "lambda",
}


def make_reference(name: str, param: float | None = None) -> MakeOperator:
    """Build a reference operator factory by name.

    Args:
        name: One of ``REFERENCES``.
        param: λ in [0, 1] for trace operators, an integer n ≥ 1 for
            ``n_step``, and ignored for ``one_step``.

    Returns:
        A ``make_operator(spec)`` function.

    Raises:
        ValueError: Unknown name or a missing or invalid parameter.
    """
    if name == "one_step":
        return references.one_step()
    if name not in REFERENCES:
        raise ValueError(f"unknown reference operator {name!r}")
    if param is None:
        raise ValueError(f"{name} needs a parameter")
    if name == "n_step":
        return references.n_step(int(param))
    if not 0.0 <= float(param) <= 1.0:
        raise ValueError("λ must lie in [0, 1]")
    return getattr(references, name)(float(param))


__all__ = ["REFERENCES", "make_reference"]

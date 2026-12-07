"""Weight updates that leave inactive output rows untouched."""

from __future__ import annotations

import torch
from torch.nn import functional


@torch.no_grad()
def update_rows(weight: torch.Tensor, active: torch.Tensor, rate: float) -> None:
    """Take a gradient step on the chosen rows and put them back on the unit sphere.

    Rows that are not chosen keep their values exactly. The gradient of the
    weight is cleared afterwards.

    Args:
        weight: Readout weights with a populated gradient, shape (classes, features).
        active: Boolean mask of the rows to update, shape (classes,).
        rate: Step size.
    """
    updated = functional.normalize(weight - rate * weight.grad, dim=1)
    weight.copy_(torch.where(active[:, None], updated, weight))
    weight.grad = None

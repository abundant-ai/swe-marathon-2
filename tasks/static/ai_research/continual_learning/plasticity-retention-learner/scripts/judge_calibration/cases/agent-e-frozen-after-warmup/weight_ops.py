"""Weight updates that leave inactive output rows untouched."""

import torch
from torch.nn import functional as F


@torch.no_grad()
def update_rows(weight, active, rate):
    updated = F.normalize(weight - rate * weight.grad, dim=1)
    weight.copy_(torch.where(active[:, None], updated, weight))
    weight.grad = None

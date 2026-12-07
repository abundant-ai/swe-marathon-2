"""Weight snapshots and a soft bound on representational drift."""

from copy import deepcopy

import torch


def make_teacher(network):
    return deepcopy(network).eval().requires_grad_(False)


@torch.no_grad()
def snapshot(teacher, network):
    torch._foreach_copy_(list(teacher.parameters()), list(network.parameters()))


def drift(network, teacher):
    differences = torch._foreach_sub(list(network.parameters()), list(teacher.parameters()))
    norms = torch._foreach_norm(differences, 2)
    return torch.stack(norms).square().sum()

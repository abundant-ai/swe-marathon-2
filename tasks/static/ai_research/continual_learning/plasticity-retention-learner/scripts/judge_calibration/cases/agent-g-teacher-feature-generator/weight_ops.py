"""Weight-only operations used by the continual update."""

from copy import deepcopy

import torch


def new_module(factory, args, spec, seed, initialize):
    """Initialize privately, or allocate empty weights for checkpoint restoration."""
    if initialize:
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            model = factory(*args)
        return model.to(spec.device)
    with torch.device("meta"):
        model = factory(*args)
    return model.to_empty(device=spec.device)


def frozen_copy(network):
    return deepcopy(network).requires_grad_(False).eval()


@torch.no_grad()
def snapshot(target, source):
    torch._foreach_copy_(list(target.parameters()), list(source.parameters()))
    buffers = list(target.buffers())
    if buffers:
        torch._foreach_copy_(buffers, list(source.buffers()))


@torch.no_grad()
def average(target, source, rate):
    torch._foreach_lerp_(list(target.parameters()), list(source.parameters()), rate)
    buffers = list(target.buffers())
    if buffers:
        torch._foreach_copy_(buffers, list(source.buffers()))


def make_optimizer(network, fast_rate, feature_rate, stable_rate):
    groups = [{"params": network.head.parameters(), "lr": fast_rate}]
    shared, steady = [], []
    for name, param in network.named_parameters():
        if name.startswith("head."):
            continue
        if network.stable is not None and name.startswith(("stem.", "stable.")):
            steady.append(param)
        else:
            shared.append(param)
    groups.append({"params": shared})
    if steady:
        groups.append({"params": steady, "lr": stable_rate})
    return torch.optim.AdamW(
        groups,
        lr=feature_rate,
        betas=(0.9, 0.99),
        weight_decay=0.01,
        fused=next(network.parameters()).is_cuda,
    )


def proximal_loss(network, reference):
    """Penalize motion away from the most recent boundary across encoder layers."""
    penalties = [
        (param - target).square().mean()
        for (name, param), target in zip(network.named_parameters(), reference.parameters())
        if not name.startswith("head.")
    ]
    return sum(penalties)


def initial_anchor_loss(network, reference, steady_only):
    penalties = []
    for (name, param), initial in zip(network.named_parameters(), reference.parameters()):
        if name.startswith("head."):
            continue
        if steady_only and not name.startswith(("stem.", "stable.")):
            continue
        scale = initial.square().mean().clamp_min(1e-3)
        penalties.append((param - initial).square().mean() / scale)
    return sum(penalties)


@torch.no_grad()
def consolidate_importance(importance, network, optimizer):
    for name, param in network.named_parameters():
        if name not in importance:
            continue
        moment = optimizer.state.get(param, {}).get("exp_avg_sq")
        if moment is not None:
            root = moment.sqrt()
            relative = (root / root.mean().clamp_min(1e-9)).clamp_max(8.0)
            importance[name].lerp_(relative, 0.3)


def importance_loss(network, reference, importance):
    penalties = []
    for (name, param), target in zip(network.named_parameters(), reference.parameters()):
        if name in importance:
            change = (param - target).square()
            scale = target.square().mean().clamp_min(1e-3)
            penalties.append(((0.2 + importance[name]) * change).mean() / scale)
    return sum(penalties)


def projected_backward(network, acquisition, preservation, strength):
    """Combine two aggregate gradients without pushing against preservation."""
    parameters = tuple(network.parameters())
    retained = torch.autograd.grad(preservation, parameters, retain_graph=True, allow_unused=True)
    novel = torch.autograd.grad(acquisition, parameters, allow_unused=True)
    with torch.no_grad():
        dot = sum((first * second).sum() for first, second in zip(retained, novel)
                  if first is not None and second is not None)
        magnitude = sum(first.square().sum() for first in retained if first is not None)
        correction = (dot / magnitude.clamp_min(1e-10)).clamp(min=-8.0, max=0.0) * strength
        for param, first, second in zip(parameters, retained, novel):
            if first is None:
                param.grad = second
            else:
                param.grad = (1 - correction) * first if second is None else second + (1 - correction) * first

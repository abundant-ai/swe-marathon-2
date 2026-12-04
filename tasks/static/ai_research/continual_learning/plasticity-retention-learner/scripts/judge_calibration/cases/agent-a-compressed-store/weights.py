"""Network construction and optional changes to plasticity."""

import torch
from plasticity_retention_runtime import build_network


def initialize(spec, seed, options):
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(seed)
        network = build_network(spec, **options)
    return network.to(memory_format=torch.channels_last) if spec.family == 'cnn' else network


@torch.no_grad()
def pull_toward_initial(network, reference, amount):
    for parameter, initial in zip(network.parameters(), reference, strict=True):
        parameter.lerp_(initial, amount)


@torch.no_grad()
def activate_classes(network, just_seen):
    network.head.bias.masked_fill_(just_seen, 0)


@torch.no_grad()
def suppress_unseen(network, seen):
    network.head.bias.masked_fill_(~seen, -16)

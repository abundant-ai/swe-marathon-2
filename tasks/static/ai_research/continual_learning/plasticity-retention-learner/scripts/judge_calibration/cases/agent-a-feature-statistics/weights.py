"""Training-time views of the existing network and its parameter updates."""

import torch
from torch.nn import functional as F


def feature_width(network):
    layers = network.hidden
    return layers[0].in_features if layers else network.head.in_features


def features(network, inputs):
    act = getattr(F, network.activation)
    for conv, norm in zip(getattr(network, "convs", ()), getattr(network, "conv_norms", ())):
        inputs = F.max_pool2d(act(norm(conv(inputs))), 2)
    return inputs.flatten(1)


def classify(network, embedding):
    act = getattr(F, network.activation)
    for layer, norm in zip(network.hidden, network.hidden_norms):
        embedding = act(norm(layer(embedding)))
    return network.head(embedding)


def configure_optimizer(network, device):
    return torch.optim.AdamW(network.parameters(), lr=0.002, weight_decay=0.015,
                             fused=device.type == "cuda")


def discard_encoder_moments(network, optimizer):
    for group_name in ("convs", "conv_norms"):
        for parameter in getattr(network, group_name, torch.nn.ModuleList()).parameters():
            optimizer.state.pop(parameter, None)

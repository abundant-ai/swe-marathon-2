"""Operations on the existing layers. The runtime forward is not modified."""

import torch


def feature_maps(network, images):
    features = torch.relu(network.stem_norm(network.stem(images)))
    for block in network.blocks:
        features = block(features)
    return features


@torch.no_grad()
def write_head(head, weights, bias):
    head.weight.copy_(weights)
    head.bias.copy_(bias)

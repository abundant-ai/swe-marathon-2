"""Use fixed kernel shapes without sharing information between examples."""

import torch


def fixed_chunks(inputs, size, function):
    """Pad the last block so convolution and GEMM don't change algorithms."""
    scores = []
    for part in inputs.split(size):
        count = len(part)
        if count < size:
            padding = part.new_zeros((size - count, *part.shape[1:]))
            part = torch.cat((part, padding))
        scores.append(function(part)[:count])
    return torch.cat(scores)

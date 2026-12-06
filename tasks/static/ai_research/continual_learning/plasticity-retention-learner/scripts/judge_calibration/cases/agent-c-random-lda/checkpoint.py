"""Portable tensor-only checkpoint IO."""

import torch


def write(path, state):
    torch.save({"version": 1, **state}, path)


def read(path):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["version"] != 1:
        raise ValueError("Unsupported learner checkpoint version")
    return state

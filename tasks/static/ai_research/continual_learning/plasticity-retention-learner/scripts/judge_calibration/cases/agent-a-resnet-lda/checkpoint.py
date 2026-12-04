"""Single-file, weights-only checkpoint encoding."""

import torch


def save_checkpoint(path, learner):
    torch.save({
        "network": learner.network.state_dict(),
        "step": learner.step,
        "settings": learner.settings,
        "optimizer": None if learner.optimizer is None else learner.optimizer.state_dict(),
        "moments": learner.moments.state_dict(),
        "rng": learner.rng.get_state(),
    }, path)


def read_checkpoint(path):
    return torch.load(path, map_location="cpu", weights_only=True)

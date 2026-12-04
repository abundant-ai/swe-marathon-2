"""Single-file, weights-only checkpoint protocol."""

import torch


def save(learner, path):
    torch.save({
        "network": learner.network.state_dict(),
        "network_options": learner.network_options,
        "optimizer": learner.optimizer.state_dict(),
        "statistics": learner.statistics.state_dict() if learner.step > learner.warmup else None,
        "step": learner.step,
        "seen": learner.seen,
        "logit_offset": learner.logit_offset,
        "bias_level": learner.bias_level,
        "rng": learner.rng.get_state(),
    }, path)


def load(learner_class, path, spec):
    state = torch.load(path, map_location="cpu", weights_only=True)
    learner = learner_class(spec, seed=0)
    if state["network_options"] != learner.network_options:
        raise ValueError("Checkpoint network options do not match the learner")
    learner.network.load_state_dict(state["network"])
    learner.optimizer.load_state_dict(state["optimizer"])
    if state["statistics"] is not None:
        learner.statistics.load_state_dict(state["statistics"])
    learner.seen.copy_(state["seen"])
    learner.logit_offset.copy_(state["logit_offset"])
    learner.bias_level.copy_(state["bias_level"])
    learner.step = state["step"]
    learner.rng.set_state(state["rng"])
    return learner

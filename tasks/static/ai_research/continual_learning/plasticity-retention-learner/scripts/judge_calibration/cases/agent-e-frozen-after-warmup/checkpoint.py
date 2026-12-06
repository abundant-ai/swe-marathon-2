"""Serialization without examples, prediction inputs, or process-global state."""

import torch


def save_learner(learner, path):
    torch.save({
        "version": 2,
        "config": learner.config,
        "network": learner.network.state_dict(),
        "seen": learner.seen,
        "frozen": learner.frozen,
        "examples": learner.examples,
        "optimizer": None if learner.frozen else learner.optimizer.state_dict(),
        "readout_optimizer": None if learner.readout_optimizer is None else learner.readout_optimizer.state_dict(),
        "replay": None if learner.replay is None else learner.replay.state_dict(),
        "generator": learner.generator.get_state(),
    }, path)


def load_learner(learner_class, path, spec):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["version"] != 2:
        raise ValueError("Unsupported learner checkpoint version")
    learner = learner_class(spec, 0, config=state["config"])
    learner.network.load_state_dict(state["network"])
    learner.seen.copy_(state["seen"])
    learner.examples = state["examples"]
    learner.generator.set_state(state["generator"])
    if state["frozen"]:
        learner.freeze_encoder()
    else:
        learner.optimizer.load_state_dict(state["optimizer"])
    if learner.readout_optimizer is not None:
        learner.readout_optimizer.load_state_dict(state["readout_optimizer"])
    if learner.replay is not None:
        learner.replay.load_state_dict(state["replay"])
    return learner

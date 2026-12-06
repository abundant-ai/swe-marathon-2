"""Versioned, tensor-only portable checkpoint I/O."""

import torch


def write(learner, path):
    torch.save({
        "version": 1,
        "seed": learner.seed,
        "generator": learner.generator.get_state(),
        "examples": learner.examples,
        "next_fit": learner.next_fit,
        "exposures": learner.exposures,
        "encoder": learner.encoder.state_dict(),
        "student": None if learner.student is None else learner.student.state_dict(),
        "optimizer": None if learner.optimizer is None else learner.optimizer.state_dict(),
        "statistics": learner.statistics.state_dict(),
        "sparse_readout": None if learner.sparse_readout is None else learner.sparse_readout.state_dict(),
    }, path)


def read(cls, path, spec):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["version"] != 1:
        raise ValueError("Unsupported learner checkpoint version")
    learner = cls(spec, state["seed"], training=state["student"] is not None)
    learner.generator.set_state(state["generator"])
    learner.examples = state["examples"]
    learner.next_fit = state["next_fit"]
    learner.exposures.copy_(state["exposures"])
    learner.encoder.load_state_dict(state["encoder"])
    if learner.student is not None:
        learner.student.load_state_dict(state["student"])
        learner.optimizer.load_state_dict(state["optimizer"])
    learner.statistics.load_state_dict({
        key: value.to(spec.device) for key, value in state["statistics"].items()
    })
    if state.get("sparse_readout") is not None:
        learner.sparse_readout = learner._make_sparse_readout()
        learner.sparse_readout.load_state_dict(state["sparse_readout"])
    return learner

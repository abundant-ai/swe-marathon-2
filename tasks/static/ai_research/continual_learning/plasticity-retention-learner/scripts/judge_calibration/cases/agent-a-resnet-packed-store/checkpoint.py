"""Weights-only checkpoint format and archive byte accounting."""

from dataclasses import asdict

import torch

from .update import Settings


def replay_budget(learner) -> int:
    network = sum(t.numel() * t.element_size() for t in learner.network.state_dict().values())
    parameters = sum(p.numel() * p.element_size() for p in learner.network.parameters())
    free = learner.spec.state_limit_bytes - network - 2 * parameters - (1 << 19)
    return int(max(0, free) * learner.settings.replay_fraction) if learner.settings.replay_batch else 0


def write(learner, path) -> None:
    torch.save({
        "version": 1,
        "network": learner.network.state_dict(),
        "optimizer": learner.update.optimizer.state_dict(),
        "replay": learner.replay.state_dict(),
        "generator": learner.generator.get_state(),
        "settings": asdict(learner.settings),
        "steps": learner.steps,
        "age": learner.age,
        "seen": sorted(learner.seen),
    }, path)
    if path.stat().st_size > learner.spec.state_limit_bytes:
        raise ValueError("Checkpoint exceeds StreamSpec.state_limit_bytes")


def read(cls, path, spec):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["version"] != 1:
        raise ValueError("Unsupported checkpoint version")
    learner = cls.__new__(cls)
    learner._initialize(spec, seed=0, settings=Settings(**state["settings"]))
    learner.network.load_state_dict(state["network"])
    learner.update.optimizer.load_state_dict(state["optimizer"])
    learner.replay.load_state_dict(state["replay"])
    learner.generator.set_state(state["generator"])
    learner.steps = state["steps"]
    learner.age = state.get("age", 0)
    learner.seen = set(state.get("seen", ()))
    return learner

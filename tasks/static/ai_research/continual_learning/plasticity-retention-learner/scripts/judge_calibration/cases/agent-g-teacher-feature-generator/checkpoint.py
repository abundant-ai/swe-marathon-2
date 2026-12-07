"""Portable, weights-only checkpoint serialization."""

import torch


def write(learner, path):
    state = {
        "version": 1,
        "settings": learner.settings,
        "network": learner.network.state_dict(),
        "teacher": learner.teacher.state_dict(),
        "optimizer": learner.optimizer.state_dict(),
        "rng": learner.rng.get_state(),
        "seen": learner.seen,
        "old": learner.old,
        "steps": learner.steps,
        "last_present": learner.last_present,
        "boundary": learner.boundary,
    }
    if learner.flow is not None:
        state.update(flow=learner.flow.state_dict(), flow_teacher=learner.flow_teacher.state_dict(),
                     flow_optimizer=learner.flow_optimizer.state_dict())
    if learner.average is not None:
        state["average"] = learner.average.state_dict()
    if learner.initial is not None:
        state["initial"] = learner.initial.state_dict()
    if learner.importance:
        state["importance"] = learner.importance
    if learner.decoder is not None:
        state.update(decoder=learner.decoder.state_dict(), decoder_teacher=learner.decoder_teacher.state_dict(),
                     decoder_optimizer=learner.decoder_optimizer.state_dict())
    torch.save(state, path)


def read(cls, path, spec):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["version"] != 1:
        raise ValueError("Unsupported checkpoint version")
    obj = cls(spec, seed=0, settings=state["settings"], _initialize=False)
    obj.network.load_state_dict(state["network"])
    obj.teacher.load_state_dict(state["teacher"])
    obj.optimizer.load_state_dict(state["optimizer"])
    if obj.average is not None:
        obj.average.load_state_dict(state["average"])
    if obj.initial is not None:
        obj.initial.load_state_dict(state["initial"])
    for name, value in obj.importance.items():
        value.copy_(state["importance"][name])
    if obj.decoder is not None:
        obj.decoder.load_state_dict(state["decoder"])
        obj.decoder_teacher.load_state_dict(state["decoder_teacher"])
        obj.decoder_optimizer.load_state_dict(state["decoder_optimizer"])
    if obj.flow is not None:
        obj.flow.load_state_dict(state["flow"])
        obj.flow_teacher.load_state_dict(state["flow_teacher"])
        obj.flow_optimizer.load_state_dict(state["flow_optimizer"])
    obj.rng.set_state(state["rng"])
    obj.seen.copy_(state["seen"])
    obj.old.copy_(state["old"])
    obj.seen_count = int(state["seen"].sum())
    obj.old_count = int(state["old"].sum())
    obj.steps = state["steps"]
    if "last_present" in state:
        obj.last_present.copy_(state["last_present"])
        obj.boundary = state["boundary"]
    return obj

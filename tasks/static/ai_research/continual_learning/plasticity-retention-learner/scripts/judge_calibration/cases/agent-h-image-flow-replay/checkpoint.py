"""Plain weights-only-compatible serialization."""

import torch


def save(learner, path):
    state = {
        "settings": learner.settings,
        "network": learner.network.state_dict(),
        "teacher": learner.teacher.state_dict(),
        "optimizer": learner.optimizer.state_dict(),
        "denoiser": learner.denoiser.state_dict(),
        "old_denoiser": learner.old_denoiser.state_dict(),
        "gen_optimizer": learner.gen_optimizer.state_dict(),
        "generator": learner.generator.get_state(),
        "task": learner.task,
        "step": learner.step,
        "seen": learner.seen.cpu(),
    }
    if learner.settings["generator_ema"]:
        state["ema_denoiser"] = learner.ema_denoiser.state_dict()
    torch.save(state, path)


def load(cls, path, spec):
    state = torch.load(path, map_location="cpu", weights_only=True)
    learner = cls(spec, seed=0, settings=state["settings"])
    for name in ("network", "teacher", "optimizer", "denoiser", "old_denoiser", "gen_optimizer"):
        getattr(learner, name).load_state_dict(state[name])
    if "ema_denoiser" in state:
        learner.ema_denoiser.load_state_dict(state["ema_denoiser"])
    learner.generator.set_state(state["generator"])
    learner.task = state["task"]
    learner.step = state["step"]
    learner.seen.copy_(state["seen"])
    return learner

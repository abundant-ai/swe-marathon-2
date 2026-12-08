"""Serialization without examples, prediction inputs, or process-global state."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import torch
from plasticity_retention_runtime import StreamSpec

if TYPE_CHECKING:
    from plasticity_retention_learner import Learner

VERSION = 4


def save_learner(learner: Learner, path: Path) -> None:
    """Write everything the learner carries to one file.

    Args:
        learner: The learner to store.
        path: Destination file.
    """
    readout_optimizer = None
    if learner.readout_optimizer is not None:
        readout_optimizer = learner.readout_optimizer.state_dict()
    state = {
        "version": VERSION,
        "config": learner.config,
        "network": learner.network.state_dict(),
        "seen": learner.seen,
        "settled": learner.settled,
        "anchor": learner.anchor.state_dict(),
        "held": learner.held,
        "examples": learner.examples,
        "optimizer": learner.optimizer.state_dict(),
        "readout_optimizer": readout_optimizer,
        "translator": None
        if learner.translator is None
        else learner.translator.state_dict(),
        "translator_optimizer": None
        if learner.translator_optimizer is None
        else learner.translator_optimizer.state_dict(),
        "replay": None if learner.replay is None else learner.replay.state_dict(),
        "generator": learner.generator.get_state(),
    }
    torch.save(state, path)


def load_learner(learner_class: type[Learner], path: Path, spec: StreamSpec) -> Learner:
    """Rebuild a learner from a file written by save_learner().

    Args:
        learner_class: The class to construct.
        path: A file written by save_learner().
        spec: The stream the learner continues on.

    Returns:
        A learner that continues exactly where the stored one stopped.

    Raises:
        ValueError: If the file was written with another checkpoint version.
    """
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["version"] != VERSION:
        raise ValueError("Unsupported learner checkpoint version")
    learner = learner_class(spec, 0, config=state["config"])
    learner.network.load_state_dict(state["network"])
    learner.seen.copy_(state["seen"])
    learner.examples = state["examples"]
    learner.generator.set_state(state["generator"])
    learner.settled = state["settled"]
    learner.anchor.load_state_dict(state["anchor"])
    learner.held.copy_(state["held"])
    learner.optimizer.load_state_dict(state["optimizer"])
    if learner.readout_optimizer is not None:
        learner.readout_optimizer.load_state_dict(state["readout_optimizer"])
    if learner.translator is not None:
        learner.translator.load_state_dict(state["translator"])
        learner.translator_optimizer.load_state_dict(state["translator_optimizer"])
    if learner.replay is not None:
        learner.replay.load_state_dict(state["replay"])
    return learner

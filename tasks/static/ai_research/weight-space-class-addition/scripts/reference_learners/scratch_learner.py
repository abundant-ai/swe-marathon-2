"""Reference at the bottom of the scale: the base learner on a network re-initialised at the
start of every increment, so nothing is carried over from earlier classes (the paper's
"retrained from scratch" comparison). Author-side; not shipped to the candidate."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "environment" / "app"))
sys.path.insert(0, "/opt/protocol")
import base_learner
import protocol
import torch


class Learner(base_learner.Learner):
    def __init__(self, net: torch.nn.Module, state_dir: str, device: str) -> None:
        with torch.no_grad():
            for layer in [*net.hidden_layers(), net.fc2]:
                protocol.init_layer(layer)
        super().__init__(net, state_dir, device)

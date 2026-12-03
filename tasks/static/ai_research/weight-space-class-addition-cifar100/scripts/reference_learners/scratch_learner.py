"""Reference at the bottom of the comparison: the base learner on a network re-initialised at the start of
every increment, so nothing is carried over from earlier classes (the paper's "trained from scratch"
network). Author-side; not shipped to the candidate. Its per-increment test accuracy is what
tests/reference.json holds under "scratch"."""

import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "environment" / "app"
sys.path.insert(0, str(APP) if APP.exists() else "/opt/protocol")
import base_learner
import protocol
import torch


class Learner(base_learner.Learner):
    def __init__(self, net: torch.nn.Module, state_dir: str, device: str) -> None:
        with torch.no_grad():
            protocol.init_network(net)
        super().__init__(net, state_dir, device)

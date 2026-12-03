"""Shrink and Perturb as in the authors' code: the base learner, plus Gaussian noise of standard deviation 1e-5
added to every parameter after every update (weight decay does the shrinking). Author-side; not shipped."""

import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "environment" / "app"
sys.path.insert(0, str(APP) if APP.exists() else "/opt/protocol")
import base_learner
import torch

NOISE_STD = 1e-5


class Learner(base_learner.Learner):
    def update(self, x: torch.Tensor, y: torch.Tensor, mask: torch.Tensor) -> None:
        super().update(x, y, mask)
        with torch.no_grad():
            for p in self.net.parameters():
                p.add_(torch.randn_like(p) * NOISE_STD)

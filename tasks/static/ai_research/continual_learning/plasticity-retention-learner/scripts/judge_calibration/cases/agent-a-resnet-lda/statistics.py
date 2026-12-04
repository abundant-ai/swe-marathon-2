"""Persistent aggregate moments; no observations are stored."""

import torch
import torch.nn.functional as F


class ClassMoments:
    def __init__(self, classes: int, width: int, device: str):
        self.counts = torch.zeros(classes, device=device)
        self.sums = torch.zeros(classes, width, device=device)
        self.scatter = torch.zeros(width, width, device=device)
        self.dof = torch.zeros((), device=device)

    def update(self, features, labels):
        membership = F.one_hot(labels, self.counts.numel()).T.float()
        counts = membership.sum(1)
        sums = membership @ features
        old_means = self.sums / self.counts[:, None].clamp_min(1)
        means = sums / counts[:, None].clamp_min(1)
        residuals = features - means[labels]
        shift = means - old_means
        scale = counts * self.counts / (counts + self.counts).clamp_min(1)
        self.scatter.addmm_(residuals.T, residuals)
        self.scatter.addmm_(shift.T, shift * scale[:, None])
        self.dof.add_(labels.numel() - ((counts > 0) & (self.counts == 0)).sum())
        self.sums.add_(sums)
        self.counts.add_(counts)

    def linear_discriminant(self, shrinkage: float):
        means = self.sums / self.counts[:, None].clamp_min(1)
        covariance = self.scatter / self.dof.clamp_min(1)
        if shrinkage == 1.0:
            weights = means / covariance.diagonal().clamp_min(1e-5)
        else:
            regularizer = (covariance.diagonal().clamp_min(0) + covariance.diagonal().mean()) * 0.5
            covariance = covariance * (1 - shrinkage)
            covariance.diagonal().add_(regularizer * shrinkage + 1e-5)
            weights = torch.linalg.solve_ex(covariance, means.T.contiguous())[0].T.contiguous()
        bias = -0.5 * (weights * means).sum(1)
        return weights, bias.masked_fill(self.counts == 0, -1e6)

    def state_dict(self):
        return {"counts": self.counts, "sums": self.sums, "scatter": self.scatter, "dof": self.dof}

    def load_state_dict(self, state):
        for name, tensor in self.state_dict().items():
            tensor.copy_(state[name])

"""Pooled within-class moments and a shrinkage discriminant."""

import torch


class Discriminant:
    def __init__(self, classes, width, device):
        self.count = torch.zeros(classes, device=device)
        self.total = torch.zeros(classes, width, device=device)
        self.scatter = torch.zeros(width, width, device=device)
        self.weight = torch.zeros(width, classes, device=device)
        self.bias = torch.full((classes,), -1e4, device=device)

    def update(self, features, membership, decay=1.):
        """Merge per-class minibatch means and within-class scatter.

        Classes represented fewer than four times in the call never contribute
        feature statistics from that call. No pending feature buffer is used.
        """
        counts = membership.sum(dim=0)
        membership = membership * (counts >= 4)
        counts = membership.sum(dim=0)
        totals = membership.T @ features
        means = totals / counts.clamp_min(1)[:, None]
        residual = (features - membership @ means) * membership.sum(dim=1, keepdim=True)
        self.count.mul_(decay)
        self.total.mul_(decay)
        old_means = self.total / self.count.clamp_min(1e-8)[:, None]
        merge_mass = self.count * counts / (self.count + counts).clamp_min(1e-8)
        corrections = (means - old_means) * merge_mass.sqrt()[:, None]
        self.scatter.mul_(decay).addmm_(residual.T, residual).addmm_(corrections.T, corrections)
        self.count.add_(counts)
        self.total.add_(totals)

    def fit(self):
        means = self.total / self.count.clamp_min(1e-8)[:, None]
        cov = self.scatter / self.count.sum().clamp_min(1)
        diag = cov.diagonal()
        diag.add_(0.16 * diag + 0.025 * diag.mean() + 0.0001)
        factor, _ = torch.linalg.cholesky_ex(cov)
        self.weight = torch.cholesky_solve(means.T.contiguous(), factor)
        self.bias = (-0.5 * (means * self.weight.T).sum(dim=1)).masked_fill(
            self.count < 4, -1e4
        )

    def scores(self, features):
        return features @ self.weight + self.bias

    def state_dict(self):
        return vars(self).copy()

    def load_state_dict(self, state):
        for key in vars(self):
            setattr(self, key, state[key])


class ScaleRegularized(Discriminant):
    def fit(self):
        """Shrink the correlation matrix instead of adding isotropic feature noise."""
        means = self.total / self.count.clamp_min(1e-8)[:, None]
        covariance = self.scatter / self.count.sum().clamp_min(1)
        scale = covariance.diagonal().clamp_min(1e-4).sqrt()
        covariance = covariance / scale[:, None] / scale
        covariance.diagonal().add_(0.35)
        factor, _ = torch.linalg.cholesky_ex(covariance)
        standardized_weight = torch.cholesky_solve((means / scale).T.contiguous(), factor)
        self.weight = standardized_weight / scale[:, None]
        self.bias = (-0.5 * (means * self.weight.T).sum(dim=1)).masked_fill(self.count < 4, -1e4)

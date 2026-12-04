"""Pooled class means and low-rank within-class covariance for feature replay."""

import torch

from .statistics import pooled_membership


class LandmarkStatistics:
    """Nyström covariance with diagonal residual, fit by pooled centered moments."""

    def __init__(self, classes, width, device, spread=1., log_space=False, rank=96):
        self.width = width
        self.count = torch.zeros(classes, device=device)
        self.mean = torch.zeros(classes, width, device=device)
        generator = torch.Generator(device='cpu').manual_seed(17)
        self.landmark = torch.randperm(width, generator=generator)[:rank].to(device)
        self.cross = torch.zeros(width, len(self.landmark), device=device)
        self.diag = torch.zeros(width, device=device)
        self.identity = torch.eye(len(self.landmark), device=device)
        self.spread = spread
        self.log_space = log_space

    def state_dict(self):
        return {'count': self.count, 'mean': self.mean, 'cross': self.cross, 'diag': self.diag}

    def load_state_dict(self, state):
        for name, value in state.items():
            getattr(self, name).copy_(value)

    @torch.no_grad()
    def add(self, features, membership):
        if self.log_space:
            features = (features + 0.30).clamp_min(0.13).log()
        membership = pooled_membership(membership)
        counts = membership.sum(0)
        total = self.count + counts
        included = membership.sum(1, keepdim=True)
        before = (features - membership @ self.mean) * included
        self.mean.add_((membership.T @ features - counts[:, None] * self.mean) / total.clamp_min(1)[:, None])
        after = features - membership @ self.mean
        self.cross.addmm_(before.T, after[:, self.landmark])
        self.diag.add_((before * after).sum(0))
        self.count.copy_(total)

    @torch.no_grad()
    def draw(self, size, eligible, rng, features=None, targets=None, membership=None):
        weights = (eligible & (self.count >= 16)).float()
        fallback = weights.sum() == 0
        weights[0].add_(fallback)
        labels = torch.multinomial(weights, size, replacement=True, generator=rng)
        dof = (self.count.sum() - (self.count > 0).sum()).clamp_min(1)
        cross = self.cross / dof
        covariance = cross[self.landmark]
        covariance = (covariance + covariance.T) * 0.5
        factor, _ = torch.linalg.cholesky_ex(covariance + 0.0005 * self.identity)
        projection = torch.linalg.solve_triangular(factor, cross.T, upper=False)
        residual = (self.diag / dof - projection.square().sum(0)).clamp_min_(0.0001)
        independent = torch.randn((size, self.width), device=weights.device, generator=rng)
        correlated = torch.randn((size, len(self.landmark)), device=weights.device, generator=rng)
        samples = self.mean[labels] + self.spread * (correlated @ projection + independent * residual.sqrt())
        if self.log_space:
            samples = samples.clamp(-2.04, 1.85).exp().sub_(0.30)
        return samples, labels, ~fallback


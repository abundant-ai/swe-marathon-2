"""Projected, shrunk class covariances for heteroskedastic routing."""

import torch
from torch import nn


class CovarianceCorrection(nn.Module):
    """A small quadratic log-likelihood correction to the linear discriminant."""

    def __init__(self, inputs, classes, dimension, generator):
        super().__init__()
        self.register_buffer("projection", torch.randn(inputs, dimension, generator=generator)
                             * inputs ** -0.5)
        self.register_buffer("raw_second", torch.zeros(classes, dimension, dimension))
        self.register_buffer("linear", torch.zeros(dimension, classes))
        self.register_buffer("quadratic", torch.zeros(dimension * dimension, classes))
        self.register_buffer("bias", torch.zeros(classes))
        self.register_buffer("center", torch.zeros(dimension))

    def update(self, features, labels, membership):
        projected = features @ self.projection
        products = (projected.unsqueeze(2) * projected.unsqueeze(1)).flatten(1)
        self.raw_second.flatten(1).addmm_(membership.T, products)

    def fit(self, counts, sums, strength=0.5):
        total = counts.sum().clamp_min(1)
        projected_sums = sums @ self.projection
        means = projected_sums / counts[:, None].clamp_min(1)
        self.center.copy_(projected_sums.sum(0) / total)
        within = self.raw_second - projected_sums.unsqueeze(2) * means.unsqueeze(1)
        shared = within.sum(0) / total
        diagonal = shared.diagonal()
        diagonal.add_(0.10 * diagonal.mean().clamp_min(1e-4))
        reliability = (strength * counts / (counts + 128))[:, None, None]
        per_class = shared.lerp(within / counts[:, None, None].clamp_min(1), reliability)
        factors, _ = torch.linalg.cholesky_ex(per_class)
        global_factor, _ = torch.linalg.cholesky_ex(shared)
        correction = torch.cholesky_inverse(factors) - torch.cholesky_inverse(global_factor)
        logdet = 2 * (factors.diagonal(dim1=-2, dim2=-1).log().sum(1)
                      - global_factor.diagonal().log().sum())
        means = means - self.center
        linear = (correction @ means.unsqueeze(2)).squeeze(2)
        self.linear.copy_(linear.T)
        self.quadratic.copy_((-0.5 * correction).flatten(1).T)
        self.bias.copy_((-0.5 * (linear * means).sum(1)) - 0.5 * logdet)

    def forward(self, features):
        projected = features @ self.projection - self.center
        products = (projected.unsqueeze(2) * projected.unsqueeze(1)).flatten(1)
        return products @ self.quadratic + projected @ self.linear + self.bias

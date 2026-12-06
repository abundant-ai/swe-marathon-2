"""Pooled within-class scatter and shrinkage discriminant scoring."""

import torch
from torch import nn

from .covariance import CovarianceCorrection


def factor_scatter(matrix):
    """Cholesky with a diagonal fallback for degenerate input streams."""
    factor, status = torch.linalg.cholesky_ex(matrix)
    if not bool(status):
        return factor
    diagonal = matrix.diagonal()
    scale = diagonal.abs().mean().clamp_min(1e-4)
    for jitter in (0.01, 0.1, 1.0):
        diagonal.add_(jitter * scale)
        factor, status = torch.linalg.cholesky_ex(matrix)
        if not bool(status):
            return factor
    return torch.diag(diagonal.clamp_min(1e-4).sqrt())


class Discriminant(nn.Module):
    """Batch-aggregated moments only; no samples or per-image embeddings."""

    def __init__(self, classes, dimension, shrinkage, cap, diagonal=False, quadratic=0.0,
                 mixture=0, generator=None, minimum_group=2, qda=0, qda_weight=0.5,
                 conditional=0, between=0.0, isotropic=False):
        super().__init__()
        self.shrinkage = shrinkage
        self.cap = cap
        self.diagonal = diagonal
        self.quadratic = quadratic
        self.mixture = mixture
        self.minimum_group = minimum_group
        self.qda_weight = qda_weight
        self.conditional = conditional
        self.between = between
        self.isotropic = isotropic
        self.qda = CovarianceCorrection(dimension, classes, qda, generator) if qda else None
        self.register_buffer("counts", torch.zeros(classes))
        self.register_buffer("sums", torch.zeros(classes, dimension))
        self.register_buffer("second", torch.zeros(dimension, dimension))
        self.register_buffer("coef", torch.zeros(dimension, classes))
        self.register_buffer("bias", torch.zeros(classes))
        if mixture:
            self.register_buffer("partitions", torch.randn(dimension, mixture, generator=generator)
                                 * (10 / dimension ** 0.5))
            self.register_buffer("component_sizes", torch.zeros(classes, mixture))
            self.register_buffer("component_sums", torch.zeros(classes * mixture, dimension))
            self.register_buffer("component_coef", torch.zeros(dimension, classes * mixture))
            self.register_buffer("component_bias", torch.zeros(classes, mixture))
        if quadratic:
            self.register_buffer("class_second", torch.zeros(classes, dimension))
            self.register_buffer("squared_coef", torch.zeros(dimension, classes))
            self.register_buffer("linear_adjustment", torch.zeros(dimension, classes))
            self.register_buffer("bias_adjustment", torch.zeros(classes))

    def update(self, features, labels):
        membership = labels[:, None] == torch.arange(len(self.counts), device=labels.device)
        group_counts = membership.sum(0)
        accepted = (group_counts >= self.minimum_group) & (self.counts < self.cap)
        membership = (membership & accepted).to(features.dtype)
        if self.mixture:
            incoming = membership.T @ features
            totals = (self.sums + incoming)[labels]
            denominator = self.counts[labels, None] + group_counts[labels, None]
            deviations = features - totals / denominator.clamp_min(1)
            coupling = (deviations @ self.partitions).softmax(1) * 0.93 + 0.07 / self.mixture
            responsibility = (membership[:, :, None] * coupling[:, None, :]).flatten(1)
            self.component_sizes.add_(responsibility.sum(0).view_as(self.component_sizes))
            self.component_sums.addmm_(responsibility.T, features)
        self.counts.add_(group_counts * accepted)
        self.sums.addmm_(membership.T, features)
        selected = features * membership.sum(1, keepdim=True)
        self.second.addmm_(selected.T, selected)
        if self.quadratic:
            self.class_second.addmm_(membership.T, features.square())
        if self.qda is not None:
            self.qda.update(features, labels, membership)
        return group_counts

    def fit(self):
        denominator = self.counts.clamp_min(1)
        means = self.sums / denominator[:, None]
        total = self.counts.sum().clamp_min(1)
        global_mean = self.sums.sum(0) / total
        centered = means - global_mean
        pooled = torch.addmm(self.second, self.sums.T, means, alpha=-1) / total
        if self.between:
            weighted = centered * self.counts[:, None]
            pooled.addmm_(centered.T, weighted, alpha=self.between / float(total))
        diagonal = pooled.diagonal()
        residual = diagonal.clone().clamp_min(1e-5)
        floor = diagonal.mean().clamp_min(1e-4)
        regularizer = 0.50 * (floor + residual) if self.diagonal else floor
        diagonal.add_(self.shrinkage * regularizer)
        if self.isotropic:
            factor = torch.diag(floor.sqrt().expand_as(diagonal))
        else:
            factor = factor_scatter(pooled)
        self.coef.copy_(torch.cholesky_solve(centered.T.contiguous(), factor))
        self.bias.copy_(-(self.coef.T * means).sum(1) * 0.5
                        -(self.coef.T * global_mean).sum(1) * 0.5)
        if self.conditional:
            split = self.conditional
            base = torch.cholesky_solve(centered[:, :split].T.contiguous(), factor[:split, :split].contiguous())
            self.coef[:split].sub_(base)
            midpoint = 0.5 * (means + global_mean)
            self.bias.add_((base.T * midpoint[:, :split]).sum(1))
        if self.mixture:
            prior = 96 / self.mixture
            sizes = self.component_sizes + prior
            gaussians = (self.component_sums.reshape(len(means), self.mixture, -1)
                         + prior * means[:, None, :]) / sizes[:, :, None]
            center = self.sums.sum(0) / total
            flat = gaussians.flatten(0, 1)
            self.component_coef.copy_(torch.cholesky_solve((flat - center).T.contiguous(), factor))
            intercept = (-0.5 * (self.component_coef.T * (flat + center)).sum(1)).reshape_as(sizes)
            temperature = 3.0
            log_mass = (sizes / sizes.sum(1, keepdim=True)).log()
            self.component_bias.copy_(intercept + temperature * log_mass)
        if self.quadratic:
            variance = (self.class_second / denominator[:, None] - means.square()).clamp_min(0)
            reliability = (self.counts / (self.counts + 256))[:, None] * 0.8
            relative = (1 + reliability * (variance / residual - 1)).clamp(0.5, 3)
            scale = self.quadratic / (residual * residual.numel())
            adjustment = (relative.reciprocal() - 1) * scale
            self.squared_coef.copy_((-0.5 * adjustment).T)
            self.linear_adjustment.copy_((means * adjustment).T)
            self.bias_adjustment.copy_((-0.5 * (means.square() * adjustment +
                                                relative.log() * scale * residual)).sum(1))
        if self.qda is not None:
            self.qda.fit(self.counts, self.sums)

    def forward(self, features):
        scores = features @ self.coef + self.bias
        if self.mixture:
            mixtures = (features @ self.component_coef).reshape(-1, len(self.counts), self.mixture)
            mixture_score = 3.0 * ((mixtures + self.component_bias) / 3.0).logsumexp(2)
            scores = scores.lerp(mixture_score, 0.7)
        if self.quadratic:
            scores = (scores + features.square() @ self.squared_coef
                      + features @ self.linear_adjustment + self.bias_adjustment)
        if self.qda is not None:
            scores = scores + self.qda_weight * self.qda(features)
        return scores.masked_fill(self.counts == 0, 0 if self.conditional else -1e4)

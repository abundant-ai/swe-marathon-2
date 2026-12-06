"""A weight-only fallback for calls too small to estimate class moments."""

import torch
from torch.nn import functional as F


class SparseReadout:
    def __init__(self, width, classes, device, seed):
        rank = min(96, max(1, width // 4))
        generator = torch.Generator(device=device).manual_seed((seed + 11467) % (2**63))
        self.projection = torch.randn(width, rank, device=device, generator=generator)
        self.weight = F.normalize(torch.randn(classes, rank, device=device, generator=generator))
        self.exposures = torch.zeros(classes, device=device, dtype=torch.long)

    def _embedding(self, features):
        centered = features - features.mean(dim=1, keepdim=True)
        return F.normalize(F.gelu(F.normalize(centered) @ self.projection))

    def update(self, features, membership):
        """Optimize cosine similarity by updating only the target class weights."""
        vectors = self._embedding(features)
        counts = membership.sum(dim=0)
        with torch.enable_grad():
            weight = self.weight.detach().requires_grad_()
            similarity = vectors @ F.normalize(weight).T
            loss = (F.softplus(1. - 3. * similarity) * membership).sum() / len(features)
            delta, = torch.autograd.grad(loss, weight)
        self.weight = F.normalize(self.weight - 0.24 * delta)
        self.exposures.add_(counts.long())

    def merge(self, features, scores, statistics):
        """Calibrate the fallback to the linear scores using overlapping classes."""
        fitted = statistics.bias > -1e4
        use_sparse = (self.exposures > 0) & ~fitted
        vectors = self._embedding(features)
        cosine = vectors @ self.weight.T
        if not bool(fitted.any()):
            return cosine.masked_fill(~use_sparse, -1e4)
        means = statistics.total / statistics.count.clamp_min(1e-8)[:, None]
        anchors = vectors @ self._embedding(means).T
        mass = fitted.sum()
        anchor_center = (anchors * fitted).sum(dim=1, keepdim=True) / mass
        score_center = (scores * fitted).sum(dim=1, keepdim=True) / mass
        anchor_scale = (((anchors - anchor_center).square() * fitted).sum(dim=1, keepdim=True) / mass).sqrt()
        score_scale = (((scores - score_center).square() * fitted).sum(dim=1, keepdim=True) / mass).sqrt()
        mapped = score_center + (cosine - anchor_center) * score_scale.clamp_min(1.) / anchor_scale.clamp_min(0.08)
        return torch.where(use_sparse, mapped, scores)

    def state_dict(self):
        return vars(self).copy()

    def load_state_dict(self, state):
        for key in vars(self):
            setattr(self, key, state[key].to(self.weight.device))

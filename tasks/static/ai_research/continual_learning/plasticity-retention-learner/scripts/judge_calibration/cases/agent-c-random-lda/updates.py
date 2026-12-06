"""Update rules that are independent of the stream driver and checkpoint IO."""

import torch
from torch import nn
from torch.nn import functional as F


def fit_due(head, labels, frontier, examples, last_fit, new_class, final_fit):
    """Fit quickly during enrollment; refit less often after initial learning."""
    count = head.counts[frontier]
    interval = 256 if count < 512 else 2048
    return (new_class or examples - last_fit >= interval
            or (final_fit and bool((head.counts[labels] >= head.cap).all())))


class SmallBatchHead(nn.Module):
    """Parameter-only fallback when too few same-class images arrive together.

    Optimize normalized directions with a positive-class cosine objective.
    No single-image embedding or optimizer moment is saved.
    """

    def __init__(self, classes, dimension, generator, hidden=0):
        super().__init__()
        if hidden:
            projection = torch.randn(dimension, hidden, generator=generator) * dimension ** -0.5
        else:
            projection = None
        self.register_buffer("projection", projection)
        initial = F.normalize(torch.randn(classes, hidden or dimension, generator=generator), dim=1)
        self.directions = nn.Parameter(initial, requires_grad=False)
        self.register_buffer("updates", torch.zeros(classes))

    def _hidden(self, embeddings):
        centered = embeddings - embeddings.mean(1, keepdim=True)
        if self.projection is not None:
            centered = (centered @ self.projection).tanh()
        return F.normalize(centered, dim=1)

    def update(self, embeddings, labels, missing, keep):
        target = self._hidden(embeddings) * keep[:, None]
        selected = (labels[:, None] == torch.arange(len(self.updates), device=labels.device))
        selected = (selected & keep[:, None] & missing).to(target.dtype)
        counts = selected.sum(0)
        gradients = selected.T @ target
        rate = (counts / (self.updates + counts).clamp_min(1)).clamp_max(0.30)
        tuned = F.normalize(self.directions + rate[:, None] * gradients / counts.clamp_min(1)[:, None], dim=1)
        self.directions.copy_(torch.where(counts[:, None] > 0, tuned, self.directions))
        self.updates.add_(counts)

    def forward(self, embeddings):
        return self._hidden(embeddings) @ self.directions.T

    def merge(self, embeddings, logits, seen):
        other = self(embeddings)
        weights = seen.to(logits.dtype)
        denominator = weights.sum().clamp_min(1)
        center = (logits * weights).sum(1, keepdim=True) / denominator
        reference = (other * weights).sum(1, keepdim=True) / denominator
        fallback = center + 24 * (other - reference)
        scores = torch.where(seen, logits, fallback)
        return scores.masked_fill(~(seen | (self.updates > 0)), -1e4)

"""Common-scale angular discrimination for a disjoint label stream."""

from dataclasses import dataclass
import math

import torch
from torch.nn import functional as F


@dataclass(frozen=True)
class UpdateRule:
    positive_margin: float = 0.42
    local_margin: float = 0.15
    local_weight: float = 0.70
    global_rank: float = 1.0
    past_rank: float = 0.08
    global_margin: float = 0.10
    rank_temperature: float = 14.0
    hard: int = 4
    anchor_weight: float = 0.6
    intercept_anchor: float = 0.0
    smooth_competition: bool = False
    early_margin: float = 0.0
    early_examples: float = 1800.0
    trust_radius: float = 0.0
    offset_radius: float = 0.0
    salient_anchor: float = 0.0

    def loss(self, scores, labels, target, present, seen, weight, anchor, visits=None):
        correct = scores.gather(1, labels[:, None])
        threshold = self.positive_margin
        if self.early_margin and visits is not None:
            age = visits[labels, None].float() / self.early_examples
            threshold = threshold + self.early_margin * (-age).exp()
        positive = (F.softplus(14 * (threshold - scores)) * target).sum(dim=1).mean()
        local = F.softplus(14 * (scores - correct + self.local_margin)) * (~target & present)
        local = local.sum(dim=1).mean() / (present.sum() - 1).clamp_min(1)
        loss = positive + self.local_weight * local
        if not (self.global_rank or self.past_rank):
            return loss
        old = seen & ~present
        maxima = scores.masked_fill(~old, -10.).topk(min(self.hard, scores.shape[1]), dim=1).values
        if self.smooth_competition:
            maxima = ((self.rank_temperature * maxima).logsumexp(1, keepdim=True)
                      - math.log(maxima.shape[1])) / self.rank_temperature
        increase = F.softplus(self.rank_temperature * (maxima.detach() - correct + self.global_margin))
        decrease = F.softplus(self.rank_temperature * (maxima - correct.detach() + 0.08))
        original = F.normalize(anchor, dim=1)
        movement = (F.normalize(weight, dim=1) - original).square()
        if self.salient_anchor:
            importance = (original.abs() * math.sqrt(weight.shape[1])).clamp_max(4.0)
            movement = movement * (1.0 + self.salient_anchor * importance)
        movement = movement.sum(dim=1)
        retention = self.anchor_weight * (movement * old).sum()
        if self.intercept_anchor:
            retention = retention + self.intercept_anchor * ((weight[:, -1] - anchor[:, -1]).square() * old).sum()
        return loss + self.global_rank * increase.mean() + self.past_rank * (decrease.mean() + retention)

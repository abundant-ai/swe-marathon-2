"""How the classes compete at prediction time.

A class is described by two things: where the image's features lie relative to
the class's mean features, and which side of the class's fitted row they fall
on. Neither alone is good enough. The mean carries no task history and is
available from the class's first batch, but it cannot express the fine
distinction a fitted row can; the fitted row is the better discriminator inside
a task, but its raw score is not on a scale that can be compared with a row
fitted in another task.

Every rule below returns one score per class for each row of features, larger
meaning more likely. They live here, apart from the learner, so that each can be
read and exercised on its own; `SCORERS` is the register the learner dispatches
through. Only `blend` is used by the shipped configuration -- the rest are kept
because the report measures them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import torch


def ranks(values: torch.Tensor) -> torch.Tensor:
    """Return each class's place in each row's ordering, 0 for the best."""
    order = torch.argsort(values, dim=1, descending=True)
    places = torch.empty_like(order)
    places.scatter_(
        1, order, torch.arange(values.shape[1], device=values.device).expand_as(order)
    )
    return places


def unit_length(values: torch.Tensor) -> torch.Tensor:
    """Return each row of a matrix scaled to unit length."""
    return values / values.norm(dim=1, keepdim=True).clamp_min(1e-6)


@dataclass
class ScoreContext:
    """Everything a score rule may read.

    Attributes:
        features: Feature vectors of the batch, shape (batch, feature_dim).
        rows: The classes that have arrived, in index order.
        weight: The classifier weight rows of every class.
        bias: The classifier bias of every class.
        statistics: The learner's accumulated statistics.
        settings: The learner's configuration.
        groups: Callable returning the positions of rows that arrived together.
    """

    features: torch.Tensor
    rows: torch.Tensor
    weight: torch.Tensor
    bias: torch.Tensor
    statistics: object
    settings: object
    groups: Callable[[torch.Tensor], list[torch.Tensor]]

    def row_scores(self) -> torch.Tensor:
        """The batch's score under each fitted row of the arrived classes."""
        return self.features @ self.weight[self.rows].t() + self.bias[self.rows]

    def centres(self) -> torch.Tensor:
        """The mean feature of each arrived class."""
        return self.statistics.features.class_means(self.rows)

    def average_feature_offset(self) -> torch.Tensor:
        """How strongly each class's mean feature answers the average image.

        Some classes' mean features resemble almost any image; the cosine to
        them is high whatever is shown. Subtracting that part leaves how much
        more the image answers this class than the average image does.
        """
        average = unit_length(self.statistics.features.feature_mean()[None, :])
        return (average @ self.centre_units().t()).flatten()

    def centred_features(self) -> torch.Tensor:
        """The batch's features with the stream's average feature taken out."""
        return self.features - self.statistics.features.feature_mean()

    def centred_centres(self) -> torch.Tensor:
        """Each class's mean feature with the stream's average taken out."""
        return self.centres() - self.statistics.features.feature_mean()

    def feature_units(self) -> torch.Tensor:
        """The batch's features, each scaled to unit length."""
        return unit_length(self.features)

    def row_units(self) -> torch.Tensor:
        """The fitted row of each arrived class, scaled to unit length."""
        return unit_length(self.weight[self.rows])

    def centre_units(self) -> torch.Tensor:
        """The mean feature of each arrived class, scaled to unit length."""
        return unit_length(self.centres())

    def task_groups(self) -> list[torch.Tensor]:
        """The positions of rows that arrived in the same task."""
        return self.groups(self.rows)

    def per_class_weight(self, recent: float, older: float) -> torch.Tensor:
        """One blend weight per class: `recent` for the newest task's classes.

        Args:
            recent: Weight on the fitted row for classes of the latest task.
            older: Weight on the fitted row for every earlier class.

        Returns:
            One weight per arrived class, in the order of rows.
        """
        weight = torch.full(
            (len(self.rows),), older, dtype=self.features.dtype, device=self.features.device
        )
        groups = self.task_groups()
        if groups:
            weight[groups[-1]] = recent
        return weight


def raw(context: ScoreContext) -> torch.Tensor:
    """The fitted row's own score, with no attempt at a common scale."""
    return context.row_scores()


def standardized(context: ScoreContext) -> torch.Tensor:
    """The row score measured against a running mean and spread of itself."""
    values = context.row_scores()
    stats = context.statistics.rows_score
    return (values - stats.mean[context.rows]) / stats.spread(
        context.rows, context.settings.score_floor
    )


def calibrated(context: ScoreContext) -> torch.Tensor:
    """The row score measured against how it answers the other classes' images."""
    values = context.row_scores()
    stats = context.statistics.background
    return (values - stats.mean[context.rows]) / stats.spread(
        context.rows, context.settings.score_floor
    )


def own(context: ScoreContext) -> torch.Tensor:
    """The row score measured against the class's own response."""
    return context.statistics.own.centred(
        context.rows, context.row_scores(), context.settings.score_floor
    )


def proto_bias(context: ScoreContext) -> torch.Tensor:
    """The row score with each class's own mean feature taken out of it."""
    centres = context.centres()
    return context.row_scores() - (centres * context.weight[context.rows]).sum(dim=1)[None, :]


def prototype(context: ScoreContext) -> torch.Tensor:
    """Negative squared distance from the image to each class's mean feature."""
    difference = context.features[:, None, :] - context.centres()[None, :, :]
    return -difference.square().sum(dim=2)


def whitened(context: ScoreContext) -> torch.Tensor:
    """That distance with every feature divided by its stream-wide spread."""
    spread = context.statistics.features.feature_spread(context.settings.score_floor)
    difference = (context.features[:, None, :] - context.centres()[None, :, :]) / spread
    return -difference.square().sum(dim=2)


def within(context: ScoreContext) -> torch.Tensor:
    """That distance with every feature divided by the class's own spread."""
    spread = context.statistics.features.class_variances(context.rows).clamp_min(
        context.settings.score_floor**2
    )
    difference = (context.features[:, None, :] - context.centres()[None, :, :]) / spread.sqrt()
    return -difference.square().sum(dim=2)


def pooled(context: ScoreContext) -> torch.Tensor:
    """That distance with a spread pooled over all the classes that arrived."""
    stats = context.statistics.features
    counts = stats.class_count[context.rows]
    pool = (stats.class_variances(context.rows) * counts[:, None]).sum(dim=0) / (
        counts.sum().clamp_min(1)
    )
    spread = pool.clamp_min(context.settings.score_floor**2).sqrt()
    difference = (context.features[:, None, :] - context.centres()[None, :, :]) / spread
    return -difference.square().sum(dim=2)


def cosine(context: ScoreContext) -> torch.Tensor:
    """Angle between the image's features and each class's mean feature."""
    return context.feature_units() @ context.centre_units().t()


def offset_cosine(context: ScoreContext) -> torch.Tensor:
    """The class-mean cosine with each class's answer to the average image
    taken out of it."""
    return cosine(context) - context.average_feature_offset()[None, :]


def offset_blend(context: ScoreContext) -> torch.Tensor:
    """The blend built on the offset class-mean cosine."""
    weight = context.settings.blend_weight
    return (1 - weight) * offset_cosine(context) + weight * row_cosine(context)


def centre_cosine(context: ScoreContext) -> torch.Tensor:
    """The same angle after the stream's average feature is taken out of both.

    Features share a large component that says nothing about which class an
    image belongs to; removing it leaves the part that does.
    """
    return unit_length(context.centred_features()) @ unit_length(
        context.centred_centres()
    ).t()


def row_cosine(context: ScoreContext) -> torch.Tensor:
    """Angle between the image's features and each class's fitted row."""
    return context.feature_units() @ context.row_units().t()


def row_centred(context: ScoreContext) -> torch.Tensor:
    """The row cosine with its own average over classes taken out."""
    values = row_cosine(context)
    return values - values.mean(dim=1, keepdim=True)


def proj(context: ScoreContext) -> torch.Tensor:
    """Negative distance in the space the fitted rows span."""
    weight = context.weight[context.rows]
    projected = context.features @ weight.t()
    centres = context.centres() @ weight.t()
    return -(projected[:, None, :] - centres[None, :, :]).square().sum(dim=2)


def proj_cosine(context: ScoreContext) -> torch.Tensor:
    """The same, with unit-length features and rows."""
    weight = unit_length(context.weight[context.rows])
    projected = context.feature_units() @ weight.t()
    centres = context.centre_units() @ weight.t()
    return -(projected[:, None, :] - centres[None, :, :]).square().sum(dim=2)


def multiproto(context: ScoreContext) -> torch.Tensor:
    """Angle to the nearest of several mean features kept per class."""
    bank = context.statistics.prototypes.centres[context.rows]
    return torch.einsum("bd,knd->bkn", context.feature_units(), unit_length(bank)).max(dim=2).values


def margin(context: ScoreContext) -> torch.Tensor:
    """How far a row's answer for the image stands above its answer for the
    strongest mean feature of any other class."""
    known = context.statistics.arrived
    if known.numel() < 2:
        return torch.zeros(
            context.features.shape[0], len(context.rows), device=context.features.device
        )
    present = torch.searchsorted(known, context.rows)
    spot = torch.arange(len(context.rows), device=context.rows.device)
    response = (
        context.statistics.features.class_means(known) @ context.weight[context.rows].t()
        + context.bias[context.rows]
    )
    response[present, spot] = -1e4
    return context.row_scores() - response.max(dim=0).values[None, :]


def proto_task(context: ScoreContext) -> torch.Tensor:
    """The class-mean cosine plus the row's log-probability inside its own task."""
    values = cosine(context).clone()
    raw_scores = context.row_scores()
    for group in context.task_groups():
        values[:, group] = values[:, group] + torch.log_softmax(raw_scores[:, group], dim=1)
    return values


def _blend(context: ScoreContext, weight: float, row_part: torch.Tensor) -> torch.Tensor:
    """The two halves combined, `weight` of the total on the fitted-row half."""
    return (1 - weight) * cosine(context) + weight * row_part


def blend(context: ScoreContext) -> torch.Tensor:
    """Weighted average of the class-mean cosine and the row cosine."""
    return _blend(context, context.settings.blend_weight, row_cosine(context))


def blend_light(context: ScoreContext) -> torch.Tensor:
    """The same average with a quarter of the weight on the fitted row."""
    return _blend(context, 0.25, row_cosine(context))


def blend_heavy(context: ScoreContext) -> torch.Tensor:
    """The same average with three quarters of the weight on the fitted row."""
    return _blend(context, 0.75, row_cosine(context))


def blend_forty(context: ScoreContext) -> torch.Tensor:
    """The same average with two fifths of the weight on the fitted row."""
    return _blend(context, 0.4, row_cosine(context))


def blend_sixty(context: ScoreContext) -> torch.Tensor:
    """The same average with three fifths of the weight on the fitted row."""
    return _blend(context, 0.6, row_cosine(context))


def blend_recent(context: ScoreContext) -> torch.Tensor:
    """The average, leaning on the fitted row for the newest task's classes.

    The fitted row is the better discriminator inside the task being taught,
    where it was fitted against exactly those classes; the class mean is the
    safer one for every earlier class, where the row was fitted against
    different classes and answers images of this one by accident.
    """
    weight = context.per_class_weight(
        context.settings.blend_weight, context.settings.blend_weight_older
    )
    return (1 - weight) * cosine(context) + weight * row_cosine(context)


def centre_blend(context: ScoreContext) -> torch.Tensor:
    """The blend with the stream's average feature taken out of both halves."""
    centred = centre_cosine(context)
    rows_unit = context.row_units()
    weight = context.settings.blend_weight
    return (1 - weight) * centred + weight * (
        unit_length(context.centred_features()) @ rows_unit.t()
    )


def blend_mul(context: ScoreContext) -> torch.Tensor:
    """The class-mean cosine scaled by how far the image is on the row's side."""
    return cosine(context) * (0.5 + 0.5 * row_cosine(context))


def blend_own(context: ScoreContext) -> torch.Tensor:
    """The class-mean cosine averaged with the class's own-response z-score."""
    return _blend(
        context, context.settings.blend_weight, torch.tanh(0.5 * own(context))
    )


def blend_margin(context: ScoreContext) -> torch.Tensor:
    """The class-mean cosine averaged with the row's margin."""
    return _blend(context, 0.5, torch.tanh(0.5 * margin(context)))


def rank_blend(context: ScoreContext) -> torch.Tensor:
    """The two halves combined by adding the classes' places, not their scores."""
    places = ranks(cosine(context)) + context.settings.blend_weight * ranks(
        row_cosine(context)
    )
    return -places


SCORERS: dict[str, Callable[[ScoreContext], torch.Tensor]] = {
    "raw": raw,
    "standardized": standardized,
    "calibrated": calibrated,
    "own": own,
    "proto_bias": proto_bias,
    "prototype": prototype,
    "whitened": whitened,
    "within": within,
    "pooled": pooled,
    "cosine": cosine,
    "offset_cosine": offset_cosine,
    "offset_blend": offset_blend,
    "centre_cosine": centre_cosine,
    "centre_blend": centre_blend,
    "row_cosine": row_cosine,
    "row_centred": row_centred,
    "proj": proj,
    "proj_cosine": proj_cosine,
    "multiproto": multiproto,
    "margin": margin,
    "proto_task": proto_task,
    "blend": blend,
    "blend_light": blend_light,
    "blend_forty": blend_forty,
    "blend_sixty": blend_sixty,
    "blend_heavy": blend_heavy,
    "blend_recent": blend_recent,
    "blend_mul": blend_mul,
    "blend_own": blend_own,
    "blend_margin": blend_margin,
    "rank_blend": rank_blend,
}

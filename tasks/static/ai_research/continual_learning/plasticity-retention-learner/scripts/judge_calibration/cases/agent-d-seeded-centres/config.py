"""Hyperparameters of the learner, and the policies that decide when each part moves.

Every number the learner uses is here, so an experiment can vary one of them
and a checkpoint can record the whole set.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields


@dataclass
class LearnerConfig:
    """Settings chosen by experiment on development streams.

    Attributes:
        arch: Name of the trunk architecture in networks.TRUNKS.
        width: Base channel width of the trunk.
        trunk_count: How many independently initialised trunks to stack; their
            features are concatenated.
        head_steps: Gradient steps taken on the head per observe call.
        head_lr: Adam step size for the classifier rows.
        head_wd: Weight decay applied to the classifier rows.
        trunk_lr: Adam step size for the trunk while it is being trained.
        trunk_wd: Weight decay applied to the trunk.
        trunk_freeze_after: Stop training the trunk once the first task that
            brings several classes at a time has been recognised, or after
            this many batches, whichever happens first. Zero means never.
        aug_copies: Augmented copies of a batch computed once and shared by
            the head steps, so the trunk is run once per copy rather than once
            per step.
        augment: Whether to shift and flip each image at all.
        strong_augment: Whether to use a random resized crop and a colour jitter
            instead of a small shift.
        tta_views: Number of fixed views of an image whose scores are averaged
            at prediction. One means no averaging.
        aug_pad: Pixels of reflection padding before a random crop.
        loss: "restricted" fits the batch's classes against each other only;
            "full" fits them against every class seen so far.
        class_score: How classes compete at prediction. "raw" compares the
            classifier rows directly; "standardized" divides each class's row
            score by the running spread of that score; "prototype" compares
            the distance from the image's features to each class's mean
            features; "whitened" is that distance with every feature divided
            by its stream-wide spread; "cosine" compares the angle between
            the features and each class mean; "proto_bias" centres each row
            on its class mean; "calibrated" divides each row's score by the
            running mean and spread of that row measured on the images of
            every class but its own.
        score_floor: Smallest spread used when standardizing.
        stat_decay: Decay of the running per-class score statistics.
        new_class_gap: A class arriving within this many batches of the
            previous arrival marks a task that brings several classes at once.
    """

    arch: str = "cnn3"
    loss: str = "restricted"
    width: int = 64
    trunk_count: int = 1
    head_steps: int = 3
    head_lr: float = 3e-2
    head_wd: float = 0.0
    trunk_lr: float = 1e-3
    trunk_wd: float = 0.0
    trunk_freeze_after: int = 0
    trunk_steps: int = 4
    gap_multiple: float = 6.0
    gap_floor: int = 100
    aug_copies: int = 2
    aug_pad: int = 4
    augment: bool = True
    strong_augment: bool = False
    tta_views: int = 4
    class_score: str = "blend"
    score_floor: float = 1e-3
    stat_decay: float = 0.99
    new_class_gap: int = 200
    prototype_groups: int = 4
    blend_weight: float = 0.6
    blend_weight_older: float = 0.25
    prototype_negative: float = 0.0
    unit_features: bool = False

    def to_dict(self) -> dict:
        """Return the settings as plain values for a checkpoint."""
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict) -> "LearnerConfig":
        """Rebuild settings written by to_dict."""
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in values.items() if k in known})

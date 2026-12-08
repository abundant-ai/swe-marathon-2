"""Online augmentation and losses. No training tensors escape a call."""

from __future__ import annotations

from typing import TYPE_CHECKING

import torch
from torch.nn import functional

from plasticity_retention_learner.weight_ops import update_rows

if TYPE_CHECKING:
    from plasticity_retention_learner import Learner

MASKED = -10000.0


def augment(inputs: torch.Tensor, generator: torch.Generator) -> torch.Tensor:
    """Scale, mirror, shift and brighten every image by its own random amounts.

    Args:
        inputs: Images in [0, 1], shape (batch, channels, height, width).
        generator: Source of the random amounts, on the device of the images.

    Returns:
        Augmented images in [0, 1] of the same shape.
    """
    batch, _, height, width = inputs.shape
    random = torch.rand((batch, 5), device=inputs.device, generator=generator)
    theta = inputs.new_zeros(batch, 2, 3)
    scale = 0.82 + 0.25 * random[:, 0]
    theta[:, 0, 0] = torch.where(random[:, 1] < 0.5, scale, -scale)
    theta[:, 1, 1] = scale
    theta[:, :, 2] = 0.32 * (random[:, 2:4] - 0.5)
    size = (batch, inputs.shape[1], height, width)
    grid = functional.affine_grid(theta, size, align_corners=False)
    images = functional.grid_sample(
        inputs, grid, padding_mode="reflection", align_corners=False
    )
    return (images + 0.20 * (random[:, 4, None, None, None] - 0.5)).clamp(0, 1)


def strange(images: torch.Tensor, generator: torch.Generator) -> torch.Tensor:
    """Make images unlike those of the current classes out of a batch of them.

    Every image is blended with another one of the batch, and half of the
    results have their brightness inverted.

    Args:
        images: Images in [0, 1], shape (batch, channels, height, width).
        generator: Source of the random amounts, on the device of the images.

    Returns:
        Blended images in [0, 1] of the same shape.
    """
    batch = images.shape[0]
    order = torch.randperm(batch, device=images.device, generator=generator)
    random = torch.rand((batch, 2), device=images.device, generator=generator)
    share = (0.3 + 0.4 * random[:, 0])[:, None, None, None]
    blended = share * images + (1 - share) * images[order]
    invert = (random[:, 1] < 0.5)[:, None, None, None]
    return torch.where(invert, 1 - blended, blended)


def slowed(scores: torch.Tensor, active: torch.Tensor, rate: float) -> torch.Tensor:
    """Scale the gradient that reaches the columns of inactive classes.

    Args:
        scores: Class scores, shape (batch, classes).
        active: Boolean mask of the classes of the current batch, shape (classes,).
        rate: Fraction of the gradient that the other columns pass on.

    Returns:
        Scores with the same values and a reduced gradient on inactive columns.
    """
    detached = scores.detach()
    return torch.where(active, scores, detached + rate * (scores - detached))


def encode(
    learner: Learner, inputs: torch.Tensor, labels: torch.Tensor
) -> tuple[torch.Tensor, torch.Tensor | float, torch.Tensor | float]:
    """Encode one augmented view, and a second one for the contrastive loss.

    After the warm-up this also takes one step of the translator, on the
    anchor's and the encoder's features of the first view and of blends
    made from it.

    Args:
        learner: The learner being trained.
        inputs: Images in [0, 1], shape (batch, channels, height, width).
        labels: Their class indices, shape (batch,).

    Returns:
        The features of the first view; the contrastive loss between the two
        views, which is 0.0 when only one view is made; and one minus the mean
        cosine between the features and those of the anchor encoder, which is
        0.0 during the warm-up.
    """
    config = learner.config
    network = learner.network
    images = augment(inputs, learner.generator) if config["augment"] else inputs
    use_contrast = bool(config["contrast"])
    contrast_loss = 0.0
    drift = 0.0
    with learner.precision():
        if use_contrast:
            images = torch.cat((images, augment(inputs, learner.generator)))
        features = network.encoder(images.contiguous(memory_format=torch.channels_last))
        if use_contrast:
            features, other_view = features.chunk(2)
            first = functional.normalize(network.contrast(features).float(), dim=1)
            second = functional.normalize(network.contrast(other_view).float(), dim=1)
            similarity = (first @ second.T).float() * 10.0
            pairs = torch.arange(labels.numel(), device=labels.device)
            contrast_loss = (
                functional.cross_entropy(similarity, pairs)
                + functional.cross_entropy(similarity.T, pairs)
            ) * 0.5
        if learner.settled and (config["hold"] or learner.translator is not None):
            first_view = images[: labels.numel()]
            with torch.no_grad():
                earlier = learner.anchor(
                    first_view.contiguous(memory_format=torch.channels_last)
                )
            drift = (1 - (features.float() * earlier.float()).sum(1)).mean()
            if learner.translator is not None:
                odd = strange(first_view.float(), learner.generator).contiguous(
                    memory_format=torch.channels_last
                )
                with torch.no_grad():
                    odd_earlier = learner.anchor(odd)
                    odd_now = network.encoder(odd)
                source = torch.cat((earlier, odd_earlier))
                target = torch.cat((features.detach(), odd_now))
                moved = learner.translator(source)
                gap = (1 - (moved * target.float()).sum(1)).mean()
                gap.backward()
                learner.translator_optimizer.step()
                learner.translator_optimizer.zero_grad(set_to_none=True)
    return features, contrast_loss, drift


def replay_loss(
    learner: Learner,
    scores: torch.Tensor,
    fake: torch.Tensor,
    labels: torch.Tensor,
    fake_labels: torch.Tensor,
    active: torch.Tensor,
) -> torch.Tensor:
    """Let incoming and generated examples compete over every class seen.

    Args:
        learner: The learner being trained.
        scores: Training scores of the incoming examples, shape (batch, classes).
        fake: Generated feature vectors of earlier classes, already transformed.
        labels: Class indices of the incoming examples.
        fake_labels: Class indices of the generated vectors.
        active: Boolean mask of the classes of the current batch.

    Returns:
        The weighted loss of both groups, before the replay weight is applied.
    """
    config = learner.config
    fake_scores = learner.network.score(fake, training=True)
    joint_scores = torch.cat((scores, fake_scores))
    rate = config["replay_old_rate"]
    if rate != 1:
        joint_scores = slowed(joint_scores, active, rate)
    joint_scores = joint_scores.masked_fill(~learner.seen, MASKED)
    joint_labels = torch.cat((labels, fake_labels))
    real_mass = config["replay_real_mass"]
    if config["balance"]:
        old_count = (learner.seen & ~active).sum().clamp_min(1)
        class_ratio = old_count / active.sum().clamp_min(1)
        log_prior = (class_ratio * (real_mass / (1 - real_mass))).log().clamp_min(0)
        joint_scores = joint_scores + active * (config["balance"] * log_prior)
    if config["replay_fake_margin"]:
        margin = functional.one_hot(joint_labels, learner.spec.n_outputs)
        margin = margin * config["replay_fake_margin"]
        margin[: labels.numel()].zero_()
        joint_scores = joint_scores - margin
    joint_losses = functional.cross_entropy(
        joint_scores, joint_labels, reduction="none"
    )
    real_losses, fake_losses = joint_losses.split((labels.numel(), fake_labels.numel()))
    return real_mass * real_losses.mean() + (1 - real_mass) * fake_losses.mean()


def train_batch(learner: Learner, inputs: torch.Tensor, labels: torch.Tensor) -> None:
    """Train the learner on one batch.

    Marks the labels as seen, ends the warm-up when it is over, trains the
    replay generator after the warm-up, and then takes one step of the encoder
    and the readout rows on the classification, contrastive and drift losses.

    Args:
        learner: The learner being trained.
        inputs: Images in [0, 1], shape (batch, channels, height, width).
        labels: Their class indices, shape (batch,).
    """
    config = learner.config
    network = learner.network
    active = torch.zeros_like(learner.seen).scatter_(0, labels, True)
    learner.seen.logical_or_(active)
    if not learner.settled:
        burn = config["burn_examples"]
        burned = burn and learner.examples >= burn
        if burned or int(learner.seen.sum()) > config["warm_classes"]:
            learner.settled = True
    if learner.settled:
        learner.hold_encoder(active)

    features, contrast_loss, drift = encode(learner, inputs, labels)
    fake = fake_labels = None
    if learner.replay is not None and learner.settled:
        learner.replay.on_new_labels(active)
        fake, fake_labels = learner.replay.step(learner, features, labels)
    with learner.precision():
        if fake is None:
            features = network.transform(features)
        else:
            transformed = network.transform(torch.cat((features, fake)))
            features, fake = transformed.split((features.shape[0], fake.shape[0]))
    scores = network.score(features, training=True)
    target_margin = config["margin"] * functional.one_hot(
        labels, learner.spec.n_outputs
    )
    local = (scores - target_margin).masked_fill(~active, MASKED)
    loss = (
        config["local_weight"] * functional.cross_entropy(local, labels)
        + config["contrast"] * contrast_loss
        + config["hold"] * drift
    )
    if fake is not None:
        loss = loss + config["replay_weight"] * replay_loss(
            learner, scores, fake, labels, fake_labels, active
        )
    elif config["global_weight"]:
        detached_old = slowed(scores, active[None, :], config["old_row_rate"])
        global_scores = (detached_old - target_margin).masked_fill(
            ~learner.seen, MASKED
        )
        loss = loss + config["global_weight"] * functional.cross_entropy(
            global_scores, labels
        )
    loss.backward()
    learner.optimizer.step()
    learner.optimizer.zero_grad(set_to_none=True)
    if learner.readout_optimizer is not None:
        learner.readout_optimizer.step()
        learner.readout_optimizer.zero_grad(set_to_none=True)
    updated = learner.seen if config["old_row_rate"] or fake is not None else active
    update_rows(network.head.weight, updated, config["head_rate"])

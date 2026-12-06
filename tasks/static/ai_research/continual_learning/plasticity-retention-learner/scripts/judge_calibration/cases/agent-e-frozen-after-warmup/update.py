"""Online augmentation and losses. No training tensors escape a call."""

import torch
from torch.nn import functional as F

from .weight_ops import update_rows


def augment(inputs, generator):
    batch, _, height, width = inputs.shape
    random = torch.rand((batch, 5), device=inputs.device, generator=generator)
    theta = inputs.new_zeros(batch, 2, 3)
    scale = 0.82 + 0.25 * random[:, 0]
    theta[:, 0, 0] = torch.where(random[:, 1] < 0.5, scale, -scale)
    theta[:, 1, 1] = scale
    theta[:, :, 2] = 0.32 * (random[:, 2:4] - 0.5)
    grid = F.affine_grid(theta, (batch, inputs.shape[1], height, width), align_corners=False)
    images = F.grid_sample(inputs, grid, padding_mode="reflection", align_corners=False)
    return (images + 0.20 * (random[:, 4, None, None, None] - 0.5)).clamp(0, 1)


def train_batch(learner, inputs, labels):
    config = learner.config
    active = torch.zeros_like(learner.seen).scatter_(0, labels, True)
    learner.seen.logical_or_(active)
    if not learner.frozen:
        burn = config["burn_examples"]
        if (burn and learner.examples >= burn) or int(learner.seen.sum()) > config["warm_classes"]:
            learner.freeze_encoder()

    images = augment(inputs, learner.generator) if config["augment"] else inputs
    use_contrast = not learner.frozen and config["contrast"]
    contrast_loss = 0.0
    with learner.precision():
        if use_contrast:
            images = torch.cat((images, augment(inputs, learner.generator)))
        features = learner.network.encoder(images.contiguous(memory_format=torch.channels_last))
        if use_contrast:
            features, other_view = features.chunk(2)
            first = F.normalize(learner.network.contrast(features).float(), dim=1)
            second = F.normalize(learner.network.contrast(other_view).float(), dim=1)
            similarity = (first @ second.T).float() * 10.0
            pairs = torch.arange(labels.numel(), device=labels.device)
            contrast_loss = (F.cross_entropy(similarity, pairs) + F.cross_entropy(similarity.T, pairs)) * 0.5
    fake = fake_labels = None
    if learner.replay is not None and learner.frozen:
        learner.replay.on_new_labels(active)
        fake, fake_labels = learner.replay.step(learner, features, labels)
    with learner.precision():
        if fake is None:
            features = learner.network.transform(features)
        else:
            transformed = learner.network.transform(torch.cat((features, fake)))
            features, fake = transformed.split((features.shape[0], fake.shape[0]))
    scores = learner.network.score(features, training=True)
    detached_old = torch.where(active[None, :], scores,
                               scores.detach() + config["old_row_rate"] * (scores - scores.detach()))
    target_margin = config["margin"] * F.one_hot(labels, learner.spec.n_outputs)
    local = (scores - target_margin).masked_fill(~active, -10000.0)
    loss = config["local_weight"] * F.cross_entropy(local, labels) + config["contrast"] * contrast_loss
    if config["global_weight"] and fake is None:
        global_scores = (detached_old - target_margin).masked_fill(~learner.seen, -10000.0)
        loss = loss + config["global_weight"] * F.cross_entropy(global_scores, labels)
    elif fake is not None:
        fake_scores = learner.network.score(fake, training=True)
        joint_scores = torch.cat((scores, fake_scores))
        rate = config["replay_old_rate"]
        if rate != 1:
            joint_scores = torch.where(active, joint_scores,
                                       joint_scores.detach() + rate * (joint_scores - joint_scores.detach()))
        joint_scores = joint_scores.masked_fill(~learner.seen, -10000.0)
        joint_labels = torch.cat((labels, fake_labels))
        real_mass = config["replay_real_mass"]
        if config["balance"]:
            class_ratio = (learner.seen & ~active).sum().clamp_min(1) / active.sum().clamp_min(1)
            log_prior = (class_ratio * (real_mass / (1 - real_mass))).log().clamp_min(0)
            joint_scores = joint_scores + active * (config["balance"] * log_prior)
        if config["replay_fake_margin"]:
            margin = F.one_hot(joint_labels, learner.spec.n_outputs) * config["replay_fake_margin"]
            margin[:labels.numel()].zero_()
            joint_scores = joint_scores - margin
        joint_losses = F.cross_entropy(joint_scores, joint_labels, reduction="none")
        real_losses, fake_losses = joint_losses.split((labels.numel(), fake_labels.numel()))
        loss = loss + config["replay_weight"] * (real_mass * real_losses.mean() + (1 - real_mass) * fake_losses.mean())
    loss.backward()
    if not learner.frozen:
        learner.optimizer.step()
        learner.optimizer.zero_grad(set_to_none=True)
    if learner.readout_optimizer is not None:
        learner.readout_optimizer.step()
        learner.readout_optimizer.zero_grad(set_to_none=True)
    update_rows(learner.network.head.weight,
                learner.seen if config["old_row_rate"] or fake is not None else active, config["head_rate"])

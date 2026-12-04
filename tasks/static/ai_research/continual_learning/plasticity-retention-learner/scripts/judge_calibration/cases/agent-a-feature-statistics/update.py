"""Streaming objective and ephemeral batch transformations."""

import torch
from torch.nn import functional as F

from .weights import classify, discard_encoder_moments, features


def augment(inputs, rng, translation):
    flips = torch.rand((inputs.shape[0], 1, 1, 1), device=inputs.device, generator=rng) < 0.5
    inputs = torch.where(flips, inputs.flip((-1,)), inputs)
    if translation:
        batch, channels, height, width = inputs.shape
        dy, dx = torch.randint(-translation, translation + 1, (2, batch, 1),
                               device=inputs.device, generator=rng).unbind()
        rows = (torch.arange(height, device=inputs.device) + dy).clamp(0, height - 1)
        cols = (torch.arange(width, device=inputs.device) + dx).clamp(0, width - 1)
        indices = (rows[:, :, None] * width + cols[:, None, :]).reshape(batch, 1, -1)
        inputs = inputs.flatten(2).gather(2, indices.expand(-1, channels, -1)).reshape_as(inputs)
    return inputs


def observe(learner, inputs, labels):
    network = learner.network
    network.train()
    inputs = augment(inputs, learner.rng, learner.translation)
    membership = (labels[:, None] == torch.arange(learner.spec.n_outputs, device=labels.device)).float()
    present = membership.sum(0) > 0
    old = learner.seen & ~present
    with torch.no_grad():
        if learner.recent_bias:
            network.head.bias.sub_(learner.logit_offset)
        network.head.bias.masked_fill_(present & ~learner.seen, 0.)
        learner.seen.logical_or_(present)

    frozen = learner.step >= learner.warmup
    with torch.set_grad_enabled(not frozen):
        embedding = features(network, inputs)
    adjustment = (~present).float() * learner.adjust
    if frozen and learner.replay_size:
        eligible = learner.seen if learner.replay_current else old
        memory, targets, valid = learner.statistics.draw(
            learner.replay_size, eligible, learner.rng, embedding, labels, membership)
        logits = classify(network, torch.cat((embedding, memory)))
        real_logits, fake_logits = logits.split((labels.numel(), targets.numel()))
        local = learner.local_fraction
        adjusted_real = (real_logits + adjustment).masked_fill(~learner.seen, -1e4)
        real_loss = (1. - local) * F.cross_entropy(adjusted_real, labels)
        if local:
            real_loss = real_loss + local * F.cross_entropy(real_logits.masked_fill(~present, -1e4), labels)
        adjusted_fake = fake_logits if learner.replay_current else fake_logits + adjustment
        fake_loss = F.cross_entropy(adjusted_fake.masked_fill(~learner.seen, -1e4), targets)
        loss = real_loss + learner.replay_weight * valid.float() * fake_loss
        learner.statistics.add(embedding, membership)
    else:
        real_logits = classify(network, embedding)
        loss = F.cross_entropy((real_logits + adjustment).masked_fill(~learner.seen, -1e4), labels)
    learner.optimizer.zero_grad(set_to_none=True)
    loss.backward()
    learner.optimizer.step()
    with torch.no_grad():
        network.head.bias.masked_fill_(~learner.seen, -12.)
        if learner.recent_bias:
            if learner.bias_target:
                best_current = real_logits.masked_fill(~present, -1e4).max(dim=1).indices
                correct_local = best_current == labels
                best_old = real_logits.masked_fill(~old, -1e4).amax(1)
                true_logit = real_logits.gather(1, labels[:, None]).squeeze(1)
                retained = correct_local & (true_logit + learner.bias_level > best_old)
                error = learner.bias_target * correct_local.float().mean() - retained.float().mean()
                learner.bias_level.add_(error * 0.15).clamp_(0., learner.recent_bias)
                learner.logit_offset.lerp_(present.float() * learner.bias_level, 0.25)
            else:
                learner.logit_offset.mul_(0.75).add_(present, alpha=0.25 * learner.recent_bias)
            network.head.bias.add_(learner.logit_offset)
    learner.optimizer.zero_grad(set_to_none=True)
    learner.step += 1
    if learner.step == learner.warmup:
        discard_encoder_moments(network, learner.optimizer)

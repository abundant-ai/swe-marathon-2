"""Per-batch augmentation and the continual objective."""

import torch
from torch.nn import functional as F

from .denoiser import sample, train_objective
from .views import rendered_view
from .weights import snapshot


def augment(inputs, generator):
    batch, channels, height, width = inputs.shape
    draws = torch.rand((batch, 6), device=inputs.device, generator=generator)
    theta = torch.zeros((batch, 2, 3), device=inputs.device)
    theta[:, 0, 0] = torch.where(draws[:, 0] < 0.5, -1.0, 1.0)
    theta[:, 1, 1] = 1
    theta[:, :, 2] = (draws[:, 1:3] - 0.5) * 0.4
    grid = F.affine_grid(theta, inputs.shape, align_corners=False)
    result = F.grid_sample(inputs, grid, padding_mode="reflection", align_corners=False)
    gain = 0.75 + 0.5 * draws[:, 3, None, None, None]
    offset = 0.24 * (draws[:, 4, None, None, None] - 0.5)
    return ((result - 0.5) * gain + 0.5 + offset).clamp_(0, 1)


def objective(scores, labels, active, teacher_scores, teacher_features, features,
              distillation, feature_weight, positive, negative):
    target = scores.gather(1, labels[:, None]).squeeze(1)
    active_scores = (16 * scores).masked_fill(~active, -100.)
    classification = F.cross_entropy(active_scores, labels)
    alignment = 5 * (target - positive).clamp(max=0).square().mean()
    non_target = active[None, :] & (torch.arange(scores.shape[1], device=scores.device) != labels[:, None])
    separation = 2 * ((scores - negative).clamp(min=0).square() * non_target).sum() / scores.shape[0]
    loss = classification + alignment + separation
    if teacher_scores is not None:
        old = ~active
        errors = (scores - teacher_scores).square() * old
        loss = loss + distillation * errors.sum(dim=1).mean() / old.sum().clamp(min=1)
        loss = loss + feature_weight * (1 - (features * teacher_features).sum(dim=1)).mean()
    return loss


def compete(scores, labels, old, margin, leak, sharpness):
    """Rank incoming scores over old scores, with a limited old-negative gradient."""
    positive = scores.gather(1, labels[:, None])
    negatives = scores.detach() + leak * (scores - scores.detach())
    relative = (sharpness * (negatives - positive + margin)).masked_fill(~old, -100.)
    return torch.logaddexp(relative.logsumexp(dim=1), relative.new_zeros(())).mean()


def earlier_labels(learner, upper, count):
    permutation = torch.randperm(upper, device=learner.device, generator=learner.generator)
    indices = torch.arange(count, device=learner.device) % upper
    return permutation[indices]


def observe_batch(learner, inputs, labels):
    newest, oldest = torch.stack((labels.max(), labels.min())).div(2, rounding_mode="floor").tolist()
    if newest > learner.task:
        if learner.task >= 0:
            snapshot(learner.teacher, learner.network)
            snapshot(learner.old_denoiser, getattr(learner, "ema_denoiser", learner.denoiser))
        learner.task = newest
        learner.step = 0

    settings = learner.settings
    learner.seen.scatter_(0, labels, True)
    pairs = learner.ids // 2
    active = (pairs >= oldest) & (pairs <= newest)
    real = F.interpolate(inputs, (settings["size"],) * 2, mode="area")
    if settings["augment"]:
        real = augment(real, learner.generator)
    real = real.contiguous(memory_format=torch.channels_last)
    generator_real = (2 * real - 1).contiguous(memory_format=torch.channels_last)
    replay_count = max(1, round(len(real) * settings["replay_ratio"]))
    replay = replay_labels = old_labels = None

    with torch.autocast(learner.device.type, dtype=torch.bfloat16, enabled=learner.cuda):
        if newest > 0:
            if learner.step % settings["sample_period"] == 0 and settings["replay_weight"]:
                replay_labels = earlier_labels(learner, 2 * newest, replay_count)
                replay = sample(learner.old_denoiser, replay_labels, (replay_count, *generator_real.shape[1:]),
                                learner.generator, settings["sample_steps"], settings["heun"])
                old_labels = replay_labels[:len(real)]
            else:
                old_labels = earlier_labels(learner, 2 * newest, len(real))
        gen_batch = generator_real if replay is None else replay[:len(real)]
        gen_loss = train_objective(learner.denoiser, learner.old_denoiser, generator_real, labels,
                                   old_labels, gen_batch,
                                   learner.generator, settings["gen_distill"], settings["background"])
        if settings["real_bridge"]:
            real = rendered_view(learner, generator_real, real, labels, settings["real_bridge"])
        old_scores = old_features = None
        if newest > 0:
            with torch.no_grad():
                old_scores, old_features = learner.teacher(real)
        batch = real if replay is None else torch.cat((real, (replay + 1) / 2))
        scores, features = learner.network(batch.contiguous(memory_format=torch.channels_last))
        bridged_scores = None
        if replay is not None and settings["bridge_aux"]:
            bridge_count = max(1, len(real) // 2)
            secondary = rendered_view(learner, generator_real[:bridge_count], real[:bridge_count],
                                      labels[:bridge_count], 1.)
            bridged_scores, bridged_features = learner.network(secondary.contiguous(memory_format=torch.channels_last))

    current = scores[:len(real)]
    loss = objective(current, labels, active, None, None, features[:len(real)],
                     0., 0., settings["positive"], settings["negative"])
    if bridged_scores is not None:
        bridge_count = len(bridged_scores)
        bridge_ce = F.cross_entropy((16 * bridged_scores).masked_fill(~active, -100.), labels[:bridge_count])
        bridge_distance = 1 - (bridged_features * features[:bridge_count].detach()).sum(1)
        loss = loss + settings["bridge_aux"] * (bridge_ce + settings["bridge_aux_consistency"] * bridge_distance.mean())
    if old_scores is not None:
        past = ~active
        difference = (current - old_scores).square()
        general = (difference * past).sum(1).mean() / past.sum().clamp(min=1)
        loss = loss + settings["distillation"] * general
        disagreement = 1 - (features[:len(real)] * old_features).sum(1)
        loss = loss + settings["feature_weight"] * disagreement.mean()
    if oldest > 0 and settings["calibrate"]:
        loss = loss + settings["calibrate"] * compete(current, labels, pairs < oldest, settings["margin"],
                                                       settings["leak"], settings["sharpness"])
    if replay is not None:
        known = pairs <= newest
        replay_scores = scores[len(real):]
        replay_ce = F.cross_entropy((16 * replay_scores).masked_fill(~known, -100.), replay_labels)
        replay_pos = replay_scores.gather(1, replay_labels[:, None]).squeeze(1)
        alignment = 5 * (replay_pos - settings["positive"]).clamp(max=0).square().mean()
        class_growth = min(5., newest ** .5 - 1)
        strength = settings["replay_weight"] * (1 + settings["replay_growth"] * class_growth)
        loss = loss + strength * (replay_ce + alignment)

    (loss + gen_loss).backward()
    learner.optimizer.step()
    learner.gen_optimizer.step()
    learner.optimizer.zero_grad(set_to_none=True)
    learner.gen_optimizer.zero_grad(set_to_none=True)
    if settings["generator_ema"]:
        with torch.no_grad():
            torch._foreach_lerp_(list(learner.ema_denoiser.parameters()), list(learner.denoiser.parameters()),
                                 1 - settings["generator_ema"])
    learner.step += 1

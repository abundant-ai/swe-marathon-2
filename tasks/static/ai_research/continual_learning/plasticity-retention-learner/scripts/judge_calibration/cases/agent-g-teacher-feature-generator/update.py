"""Per-batch augmentation, transient probes, and the supervised objective."""

import torch
from torch.nn import functional as F


def augment(images, rng, strong=False):
    batch, _, height, width = images.shape
    device = images.device
    random = torch.rand((batch, 6), device=device, generator=rng)
    vertical = torch.arange(height, device=device)[None] + (random[:, :1] * 7).long() - 3
    horizontal = torch.arange(width, device=device)[None] + (random[:, 1:2] * 7).long() - 3
    horizontal = torch.where(random[:, 2:3] < 0.5, width - 1 - horizontal, horizontal)
    vertical = vertical.abs().minimum(2 * (height - 1) - vertical.abs()).clamp_min(0)
    horizontal = horizontal.abs().minimum(2 * (width - 1) - horizontal.abs()).clamp_min(0)
    shifted = images.permute(0, 2, 3, 1)[torch.arange(batch, device=device)[:, None, None],
                                       vertical[:, :, None], horizontal[:, None, :]]
    gain = (0.75 + 0.5 * random[:, 3])[:, None, None, None]
    offset = (0.18 * (random[:, 4] - 0.5))[:, None, None, None]
    result = (shifted - 0.5) * gain + (0.5 + offset)
    if strong:
        extra = torch.rand((batch, 5), device=device, generator=rng)
        color = (extra[:, :1] * 1.35 + 0.25)[:, None, None]
        gray = result.mean(-1, keepdim=True)
        result = gray + color * (result - gray)
        rows = (torch.arange(height, device=device)[None, :] / height - extra[:, 1:2]).abs()
        cols = (torch.arange(width, device=device)[None, :] / width - extra[:, 2:3]).abs()
        erase = (rows[:, :, None] < 0.14) & (cols[:, None, :] < 0.14)
        erase = erase & (extra[:, 3:4, None] < 0.5)
        result = torch.where(erase[..., None], extra[:, 4:5, None, None], result)
    return result.permute(0, 3, 1, 2)


def prediction_views(images):
    height, width = images.shape[-2:]
    padded = F.pad(images, (2, 2, 2, 2), mode="replicate")
    return (images, images.flip((-1,)), padded[:, :, :height, :width],
            padded[:, :, 4:height + 4, 4:width + 4].flip((-1,)))


def probes_like(images, count, rng):
    _, channels, height, width = images.shape
    kwargs = {"device": images.device, "generator": rng}
    coarse = torch.randn((count, channels, 4, 4), **kwargs)
    fine = torch.randn((count, channels, 12, 12), **kwargs)
    tone = torch.rand((count, channels, 1, 1), **kwargs)
    coarse = F.interpolate(coarse, (height, width), mode="bilinear", align_corners=False)
    fine = F.interpolate(fine, (height, width), mode="bilinear", align_corners=False)
    return (0.6 * tone + 0.2 + 0.22 * coarse + 0.15 * fine).clamp(0, 1)


def structured_probes(images, count, rng):
    indices = torch.randint(images.shape[0], (2, count), device=images.device, generator=rng)
    first = images[indices[0]]
    second = images[indices[1]].flip((-2,))
    regions = torch.rand((count, 1, 3, 3), device=images.device, generator=rng)
    regions = F.interpolate(regions, images.shape[-2:], mode="nearest") > 0.5
    mixture = torch.where(regions, first, second)
    return (0.75 * mixture + 0.25 * probes_like(images, count, rng)).clamp(0, 1)


def background_loss(scores, active):
    loss = F.softplus(scores - 2.0) * active
    return loss.sum() / (scores.shape[0] * active.sum().clamp_min(1))


def invert(teacher, images, old, count, iterations, rng, moment_weight=0.0):
    """Find transient inputs whose teacher logits support randomly selected old rows."""
    probes = probes_like(images, count, rng)
    indices = torch.arange(count, device=images.device) % images.shape[0]
    probes = 0.65 * probes + 0.35 * images[indices]
    selection = torch.rand((count, old.numel()), device=images.device, generator=rng)
    targets = selection.masked_fill(~old, -1).argmax(1)
    perturbation = torch.zeros_like(F.avg_pool2d(probes, 2)).requires_grad_()
    for _ in range(iterations):
        samples = (probes + F.interpolate(perturbation, scale_factor=2, mode="bilinear",
                                          align_corners=False)).clamp(0, 1)
        if moment_weight:
            moments = []
            scores = teacher.classify(teacher.encode(samples, moments=moments)).masked_fill(~old, -1e4)
        else:
            scores = teacher(samples).masked_fill(~old, -1e4)
        chosen = scores.gather(1, targets[:, None]).mean()
        cost = F.cross_entropy(scores, targets) - 0.35 * chosen + 0.6 * perturbation.square().mean()
        if moment_weight:
            cost = cost + moment_weight * sum(moments)
        gradient, = torch.autograd.grad(cost, perturbation)
        with torch.no_grad():
            norm = gradient.square().mean((1, 2, 3), keepdim=True).sqrt().clamp_min(1e-7)
            perturbation.addcdiv_(gradient, norm, value=-0.08).clamp_(-0.45, 0.45)
    with torch.no_grad():
        samples = (probes + F.interpolate(perturbation, scale_factor=2, mode="bilinear",
                                          align_corners=False)).clamp(0, 1)
        target_scores = teacher(samples)
        return samples, targets, target_scores


def replay_loss(scores, targets, target_scores, seen, old, floor=0.0):
    confidence = ((target_scores.gather(1, targets[:, None]).squeeze(1) - 1.0) / 4).clamp(0, 1)
    confidence = confidence.clamp_min(floor)
    classification = F.cross_entropy(scores.masked_fill(~seen, -1e4), targets, reduction="none")
    distillation = ((scores - target_scores).square() * old).sum() / (scores.shape[0] * old.sum())
    return (confidence * classification).mean() + 0.35 * distillation


def angular_replay(network, teacher, features, active, old, rng):
    """Create temporary latent probes from old discrimination directions."""
    with torch.no_grad():
        draws = torch.rand((features.shape[0], old.numel()), device=features.device, generator=rng)
        targets = draws.masked_fill(~old, -1).argmax(1)
        direction = F.normalize(teacher.head.weight[targets], dim=1)
        live = F.normalize(features, dim=1)
        magnitude = 0.3 + 0.45 * torch.rand((features.shape[0], 1), device=features.device, generator=rng)
        probes = F.normalize(torch.lerp(live, direction, magnitude), dim=1)
        target_scores = teacher.classify(probes)
    scores = network.classify(probes)
    selected = target_scores.gather(1, targets[:, None])
    newest = scores.masked_fill(~active, -1e4).amax(1, keepdim=True)
    calibrate = F.softplus(newest - selected + 0.5).mean()
    return calibrate + 0.1 * replay_loss(scores, targets, target_scores, active | old, old)


def contrastive(first, second):
    first, second = F.normalize(first, dim=1), F.normalize(second, dim=1)
    batch = first.shape[0]
    logits = 8 * (first @ second.transpose(0, 1))
    indices = torch.arange(batch, device=first.device)
    return 0.5 * (F.cross_entropy(logits, indices) + F.cross_entropy(logits.T, indices))


def classification(scores, labels, active, old, competition, bounded, negative_transfer=0.0,
                   competition_weight=0.35, competition_top=0, competition_hinge=0.0):
    targets = F.one_hot(labels, num_classes=scores.shape[1]).to(scores.dtype)
    paired = F.cross_entropy(scores.masked_fill(~active, -1e4), labels)
    if bounded:
        binary = F.smooth_l1_loss(scores, 9.0 * targets - 1.0, reduction="none")
    else:
        binary = F.binary_cross_entropy_with_logits(scores - 3.0, targets, reduction="none")
    binary = (binary * active).sum() / (scores.shape[0] * active.sum().clamp_min(1))
    if competition and competition_weight:
        past = old & ~active
        competing_scores = scores.detach() + negative_transfer * (scores - scores.detach())
        if competition_hinge:
            hardest = (competing_scores + competition).masked_fill(~past, -1e4).amax(1)
            correct = scores.gather(1, labels[:, None]).squeeze(1)
            margin_loss = F.relu(hardest - correct + competition_hinge).mean()
            return paired + competition_weight * margin_loss + (bounded or 0.6) * binary
        if competition_top:
            strongest = (competing_scores + competition).masked_fill(~past, -1e4)
            strongest = strongest.topk(min(competition_top, scores.shape[1]), dim=1).values
            competitors = torch.cat((scores.masked_fill(~active, -1e4), strongest), dim=1)
        else:
            competitors = torch.where(past, competing_scores + competition, scores)
            competitors = competitors.masked_fill(~(active | old), -1e4)
        paired = paired + competition_weight * F.cross_entropy(competitors, labels)
    return paired + (bounded or 0.6) * binary


def retention(teacher, images, features, scores, old, feature_weight, score_weight, amp=False,
              focus=0.0):
    with torch.no_grad():
        with torch.autocast(device_type=images.device.type, dtype=torch.bfloat16, enabled=amp):
            reference = teacher.encode(images).float()
        target_scores = teacher.classify(reference)
    feature_loss = (F.normalize(features, dim=1) - F.normalize(reference, dim=1)).square().sum(1).mean()
    weight = (0.12 + (target_scores - 2.0).sigmoid()) * old
    errors = (scores - target_scores).square()
    score_loss = (errors * weight).sum() / weight.sum().clamp_min(1)
    if focus:
        teacher_distribution = (target_scores * 0.75).masked_fill(~old, -1e4).softmax(dim=1)
        score_loss = torch.lerp(score_loss, (errors * teacher_distribution).sum(dim=1).mean(), focus)
    return feature_weight * feature_loss + score_weight * score_loss

"""Class-conditional flow matching with a shared network and transient replay."""

import torch
from torch import nn
from torch.nn import functional as F


class FlowBase(nn.Module):
    def __init__(self, channels, resolution, feature_width=0):
        super().__init__()
        self.channels = channels
        self.resolution = resolution
        self.feature_width = feature_width
        self.dimension = feature_width or channels * resolution ** 2

    def encode(self, data):
        if self.feature_width:
            return F.normalize(data, dim=1) * self.feature_width ** 0.5
        return (F.adaptive_avg_pool2d(data, self.resolution).flatten(1) - 0.5) * 4

    @torch.no_grad()
    def sample(self, labels, shape, rng, steps, trace=False):
        size = (labels.numel(), self.dimension)
        flat = torch.randn(size, device=labels.device, generator=rng)
        time = flat.new_empty((size[0], 1))
        if trace:
            traced_steps = torch.randint(steps, (size[0], 1), device=labels.device, generator=rng)
            traced_inputs = torch.zeros_like(flat)
            traced_velocity = torch.zeros_like(flat)
        for index in range(steps):
            time.fill_(index / steps)
            velocity = self(flat, time, labels)
            if trace:
                selected = traced_steps == index
                traced_inputs = torch.where(selected, flat, traced_inputs)
                traced_velocity = torch.where(selected, velocity, traced_velocity)
            flat = flat + velocity / steps
        if self.feature_width:
            result = flat
        else:
            grid = flat.reshape(-1, self.channels, self.resolution, self.resolution) / 4 + 0.5
            result = F.interpolate(grid, shape, mode="bilinear", align_corners=False).clamp(0, 1)
        if trace:
            return result, (traced_inputs, traced_steps.to(flat.dtype) / steps, traced_velocity)
        return result


def time_embedding(time):
    return torch.cat((time, torch.sin(time * 6.283), torch.cos(time * 6.283)), dim=1)


class Flow(FlowBase):
    def __init__(self, channels, classes, resolution, width, feature_width=0):
        super().__init__(channels, resolution, feature_width)
        self.condition = nn.Embedding(classes, width)
        self.input = nn.Linear(self.dimension + 3, width)
        self.blocks = nn.ModuleList(
            nn.Sequential(nn.LayerNorm(width), nn.Linear(width, width), nn.SiLU(), nn.Linear(width, width))
            for _ in range(3)
        )
        self.output = nn.Linear(width, self.dimension)

    def forward(self, flat, time, labels):
        hidden = self.input(torch.cat((flat, time_embedding(time)), dim=1))
        condition = 0.4 * self.condition(labels)
        for block in self.blocks:
            hidden = hidden + 0.5 * block(hidden + condition)
        return self.output(hidden + condition)


class ConditionedBlock(nn.Module):
    def __init__(self, width):
        super().__init__()
        self.norm = nn.GroupNorm(4, width)
        self.first = nn.Conv2d(width, width, 3, padding=1)
        self.second = nn.Conv2d(width, width, 3, padding=1)
        self.condition = nn.Linear(width, 2 * width)

    def forward(self, maps, embedding):
        scale, shift = self.condition(embedding).unsqueeze(-1).unsqueeze(-1).chunk(2, dim=1)
        hidden = F.silu(self.norm(maps) * (1 + scale) + shift)
        return maps + 0.5 * self.second(F.silu(self.first(hidden)))


class SpatialFlow(FlowBase):
    def __init__(self, channels, classes, resolution, width, feature_width=0):
        if feature_width:
            raise ValueError("Spatial flow expects images")
        super().__init__(channels, resolution)
        self.condition = nn.Embedding(classes, width)
        self.temporal = nn.Linear(3, width)
        self.input = nn.Conv2d(channels + 2, width, 3, padding=1)
        self.low = ConditionedBlock(width)
        self.middle = ConditionedBlock(width)
        self.deep = ConditionedBlock(width)
        self.up = ConditionedBlock(width)
        self.output = nn.Conv2d(width, channels, 3, padding=1)

    def forward(self, flat, time, labels):
        embedding = 0.4 * self.condition(labels) + self.temporal(time_embedding(time))
        images = flat.reshape(-1, self.channels, self.resolution, self.resolution)
        coordinate = torch.linspace(-1, 1, self.resolution, device=images.device)
        row = coordinate[:, None].expand(self.resolution, self.resolution)
        position = torch.stack((row, row.T)).expand(images.shape[0], -1, -1, -1)
        first = self.low(self.input(torch.cat((images, position), dim=1)), embedding)
        middle = self.middle(F.avg_pool2d(first, 2), embedding)
        deep = self.deep(F.avg_pool2d(middle, 2), embedding)
        middle = middle + F.interpolate(deep, size=middle.shape[-2:], mode="nearest")
        decoded = first + F.interpolate(middle, size=first.shape[-2:], mode="nearest")
        return self.output(self.up(decoded, embedding)).flatten(1)


class VariationalMemory(FlowBase):
    def __init__(self, channels, classes, resolution, width, feature_width=0):
        super().__init__(channels, resolution, feature_width)
        self.latent_width = 48
        self.memory_strength = 2.5
        self.beta = 0.04
        self.condition = nn.Embedding(classes, width // 2)
        self.posterior = nn.Sequential(
            nn.Linear(self.dimension + width // 2, width), nn.LayerNorm(width), nn.SiLU(),
            nn.Linear(width, width), nn.LayerNorm(width), nn.SiLU(), nn.Linear(width, 2 * self.latent_width),
        )
        self.decoder = nn.Sequential(
            nn.Linear(self.latent_width + width // 2, width), nn.LayerNorm(width), nn.SiLU(),
            nn.Linear(width, width), nn.LayerNorm(width), nn.SiLU(), nn.Linear(width, self.dimension),
        )

    def decode(self, latent, labels):
        return self.decoder(torch.cat((latent, self.condition(labels)), dim=1))

    @torch.no_grad()
    def sample(self, labels, shape, rng, steps, trace=True):
        latent = torch.randn((labels.numel(), self.latent_width), device=labels.device, generator=rng)
        flat = self.decode(latent, labels)
        if self.feature_width:
            result = flat
        else:
            grid = flat.reshape(-1, self.channels, self.resolution, self.resolution) / 4 + 0.5
            result = F.interpolate(grid, shape, mode="bilinear", align_corners=False).clamp(0, 1)
        return result, (latent, flat)

    def loss(self, images, labels, old_labels, rng, trajectory):
        target = self.encode(images)
        posterior = self.posterior(torch.cat((target, self.condition(labels)), dim=1))
        mean, log_variance = posterior.chunk(2, dim=1)
        log_variance = log_variance.clamp(-6, 3)
        noise = torch.randn(mean.shape, device=mean.device, generator=rng)
        latent = mean + noise * (0.5 * log_variance).exp()
        kl = 0.5 * (mean.square() + log_variance.exp() - 1 - log_variance).mean()
        reconstruction = F.mse_loss(self.decode(latent, labels), target)
        result = reconstruction + self.beta * kl
        if trajectory is not None:
            old_latent, old_target = trajectory
            result = result + self.memory_strength * F.mse_loss(self.decode(old_latent, old_labels), old_target)
        return result

    def evidence(self, target, labels):
        posterior = self.posterior(torch.cat((target, self.condition(labels)), dim=1))
        mean, log_variance = posterior.chunk(2, dim=1)
        log_variance = log_variance.clamp(-6, 3)
        kl = 0.5 * (mean.square() + log_variance.exp() - 1 - log_variance).mean(dim=1)
        reconstruction = (self.decode(mean, labels) - target).square().mean(dim=1)
        return -(reconstruction + self.beta * kl)

    def style(self, features, labels):
        target = self.encode(features)
        posterior = self.posterior(torch.cat((target, self.condition(labels)), dim=1))
        return posterior[:, :self.latent_width]


def interpolation(data, rng):
    noise = torch.randn(data.shape, device=data.device, generator=rng)
    time = torch.rand((data.shape[0], 1), device=data.device, generator=rng)
    return torch.lerp(noise, data, time), time, data - noise


def flow_loss(network, teacher, images, labels, old_images, old_labels, rng, trajectory=None):
    if isinstance(network, VariationalMemory):
        return network.loss(images, labels, old_labels, rng, trajectory)
    inputs, time, velocity = interpolation(network.encode(images), rng)
    if old_images is None:
        return F.mse_loss(network(inputs, time, labels), velocity)
    if trajectory is None:
        old_inputs, old_time, _ = interpolation(network.encode(old_images), rng)
        with torch.no_grad():
            old_velocity = teacher(old_inputs, old_time, old_labels)
    else:
        old_inputs, old_time, old_velocity = trajectory
    outputs = network(torch.cat((inputs, old_inputs)), torch.cat((time, old_time)),
                      torch.cat((labels, old_labels)))
    return F.mse_loss(outputs[:labels.numel()], velocity) + 2 * F.mse_loss(outputs[labels.numel():], old_velocity)


def conditional_evidence(network, features, logits, seen, candidates):
    """Approximate class evidence by conditional denoising at two fixed probes."""
    flat = network.encode(features)
    indices = logits.masked_fill(~seen, -1e4).topk(candidates, dim=1).indices
    repeated = flat.repeat_interleave(candidates, dim=0)
    if isinstance(network, VariationalMemory):
        evidence = network.evidence(repeated, indices.flatten()).reshape_as(indices)
        evidence = evidence - evidence.amax(dim=1, keepdim=True)
        return evidence.amin(dim=1, keepdim=True).expand_as(logits).clone().scatter_(1, indices, evidence)
    axis = torch.arange(flat.shape[1], device=flat.device, dtype=torch.float32)
    pattern = (axis * 13.371).sin() * 1.4142
    evidence = logits.new_zeros(indices.shape)
    for sign in (-1.0, 1.0):
        noise = pattern.unsqueeze(0) * sign
        time = repeated.new_full((repeated.shape[0], 1), 0.25)
        inputs = torch.lerp(noise, repeated, time)
        residual = network(inputs, time, indices.flatten()) - (repeated - noise)
        evidence -= 0.5 * residual.square().mean(dim=1).reshape_as(evidence)
    evidence = evidence - evidence.amax(dim=1, keepdim=True)
    return evidence.amin(dim=1, keepdim=True).expand_as(logits).clone().scatter_(1, indices, evidence)


class FeatureDecoder(nn.Module):
    """Shared low-frequency image reconstruction from classifier features."""

    def __init__(self, feature_width, channels, width, resolution=12):
        super().__init__()
        self.channels = channels
        self.resolution = resolution
        self.layers = nn.Sequential(
            nn.Linear(feature_width, width), nn.LayerNorm(width), nn.SiLU(),
            nn.Linear(width, width), nn.LayerNorm(width), nn.SiLU(),
            nn.Linear(width, channels * resolution ** 2),
        )

    def forward(self, features):
        normalized = F.normalize(features, dim=1) * features.shape[1] ** 0.5
        return self.layers(normalized).reshape(-1, self.channels, self.resolution, self.resolution)

    def target(self, images):
        return (F.adaptive_avg_pool2d(images, self.resolution) - 0.5) * 4

    @staticmethod
    def images(decoded, shape):
        return (F.interpolate(decoded, shape, mode="bilinear", align_corners=False) / 4 + 0.5).clamp(0, 1)

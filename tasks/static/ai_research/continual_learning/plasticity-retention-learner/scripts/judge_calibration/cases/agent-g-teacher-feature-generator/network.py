"""Shared multiscale image encoder and angular classification head."""

import torch
from torch import nn
from torch.nn import functional as F


class Stage(nn.Sequential):
    def __init__(self, in_channels, out_channels, batch_norm):
        normalization = (nn.BatchNorm2d(out_channels, momentum=0.005) if batch_norm
                         else nn.GroupNorm(4, out_channels))
        super().__init__(nn.Conv2d(in_channels, out_channels, 3, padding=1, bias=False),
                         normalization, nn.SiLU(), nn.AvgPool2d(2))

    def forward(self, images, live_count=0, moments=None):
        maps = self[0](images)
        normalization = self[1]
        if isinstance(normalization, nn.BatchNorm2d):
            if live_count:
                with torch.no_grad():
                    variance, mean = torch.var_mean(maps[:live_count].float(), dim=(0, 2, 3), unbiased=False)
                    normalization.running_mean.lerp_(mean, normalization.momentum)
                    normalization.running_var.lerp_(variance, normalization.momentum)
            if moments is not None:
                variance, mean = torch.var_mean(maps.float(), dim=(0, 2, 3), unbiased=False)
                scaled = (mean - normalization.running_mean).square() / normalization.running_var.clamp_min(1e-4)
                spread = (variance.clamp_min(1e-4).log() - normalization.running_var.clamp_min(1e-4).log()).square()
                moments.append((scaled + 0.2 * spread).mean())
            maps = F.batch_norm(maps, normalization.running_mean, normalization.running_var, normalization.weight,
                                normalization.bias, training=False, eps=normalization.eps)
        else:
            maps = normalization(maps)
        return self[3](self[2](maps))


def local_differences(images):
    """Expose edge magnitude and local detail alongside the input colors."""
    padded = F.pad(images, (0, 1, 0, 1), mode="replicate")
    horizontal = padded[:, :, :-1, 1:] - images
    vertical = padded[:, :, 1:, :-1] - images
    detail = images - F.avg_pool2d(images, 3, stride=1, padding=1, count_include_pad=False)
    return torch.cat((images, horizontal.abs() * 2, vertical.abs() * 2, detail * 2), dim=1)


class Residual(nn.Module):
    def __init__(self, width):
        super().__init__()
        self.layers = nn.Sequential(
            nn.GroupNorm(4, width), nn.SiLU(), nn.Conv2d(width, width, 3, padding=1, bias=False),
            nn.GroupNorm(4, width), nn.SiLU(), nn.Conv2d(width, width, 3, padding=1, bias=False),
        )

    def forward(self, maps):
        return maps + 0.5 * self.layers(maps)


class Sine(nn.Module):
    def __init__(self, frequency):
        super().__init__()
        self.frequency = frequency

    def forward(self, inputs):
        return (self.frequency * inputs).sin()


class Network(nn.Module):
    def __init__(self, channels, classes, width, multiscale=False, stable_branch=0, edges=False,
                 residual=False, texture=False, branch_mix=0.0, patch_width=0, steady_sine=0.0,
                 batch_norm=False):
        super().__init__()
        self.multiscale = multiscale
        self.edges = edges
        self.texture = texture
        self.branch_mix = branch_mix
        self.patch_width = patch_width
        self.batch_norm = batch_norm
        if batch_norm and residual:
            raise ValueError("Residual research variant uses group normalization")
        self.stem = Stage(channels * (4 if edges else 1), width, batch_norm)
        self.middle = Stage(width, width, batch_norm)
        self.deep = Stage(width, 2 * width, batch_norm)
        if residual:
            self.middle = nn.Sequential(self.middle, Residual(width))
            self.deep = nn.Sequential(self.deep, Residual(2 * width), Residual(2 * width))
        feature_width = (16 if multiscale else 8) * width
        self.fast_width = feature_width
        self.global_width = feature_width + stable_branch
        self.feature_width = self.global_width + 16 * patch_width
        input_width = (88 if multiscale else 48) * width
        self.project = nn.Sequential(
            nn.Linear(input_width, feature_width, bias=False),
            nn.LayerNorm(feature_width),
            nn.SiLU(),
        )
        self.stable = None
        if stable_branch:
            self.stable = nn.Sequential(
                nn.Linear((32 if texture else 20) * width, stable_branch, bias=False),
                nn.LayerNorm(stable_branch),
                Sine(steady_sine) if steady_sine else nn.GELU(),
            )
        self.patch = None
        if patch_width:
            self.patch = nn.Sequential(nn.Linear(2 * width, patch_width, bias=False),
                                       nn.LayerNorm(patch_width), nn.GELU())
        self.head = nn.Linear(self.global_width + patch_width, classes, bias=False)

    def encode(self, images, live_count=0, moments=None):
        centered = (images - 0.5) * 4
        source = local_differences(centered) if self.edges else centered
        if self.batch_norm:
            low = self.stem(source, live_count, moments)
            mid = self.middle(low, live_count, moments)
            high = self.deep(mid, live_count, moments)
        else:
            low = self.stem(source)
            mid = self.middle(low)
            high = self.deep(mid)
        maps = [F.adaptive_avg_pool2d(low, (4, 4)), F.adaptive_avg_pool2d(high, (4, 4))]
        if self.multiscale:
            maps.extend((F.adaptive_avg_pool2d(mid, (4, 4)), F.adaptive_max_pool2d(mid, (4, 4)),
                         F.adaptive_max_pool2d(low, (2, 2)), F.adaptive_max_pool2d(mid, (2, 2))))
        encoded = self.project(torch.cat([part.flatten(1) for part in maps], dim=1))
        if self.stable is not None:
            steady_maps = [maps[0], F.adaptive_max_pool2d(low, (2, 2))]
            if self.texture:
                mean = F.adaptive_avg_pool2d(low, (2, 2))
                spread = F.adaptive_avg_pool2d(low.square(), (2, 2)) - mean.square()
                steady_maps.extend((mean, spread.clamp_min(1e-6).sqrt(), F.adaptive_avg_pool2d(mid, (2, 2))))
            raw = torch.cat([part.flatten(1) for part in steady_maps], dim=1)
            steady = F.normalize(self.stable(raw), dim=1)
            encoded = torch.cat((0.65 * F.normalize(encoded, dim=1), steady), dim=1)
        if self.patch is not None:
            patch = torch.cat((maps[0], F.adaptive_avg_pool2d(mid, (4, 4))), dim=1)
            patch = self.patch(patch.flatten(2).transpose(1, 2))
            patch = F.normalize(patch, dim=-1).flatten(1) / 4
            encoded = torch.cat((F.normalize(encoded, dim=1), 0.5 * patch), dim=1)
        return encoded

    def classify(self, features):
        global_features = features[:, :self.global_width]
        global_weight = self.head.weight[:, :self.global_width]
        if self.stable is not None and self.branch_mix:
            fast = F.linear(F.normalize(global_features[:, :self.fast_width], dim=1),
                            F.normalize(global_weight[:, :self.fast_width], dim=1))
            steady = F.linear(F.normalize(global_features[:, self.fast_width:], dim=1),
                              F.normalize(global_weight[:, self.fast_width:], dim=1))
            joint = torch.lerp(fast, steady, self.branch_mix)
        else:
            joint = F.linear(F.normalize(global_features, dim=1), F.normalize(global_weight, dim=1))
        if self.patch is not None:
            patches = features[:, self.global_width:].reshape(-1, 16, self.patch_width)
            patch_weight = self.head.weight[:, self.global_width:]
            local = F.linear(F.normalize(patches, dim=-1), F.normalize(patch_weight, dim=1))
            local = ((6 * local).logsumexp(1) - 2.772588722239781) / 6
            joint = torch.lerp(joint, local, 0.4)
        return 18 * joint

    def forward(self, images):
        return self.classify(self.encode(images))

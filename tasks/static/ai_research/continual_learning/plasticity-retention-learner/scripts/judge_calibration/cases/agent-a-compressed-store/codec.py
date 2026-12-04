"""Fixed-rate, tensor-only replay codecs."""

import math

import torch
import torch.nn.functional as F


class ImageCodec:
    def __init__(self, shape, device, mode):
        self.shape = shape
        self.mode = mode
        channels, height, width = shape
        if channels != 3 or height % 4 or width % 4:
            self.mode = 'raw'
        if self.mode == 'raw':
            self.size = math.prod(shape)
        elif self.mode in ('dct', 'dct6', 'dctq'):
            positions = torch.arange(4, dtype=torch.float32, device=device)
            cosines = torch.cos(math.pi / 4 * positions[:, None] * (positions + 0.5))
            cosines[0] = 1 / math.sqrt(2)
            pairs = ((0, 0), (0, 1), (1, 0), (1, 1), (0, 2))
            if self.mode != 'dct':
                pairs += ((2, 0),)
            if self.mode == 'dctq':
                pairs += ((1, 2), (2, 1), (2, 2))
            self.coefficients = len(pairs)
            self.size = height * width * (self.coefficients + 2) // 16
            self.basis = torch.stack([torch.outer(cosines[row], cosines[col]).flatten()
                                      for row, col in pairs], dim=1).contiguous() / (math.sqrt(2) if mode == 'dct' else 2)
            if self.mode == 'dctq':
                self.size = height * width * 6 // 16
                self.scale = torch.tensor([14, 14, 20, 20, 20, 25, 25, 32], device=device)
            else:
                self.scale = torch.tensor([63, 90, 90, 110, 110, 110][:self.coefficients], device=device)
        else:
            raise ValueError(self.mode)

    @staticmethod
    def _colours(images):
        red, green, blue = images.unbind(1)
        luma = 0.299 * red + 0.587 * green + 0.114 * blue
        chroma = torch.stack(((blue - luma) * 0.564 + 0.5, (red - luma) * 0.713 + 0.5), 1)
        return luma, chroma

    @staticmethod
    def _rgb(luma, chroma):
        blue_diff, red_diff = (chroma - 0.5).unbind(1)
        return torch.stack((luma + 1.403 * red_diff,
                            luma - 0.344 * blue_diff - 0.714 * red_diff,
                            luma + 1.773 * blue_diff), 1).clamp_(0, 1)

    def encode(self, images):
        count = len(images)
        if self.mode == 'raw':
            return images.flatten(1).mul(255).round_().to(torch.uint8)
        luma, chroma = self._colours(images)
        _, height, width = self.shape
        tiles = luma.reshape(count, height // 4, 4, width // 4, 4).transpose(2, 3)
        coeff = (tiles.reshape(count, -1, 16) - 0.5) @ self.basis
        if self.mode == 'dctq':
            dc = coeff[..., :1].mul(127).add_(128).round_().clamp_(0, 255).to(torch.uint8)
            ac = coeff[..., 1:].mul(self.scale).round_().add_(8).clamp_(0, 15).to(torch.uint8)
            bands = ac[..., ::2] | (ac[..., 1::2] << 4)
            colour = F.avg_pool2d(chroma, 4).flatten(2).mul(15).round_().to(torch.uint8)
            colour = colour[:, 0] | (colour[:, 1] << 4)
            return torch.cat((dc, bands, colour[..., None]), -1).flatten(1)
        intensity = coeff.mul(self.scale).round_().add_(128).clamp_(0, 255).to(torch.uint8)
        colour = F.avg_pool2d(chroma, 4).mul(255).round_().to(torch.uint8)
        return torch.cat((intensity.flatten(1), colour.flatten(1)), 1)

    def decode(self, packed):
        count = len(packed)
        _, height, width = self.shape
        if self.mode == 'raw':
            return packed.reshape(count, *self.shape).float().mul_(1 / 255)
        if self.mode == 'dctq':
            tiles = packed.reshape(count, -1, 6)
            dc = (tiles[..., :1].float() - 128) / 127
            bands, colour = tiles[..., 1:5], tiles[..., 5]
            ac = torch.stack((bands & 15, bands >> 4), -1).flatten(2)
            coeff = torch.cat((dc, (ac.float() - 8) / self.scale), -1)
            chroma = torch.stack((colour & 15, colour >> 4), 1).reshape(count, 2, height // 4, width // 4).float() / 15
        else:
            split = height * width * self.coefficients // 16
            coeff = (packed[:, :split].reshape(count, -1, self.coefficients).float() - 128) / self.scale
            chroma = packed[:, split:].reshape(count, 2, height // 4, width // 4).float() / 255
        tiles = coeff @ self.basis.T + 0.5
        luma = tiles.reshape(count, height // 4, width // 4, 4, 4).transpose(2, 3)
        luma = luma.reshape(count, height, width)
        chroma = F.interpolate(chroma, size=(height, width), mode='bilinear', align_corners=False)
        return self._rgb(luma, chroma)

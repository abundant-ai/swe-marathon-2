"""The update rule: how a batch changes the trunk and the classifier rows.

Kept apart from the network and the statistics so it can be exercised on
made-up tensors. Every step is plain gradient descent on a cross-entropy
computed only over the classes the batch contains, so rows of classes that
have stopped arriving are never touched.
"""

from __future__ import annotations

import torch


def restricted_cross_entropy(
    class_scores: torch.Tensor, targets: torch.Tensor
) -> torch.Tensor:
    """Cross-entropy over only the classes present in the batch.

    Args:
        class_scores: Scores for the present classes, shape (batch, k).
        targets: Index into the present classes, shape (batch,).

    Returns:
        The mean loss.
    """
    return torch.nn.functional.cross_entropy(class_scores, targets)


def present_rows(labels: torch.Tensor) -> torch.Tensor:
    """Return the sorted class indices a batch contains."""
    return torch.unique(labels)


def gather_rows(weight: torch.Tensor, bias: torch.Tensor, rows: torch.Tensor):
    """Return the weight and bias rows of the given classes."""
    return weight[rows], bias[rows]


def remap_labels(labels: torch.Tensor, rows: torch.Tensor) -> torch.Tensor:
    """Map class indices onto positions in the rows of the batch.

    Args:
        labels: Class indices of one batch.
        rows: Sorted class indices the batch contains.

    Returns:
        Each label's position within rows.
    """
    return torch.searchsorted(rows, labels)


class AdamRows:
    """Adam applied to chosen rows of a weight matrix and its bias.

    Adam's own moments are kept per row, so a row that is not in the current
    batch is left exactly as it was, including its moments.
    """

    def __init__(
        self,
        shape: tuple[int, int],
        learning_rate: float,
        weight_decay: float = 0.0,
        betas: tuple[float, float] = (0.9, 0.999),
        epsilon: float = 1e-8,
        device: str = "cpu",
    ) -> None:
        """Create the moments.

        Args:
            shape: Shape of the weight matrix.
            learning_rate: Step size.
            weight_decay: Decoupled decay applied to the chosen rows.
            betas: Adam's two decay rates.
            epsilon: Adam's denominator floor.
            device: Device the moments live on.
        """
        self.shape = shape
        self.learning_rate = learning_rate
        self.weight_decay = weight_decay
        self.beta1, self.beta2 = betas
        self.epsilon = epsilon
        self.step_count = 0
        self.mean_w = torch.zeros(shape, device=device)
        self.var_w = torch.zeros(shape, device=device)
        self.mean_b = torch.zeros(shape[0], device=device)
        self.var_b = torch.zeros(shape[0], device=device)

    @torch.no_grad()
    def step(
        self,
        weight: torch.Tensor,
        bias: torch.Tensor,
        grad_weight: torch.Tensor,
        grad_bias: torch.Tensor,
        rows: torch.Tensor,
    ) -> None:
        """Advance the chosen rows of weight and bias by one Adam step.

        Args:
            weight: The full weight matrix, changed in place.
            bias: The full bias vector, changed in place.
            grad_weight: Gradient of the full weight matrix.
            grad_bias: Gradient of the full bias vector.
            rows: Class indices to update.
        """
        self.step_count += 1
        bias1 = 1 - self.beta1**self.step_count
        bias2 = 1 - self.beta2**self.step_count
        for mean, var, param, grad in (
            (self.mean_w, self.var_w, weight, grad_weight),
            (self.mean_b, self.var_b, bias, grad_bias),
        ):
            selected = grad[rows]
            mean[rows] = self.beta1 * mean[rows] + (1 - self.beta1) * selected
            var[rows] = self.beta2 * var[rows] + (1 - self.beta2) * selected.square()
            update = (mean[rows] / bias1) / ((var[rows] / bias2).sqrt() + self.epsilon)
            param[rows] = param[rows] - self.learning_rate * (
                update + self.weight_decay * param[rows]
            )

    def state_dict(self) -> dict[str, torch.Tensor]:
        """Return the moments for a checkpoint."""
        return {
            "mean_w": self.mean_w,
            "var_w": self.var_w,
            "mean_b": self.mean_b,
            "var_b": self.var_b,
            "step_count": torch.tensor(self.step_count),
        }

    def load_state_dict(self, saved: dict[str, torch.Tensor]) -> None:
        """Restore moments written by state_dict."""
        self.mean_w = saved["mean_w"].clone()
        self.var_w = saved["var_w"].clone()
        self.mean_b = saved["mean_b"].clone()
        self.var_b = saved["var_b"].clone()
        self.step_count = int(saved["step_count"])


def random_crop_flip(
    inputs: torch.Tensor, pad: int, generator: torch.Generator
) -> torch.Tensor:
    """Return a batch of images shifted by a random offset and randomly flipped.

    Each image is moved on its own, so an augmented batch is still a batch of
    independent examples.

    Args:
        inputs: Images of shape (batch, channels, height, width).
        pad: Pixels of reflection padding before cropping.
        generator: Source of the random offsets and flips.

    Returns:
        A new batch of the same shape.
    """
    if pad <= 0:
        return inputs
    batch, channels, height, width = inputs.shape
    padded = torch.nn.functional.pad(inputs, (pad, pad, pad, pad), mode="reflect")
    padded_h, padded_w = height + 2 * pad, width + 2 * pad
    row = torch.randint(0, 2 * pad + 1, (batch,), generator=generator, device=inputs.device)
    col = torch.randint(0, 2 * pad + 1, (batch,), generator=generator, device=inputs.device)
    rows = row[:, None] + torch.arange(height, device=inputs.device)
    cols = col[:, None] + torch.arange(width, device=inputs.device)
    positions = (rows[:, :, None] * padded_w + cols[:, None, :]).reshape(batch, height * width)
    flat = padded.reshape(batch, channels, padded_h * padded_w)
    cropped = flat.gather(2, positions[:, None, :].expand(batch, channels, -1))
    cropped = cropped.reshape(batch, channels, height, width)
    flip = torch.rand(batch, generator=generator, device=inputs.device) < 0.5
    return torch.where(flip[:, None, None, None], cropped.flip(-1), cropped)


def random_resized_crop(
    inputs: torch.Tensor, generator: torch.Generator, scale: tuple[float, float]
) -> torch.Tensor:
    """Return a batch of images cropped to a random part and resized back.

    Each image gets its own window, so an augmented batch is still a batch of
    independent examples.

    Args:
        inputs: Images of shape (batch, channels, height, width).
        generator: Source of the random windows.
        scale: Smallest and largest share of the image a window may cover.

    Returns:
        A new batch of the same shape.
    """
    batch, channels, height, width = inputs.shape
    share = 1 - torch.rand(
        batch, generator=generator, device=inputs.device
    ) * (1 - scale[0])
    share = share.clamp(scale[0], scale[1])
    ratio = 0.75 + (4 / 3 - 0.75) * torch.rand(
        batch, generator=generator, device=inputs.device
    )
    window = (share * height * width).sqrt()
    crop_h = (window / ratio.sqrt()).round().clamp(8, height)
    crop_w = (window * ratio.sqrt()).round().clamp(8, width)
    top = (
        torch.rand(batch, generator=generator, device=inputs.device)
        * (height - crop_h + 1)
    ).floor()
    left = (
        torch.rand(batch, generator=generator, device=inputs.device)
        * (width - crop_w + 1)
    ).floor()
    pieces = [
        torch.nn.functional.interpolate(
            inputs[i : i + 1, :, int(top[i]) : int(top[i] + crop_h[i]),
                   int(left[i]) : int(left[i] + crop_w[i])],
            size=(height, width), mode="bilinear", align_corners=False,
        )
        for i in range(batch)
    ]
    return torch.cat(pieces)


def colour_jitter(
    inputs: torch.Tensor, generator: torch.Generator, strength: float
) -> torch.Tensor:
    """Return a batch with each image's brightness and contrast moved a little.

    Args:
        inputs: Images of shape (batch, channels, height, width), in [0, 1].
        generator: Source of the random factors.
        strength: Largest relative move of either factor.

    Returns:
        A new batch of the same shape, clipped to [0, 1].
    """
    batch = inputs.shape[0]
    brightness = 1 + strength * (
        2 * torch.rand(batch, 1, 1, 1, generator=generator, device=inputs.device) - 1
    )
    mean = inputs.mean(dim=(1, 2, 3), keepdim=True)
    contrast = 1 + strength * (
        2 * torch.rand(batch, 1, 1, 1, generator=generator, device=inputs.device) - 1
    )
    return ((inputs - mean) * contrast + mean * brightness).clamp_(0.0, 1.0)


def fixed_views(inputs: torch.Tensor, count: int) -> list[torch.Tensor]:
    """Return up to `count` fixed views of a batch, the first being the batch.

    A mirror image, then the image shifted down and right, then up and left.
    The views depend on no random state, so a given image is scored the same
    way whatever else is in the call.

    Args:
        inputs: Images of shape (batch, channels, height, width).
        count: How many views to return.

    Returns:
        A list of batches of the same shape.
    """
    height, width = inputs.shape[2], inputs.shape[3]
    views = [inputs]
    if count > 1:
        views.append(inputs.flip(-1))
    if count > 2:
        shift = min(2, height // 4, width // 4)
        padded = torch.nn.functional.pad(
            inputs, (shift, shift, shift, shift), mode="reflect"
        )
        views.append(padded[:, :, 2 * shift:, 2 * shift:])
        views.append(padded[:, :, :-2 * shift, :-2 * shift])
    return views[:count]

"""CIFAR-100 arrays, the per-run class order, splits and augmentation."""

import math
import pickle
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from torch import Tensor

from incremental_cifar.spec import ProblemSpec


@dataclass(frozen=True)
class ImageArrays:
    """A labelled image set held in host memory.

    Attributes:
        train_images: uint8 array, shape ``(n, 32, 32, 3)``, RGB.
        train_labels: int64 array of dataset class ids, shape ``(n,)``.
        test_images: uint8 array with the same layout as ``train_images``.
        test_labels: int64 array of dataset class ids for ``test_images``.
    """

    train_images: np.ndarray
    train_labels: np.ndarray
    test_images: np.ndarray
    test_labels: np.ndarray


@dataclass(frozen=True)
class LabelledImages:
    """Normalised images of the classes seen so far, on the run's device.

    Attributes:
        images: float32 tensor, shape ``(n, 3, 32, 32)``, without augmentation.
        labels: int64 positions into the increment's seen-class order.
    """

    images: Tensor
    labels: Tensor


def _read_split(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read one split of the CIFAR-100 "python version" archive.

    Args:
        path: The extracted ``train`` or ``test`` file.

    Returns:
        Images as uint8 ``(n, 32, 32, 3)`` and fine labels as int64 ``(n,)``.
    """
    with path.open("rb") as handle:
        record = pickle.load(handle, encoding="bytes")
    images = np.asarray(record[b"data"], dtype=np.uint8).reshape(-1, 3, 32, 32)
    return images.transpose(0, 2, 3, 1).copy(), np.asarray(
        record[b"fine_labels"], dtype=np.int64
    )


def load_cifar100(root: Path, include_test: bool = True) -> ImageArrays:
    """Load CIFAR-100 from an extracted ``cifar-100-python`` directory.

    Args:
        root: Directory containing the archive's ``train`` and ``test`` files.
        include_test: Read the test split. When false, the returned test
            arrays are empty and runs report validation accuracy only.

    Returns:
        The training images and, when requested, the test images.

    Raises:
        FileNotFoundError: A required file is missing.
    """
    train_images, train_labels = _read_split(root / "train")
    if include_test:
        test_images, test_labels = _read_split(root / "test")
    else:
        test_images = np.zeros((0, 32, 32, 3), dtype=np.uint8)
        test_labels = np.zeros((0,), dtype=np.int64)
    return ImageArrays(train_images, train_labels, test_images, test_labels)


def synthetic_arrays(spec: ProblemSpec, test_per_class: int, seed: int) -> ImageArrays:
    """Generate a small learnable stand-in for CIFAR-100.

    Each class is a fixed random low-resolution colour pattern plus pixel
    noise. Intended for fast checks of code paths, never for results.

    Args:
        spec: Supplies the class count and the images per class
            (``train_per_class + validation_per_class`` training images).
        test_per_class: Test images generated per class.
        seed: Seed for the patterns and the noise.

    Returns:
        Arrays laid out like CIFAR-100, with classes interleaved.
    """
    rng = np.random.default_rng(seed)
    coarse = rng.uniform(40.0, 215.0, size=(spec.num_classes, 4, 4, 3))
    patterns = coarse.repeat(8, axis=1).repeat(8, axis=2)

    def draw(per_class: int) -> tuple[np.ndarray, np.ndarray]:
        labels = np.tile(np.arange(spec.num_classes, dtype=np.int64), per_class)
        noise = rng.normal(0.0, 25.0, size=(labels.size, 32, 32, 3))
        return np.clip(patterns[labels] + noise, 0, 255).astype(np.uint8), labels

    train_images, train_labels = draw(spec.train_per_class + spec.validation_per_class)
    test_images, test_labels = draw(test_per_class)
    return ImageArrays(train_images, train_labels, test_images, test_labels)


def class_order(seed: int, num_classes: int) -> np.ndarray:
    """Return the order in which classes arrive in a run.

    Args:
        seed: The run's seed.
        num_classes: Number of dataset classes.

    Returns:
        A permutation of ``0..num_classes-1`` as int64. The same seed always
        gives the same order, independent of any other random draw.
    """
    return (
        np.random.default_rng([seed, 0xC1FA]).permutation(num_classes).astype(np.int64)
    )


def split_train_validation(
    labels: np.ndarray, spec: ProblemSpec
) -> tuple[np.ndarray, np.ndarray]:
    """Split the training images into training and validation indices.

    As in the paper's code, the first ``validation_per_class`` images of each
    class in dataset order are held out and the next ``train_per_class`` are
    used for training.

    Args:
        labels: Dataset class id of every training image.
        spec: Supplies the per-class counts.

    Returns:
        Sorted training indices and sorted validation indices into ``labels``.

    Raises:
        ValueError: A class has fewer images than the two counts require.
    """
    train_parts: list[np.ndarray] = []
    validation_parts: list[np.ndarray] = []
    needed = spec.validation_per_class + spec.train_per_class
    for class_id in range(spec.num_classes):
        indices = np.flatnonzero(labels == class_id)
        if indices.size < needed:
            raise ValueError(
                f"class {class_id} has {indices.size} images; {needed} required"
            )
        validation_parts.append(indices[: spec.validation_per_class])
        train_parts.append(indices[spec.validation_per_class : needed])
    return np.sort(np.concatenate(train_parts)), np.sort(
        np.concatenate(validation_parts)
    )


def to_device(
    images: np.ndarray,
    labels: np.ndarray,
    seen: np.ndarray,
    spec: ProblemSpec,
    device: torch.device,
) -> LabelledImages:
    """Select the images of the seen classes and move them to the device.

    Args:
        images: uint8 images, shape ``(n, 32, 32, 3)``.
        labels: Dataset class id of each image.
        seen: Dataset class ids seen so far, in arrival order.
        spec: Supplies the normalisation constants.
        device: Destination device.

    Returns:
        Normalised float32 images in ``(n, 3, 32, 32)`` layout with each label
        replaced by its class's position in ``seen``.
    """
    position = np.full(spec.num_classes, -1, dtype=np.int64)
    position[seen] = np.arange(seen.size)
    keep = position[labels] >= 0
    pixels = (
        torch.from_numpy(images[keep]).to(device).permute(0, 3, 1, 2).float() / 255.0
    )
    mean = torch.tensor(spec.channel_mean, device=device).view(1, 3, 1, 1)
    std = torch.tensor(spec.channel_std, device=device).view(1, 3, 1, 1)
    return LabelledImages(
        (pixels - mean) / std, torch.from_numpy(position[labels[keep]]).to(device)
    )


def augment(images: Tensor, spec: ProblemSpec, generator: torch.Generator) -> Tensor:
    """Apply the training augmentation to a mini-batch.

    Each image is independently flipped left-right with probability one half,
    cropped back to its size at a random offset after reflect padding, and
    rotated anticlockwise by an angle drawn uniformly from zero to
    ``spec.max_rotation_degrees``. Rotation takes the nearest source pixel,
    as torchvision's default does, and fills uncovered corners with zero,
    the normalised mean.

    Args:
        images: Normalised float32 images, shape ``(batch, 3, h, w)``.
        spec: Supplies the padding and the rotation range.
        generator: Source of every random draw; it must live on the images'
            device.

    Returns:
        A new tensor with the same shape and device as ``images``.
    """
    batch, _, height, width = images.shape
    device = images.device

    def uniform(*shape: int) -> Tensor:
        return torch.rand(*shape, device=device, generator=generator)

    flip = uniform(batch) < 0.5
    out = torch.where(flip.view(batch, 1, 1, 1), images.flip(3), images)

    pad = spec.crop_padding
    if pad > 0:
        padded = F.pad(out, (pad, pad, pad, pad), mode="reflect")
        top = (uniform(batch) * (2 * pad + 1)).long().clamp_(max=2 * pad)
        left = (uniform(batch) * (2 * pad + 1)).long().clamp_(max=2 * pad)
        rows = (top.view(batch, 1) + torch.arange(height, device=device)).view(
            batch, 1, height, 1
        )
        cols = (left.view(batch, 1) + torch.arange(width, device=device)).view(
            batch, 1, 1, width
        )
        index = torch.arange(batch, device=device).view(batch, 1, 1, 1)
        channel = torch.arange(out.shape[1], device=device).view(1, -1, 1, 1)
        out = padded[index, channel, rows, cols]

    if spec.max_rotation_degrees > 0:
        angle = uniform(batch) * math.radians(spec.max_rotation_degrees)
        cos, sin = torch.cos(angle), torch.sin(angle)
        zero = torch.zeros_like(cos)
        theta = torch.stack(
            [
                torch.stack([cos, -sin, zero], dim=1),
                torch.stack([sin, cos, zero], dim=1),
            ],
            dim=1,
        )
        grid = F.affine_grid(theta, list(out.shape), align_corners=False)
        out = F.grid_sample(
            out, grid, mode="nearest", padding_mode="zeros", align_corners=False
        )
    return out

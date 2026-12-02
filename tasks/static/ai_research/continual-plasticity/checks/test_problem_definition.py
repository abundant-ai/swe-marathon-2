"""The packaged problem matches the paper's class-incremental CIFAR-100 setting."""

import numpy as np
import pytest
import torch
from incremental_cifar import data
from incremental_cifar.baselines import (
    SgdConfig,
    continual_backprop,
    shrink_and_perturb,
)
from incremental_cifar.baselines.sgd import step_size_at
from incremental_cifar.resnet import build_resnet18
from incremental_cifar.spec import PAPER_SPEC, ProblemSpec


def test_paper_schedule_constants() -> None:
    """Twenty increments of five classes and 200 epochs, 450/50 split, batch 90."""
    spec = PAPER_SPEC
    assert spec.num_increments == 20
    assert [spec.classes_seen(i) for i in (0, 1, 19)] == [5, 10, 100]
    assert spec.num_increments * spec.epochs_per_increment == 4000
    assert (spec.train_per_class, spec.validation_per_class, spec.batch_size) == (
        450,
        50,
        90,
    )
    assert (spec.crop_padding, spec.max_rotation_degrees) == (4, 15.0)


def test_spec_rejects_partial_increments() -> None:
    """Class counts that leave a partial increment are refused."""
    with pytest.raises(ValueError):
        ProblemSpec(num_classes=12, initial_classes=5, classes_per_increment=5)
    with pytest.raises(ValueError):
        PAPER_SPEC.classes_seen(20)


def test_base_step_size_schedule() -> None:
    """The base system uses 0.1, 0.02, 0.004 and 0.0008 from epochs 0, 60, 120, 160."""
    config = SgdConfig()
    observed = [
        step_size_at(config, epoch, 200)
        for epoch in (0, 59, 60, 119, 120, 159, 160, 199)
    ]
    assert observed == pytest.approx(
        [0.1, 0.1, 0.02, 0.02, 0.004, 0.004, 0.0008, 0.0008]
    )
    assert (config.momentum, config.weight_decay, config.early_stopping) == (
        0.9,
        5e-4,
        True,
    )


def test_paper_variant_hyperparameters() -> None:
    """Shrink and Perturb and continual backpropagation use the paper's chosen values."""
    assert shrink_and_perturb().config.noise_std == 1e-5
    cbp = continual_backprop().config
    assert (cbp.replacement_rate, cbp.maturity_threshold, cbp.utility_decay) == (
        1e-5,
        1000,
        0.99,
    )


def test_resnet_shape_and_features() -> None:
    """The network has 100 outputs, biased convolutions and 17 recorded features."""
    torch.manual_seed(0)
    net = build_resnet18(100)
    features: list[torch.Tensor] = []
    logits = net(torch.randn(2, 3, 32, 32), features)
    assert logits.shape == (2, 100)
    assert len(features) == 17
    assert features[0].shape == (2, 64, 32, 32)
    assert features[-1].shape == (2, 512)
    convolutions = [m for m in net.modules() if isinstance(m, torch.nn.Conv2d)]
    assert len(convolutions) == 20 and all(m.bias is not None for m in convolutions)
    assert sum(p.numel() for p in net.parameters()) == 11_224_932
    assert torch.equal(net(torch.ones(1, 3, 32, 32)), net(torch.ones(1, 3, 32, 32), []))


def test_class_order_is_a_seeded_permutation() -> None:
    """A seed always gives the same permutation and seeds differ."""
    first = data.class_order(3, 100)
    assert sorted(first.tolist()) == list(range(100))
    assert np.array_equal(first, data.class_order(3, 100))
    assert not np.array_equal(first, data.class_order(4, 100))


def test_validation_split_takes_first_images_of_each_class(
    tiny_spec: ProblemSpec,
) -> None:
    """The first images of each class are held out and the rest train."""
    labels = np.tile(np.arange(tiny_spec.num_classes), 16)
    train, validation = data.split_train_validation(labels, tiny_spec)
    assert train.size == 72 and validation.size == 24
    assert not set(train) & set(validation)
    assert validation.max() < 4 * tiny_spec.num_classes
    with pytest.raises(ValueError):
        data.split_train_validation(labels[:30], tiny_spec)


def test_to_device_relabels_by_arrival_order(
    tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """Only seen classes are kept and labels become positions in the seen order."""
    seen = np.array([4, 1])
    subset = data.to_device(
        tiny_arrays.test_images,
        tiny_arrays.test_labels,
        seen,
        tiny_spec,
        torch.device("cpu"),
    )
    assert subset.images.shape == (12, 3, 32, 32)
    kept = tiny_arrays.test_labels[np.isin(tiny_arrays.test_labels, seen)]
    assert subset.labels.tolist() == [0 if label == 4 else 1 for label in kept]


def test_augmentation_is_seeded_and_shape_preserving() -> None:
    """The same generator state gives the same batch; disabled transforms leave flips only."""
    images = torch.randn(16, 3, 32, 32)

    def generator() -> torch.Generator:
        return torch.Generator().manual_seed(7)

    first = data.augment(images, PAPER_SPEC, generator())
    assert first.shape == images.shape
    assert torch.equal(first, data.augment(images, PAPER_SPEC, generator()))
    assert not torch.equal(first, images)
    flips_only = ProblemSpec(crop_padding=0, max_rotation_degrees=0.0)
    flipped = data.augment(images, flips_only, generator())
    for original, result in zip(images, flipped):
        assert torch.equal(result, original) or torch.equal(result, original.flip(2))

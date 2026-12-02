"""The packaged problem matches the paper's class-incremental CIFAR-100 setting.

Everything here runs in the test process: constants, the network, the class
order, the split, relabelling and the augmentation. Values marked GOLDEN are
pinned because the stored reference runs depend on them.
"""

import itertools
import math
from dataclasses import replace

import numpy as np
import pytest
import torch
from incremental_cifar import PAPER_SPEC as EXPORTED_PAPER_SPEC
from incremental_cifar import TASK_SPEC as EXPORTED_SPEC
from incremental_cifar import baselines, data, protocol, session
from incremental_cifar.baselines import SgdConfig
from incremental_cifar.baselines.sgd import drop_epoch, step_size_at
from incremental_cifar.resnet import ResNet18, build_resnet18
from incremental_cifar.spec import PAPER_SPEC, TASK_SPEC, ProblemSpec

# GOLDEN. data.class_order(3, 100) with numpy 2.x. Changing the class-order
# rule, or a numpy release that changes Generator.permutation, changes this
# list and invalidates every stored reference run: regenerate them all.
GOLDEN_ORDER_SEED_3 = [
    44, 88, 14, 94, 40, 85, 77, 43, 6, 83, 4, 29, 73, 76, 98, 89, 10, 47, 60, 51,
    52, 97, 11, 70, 75, 34, 74, 57, 68, 8, 82, 32, 19, 1, 0, 64, 48, 95, 27, 79,
    71, 87, 24, 12, 81, 37, 59, 23, 20, 36, 49, 53, 26, 80, 30, 18, 5, 25, 22, 7,
    90, 65, 61, 93, 13, 17, 54, 2, 16, 9, 42, 66, 35, 45, 33, 41, 15, 56, 38, 84,
    58, 69, 86, 91, 3, 63, 92, 99, 39, 21, 55, 31, 62, 72, 28, 78, 50, 46, 67, 96,
]  # fmt: skip
GOLDEN_ORDER_SEED_0_START = [35, 9, 86, 30, 16, 29, 15, 14, 93, 74]

# GOLDEN. session.derived_seed(3, purpose). These seed the training stream,
# the initial weights and the learner's own draws. Changing the derivation
# invalidates every stored reference run.
GOLDEN_DERIVED_SEEDS_3 = {
    "stream": 7588612064177634371,
    "weights": 6775949965284248869,
    "learner": 3565729059967959842,
}


def seeded(seed: int) -> torch.Generator:
    """Return a new CPU generator in a known state.

    Used by the augmentation checks, which compare draws between calls.

    Args:
        seed: Seed of the generator.

    Returns:
        A generator that no other code holds.
    """
    return torch.Generator().manual_seed(seed)


def test_task_schedule_constants() -> None:
    """Twenty increments of five classes and 3 epochs, 450/50 split, batch 90.

    The task's problem is the one default of ``ProblemSpec``. The paper's
    problem differs from it in the increment length alone.
    """
    spec = TASK_SPEC
    assert spec == ProblemSpec() and EXPORTED_SPEC is spec
    assert EXPORTED_PAPER_SPEC is PAPER_SPEC
    assert PAPER_SPEC == replace(TASK_SPEC, epochs_per_increment=200)
    assert PAPER_SPEC.num_increments * PAPER_SPEC.epochs_per_increment == 4000
    assert (spec.num_classes, spec.initial_classes, spec.classes_per_increment) == (
        100,
        5,
        5,
    )
    assert spec.num_increments == 20
    assert [spec.classes_seen(i) for i in (0, 1, 8, 19)] == [5, 10, 45, 100]
    assert spec.epochs_per_increment == 3
    assert spec.num_increments * spec.epochs_per_increment == 60
    assert (spec.train_per_class, spec.validation_per_class, spec.batch_size) == (
        450,
        50,
        90,
    )
    assert (spec.crop_padding, spec.max_rotation_degrees) == (4, 15.0)
    assert spec.channel_mean == (0.5071, 0.4865, 0.4409)
    assert spec.channel_std == (0.2673, 0.2564, 0.2762)
    steps = sum(
        math.ceil(spec.train_per_class * spec.classes_seen(i) / spec.batch_size)
        * spec.epochs_per_increment
        for i in range(spec.num_increments)
    )
    assert steps == 15_750
    assert all(
        spec.train_per_class * spec.classes_seen(i) % spec.batch_size == 0
        for i in range(spec.num_increments)
    )


def test_run_command_defaults_to_the_task_length() -> None:
    """Without ``--epochs-per-increment`` the command runs ``TASK_SPEC``."""
    from incremental_cifar import __main__ as cli

    assert cli.TASK_SPEC is TASK_SPEC
    options = cli.build_parser().parse_args(
        ["run", "--learner", "a:b", "--seed", "0", "--output", "x.json"]
    )
    assert options.epochs_per_increment is None
    paper = cli.build_parser().parse_args(
        ["run", "--learner", "a:b", "--seed", "0", "--output", "x.json"]
        + ["--epochs-per-increment", "200"]
    )
    assert replace(TASK_SPEC, epochs_per_increment=paper.epochs_per_increment) == (
        PAPER_SPEC
    )


def test_spec_rejects_partial_increments_and_bad_counts() -> None:
    """Class counts that leave a partial increment, and non-positive sizes, are refused."""
    with pytest.raises(ValueError):
        ProblemSpec(num_classes=12, initial_classes=5, classes_per_increment=5)
    with pytest.raises(ValueError):
        ProblemSpec(num_classes=5, initial_classes=10)
    for field in (
        "num_classes",
        "initial_classes",
        "classes_per_increment",
        "epochs_per_increment",
        "batch_size",
        "eval_batch_size",
    ):
        with pytest.raises(ValueError):
            replace(PAPER_SPEC, **{field: 0})
    for outside in (-1, 20):
        with pytest.raises(ValueError):
            PAPER_SPEC.classes_seen(outside)
    single = ProblemSpec(num_classes=5, initial_classes=5)
    assert single.num_increments == 1 and single.classes_seen(0) == 5


def test_base_step_size_schedule() -> None:
    """Step size 0.1, then x0.2 at 30%, 60% and 80% of an increment.

    A drop at fraction ``f`` of ``E`` epochs takes effect at epoch
    ``ceil(f * E)``: epochs 60, 120 and 160 of the paper's 200. The task's 3
    epochs run at 0.1, 0.02 and 0.004, and the 80% drop is not reached.
    """
    config = SgdConfig()
    assert TASK_SPEC.epochs_per_increment == 3
    task = [step_size_at(config, epoch, 3) for epoch in range(3)]
    assert task == pytest.approx([0.1, 0.02, 0.004])
    assert [drop_epoch(f, 3) for f in config.milestones] == [1, 2, 3]
    assert [drop_epoch(f, 200) for f in config.milestones] == [60, 120, 160]
    assert [drop_epoch(f, 20) for f in config.milestones] == [6, 12, 16]
    # Every length keeps the paper's values in the paper's order.
    for length in range(1, 41):
        sizes = [step_size_at(config, epoch, length) for epoch in range(length)]
        assert sizes[0] == pytest.approx(0.1)
        assert all(
            later == pytest.approx(earlier) or later == pytest.approx(0.2 * earlier)
            for earlier, later in itertools.pairwise(sizes)
        ), length
    twenty = [step_size_at(config, epoch, 20) for epoch in (0, 5, 6, 11, 12, 16, 19)]
    assert twenty == pytest.approx([0.1, 0.1, 0.02, 0.02, 0.004, 0.0008, 0.0008])
    observed = [
        step_size_at(config, epoch, 200)
        for epoch in (0, 59, 60, 119, 120, 159, 160, 199)
    ]
    assert observed == pytest.approx(
        [0.1, 0.1, 0.02, 0.02, 0.004, 0.004, 0.0008, 0.0008]
    )
    shortened = [step_size_at(config, epoch, 10) for epoch in range(10)]
    assert shortened == pytest.approx(
        [0.1] * 3 + [0.02] * 3 + [0.004] * 2 + [0.0008] * 2
    )


def test_paper_variant_hyperparameters() -> None:
    """Each supplied system is the base system with exactly its one change."""
    base = baselines.base().config
    assert base == SgdConfig(
        step_size=0.1,
        momentum=0.9,
        weight_decay=5e-4,
        decay_factor=0.2,
        milestones=(0.3, 0.6, 0.8),
        early_stopping=True,
        reset_head=False,
        reset_network=False,
        noise_std=0.0,
        replacement_rate=0.0,
        maturity_threshold=1000,
        utility_decay=0.99,
    )
    assert baselines.retrained().config == replace(base, reset_network=True)
    assert baselines.head_resetting().config == replace(base, reset_head=True)
    assert baselines.shrink_and_perturb().config == replace(base, noise_std=1e-5)
    assert baselines.continual_backprop().config == replace(
        base, replacement_rate=1e-5, maturity_threshold=1000, utility_decay=0.99
    )
    assert baselines.base() is not baselines.base()


def test_resnet_shape_and_features() -> None:
    """The network has 11,224,932 parameters, 142 state entries, biased convolutions and 17 features."""
    torch.manual_seed(0)
    net = build_resnet18(100)
    assert net.training
    assert sum(p.numel() for p in net.parameters()) == 11_224_932
    state = net.state_dict()
    assert len(state) == 142
    assert sum(1 for name in state if name.endswith("num_batches_tracked")) == 20
    convolutions = [m for m in net.modules() if isinstance(m, torch.nn.Conv2d)]
    assert len(convolutions) == 20 and all(m.bias is not None for m in convolutions)
    assert (net.conv1.kernel_size, net.conv1.stride) == ((3, 3), (1, 1))
    assert not any(isinstance(m, torch.nn.MaxPool2d) for m in net.modules())
    assert (net.fc.in_features, net.fc.out_features) == (512, 100)

    features: list[torch.Tensor] = []
    images = torch.randn(2, 3, 32, 32)
    logits = net(images, features)
    assert logits.shape == (2, 100)
    assert len(features) == 17
    assert features[0].shape == (2, 64, 32, 32)
    assert [f.shape[1] for f in features] == [64] * 5 + [128] * 4 + [256] * 4 + [
        512
    ] * 4
    assert features[-1].shape == (2, 512)
    net.eval()
    with torch.no_grad():
        assert torch.equal(net(images), net(images, []))


def test_state_layout_describes_the_network() -> None:
    """The wire layout lists every state entry with its shape and dtype, 44,938,288 bytes in all."""
    layout = protocol.state_layout(100)
    state = ResNet18(100).state_dict()
    assert [name for name, _, _ in layout] == list(state)
    assert all(tuple(state[name].shape) == shape for name, shape, _ in layout)
    assert {dtype for _, _, dtype in layout} == {"float32", "int64"}
    assert protocol.layout_size(layout) == 11_224_932 * 4 + 9_600 * 4 + 20 * 8
    assert protocol.layout_size(layout) == 44_938_288
    assert protocol.layout_size(protocol.state_layout(6)) == 44_938_288 - 94 * 513 * 4


def test_initialisation_follows_the_paper_code() -> None:
    """Kaiming-normal weights, zero biases, unit batch-norm scales, drawn from the global generator."""
    torch.manual_seed(1)
    first = build_resnet18(100)
    torch.manual_seed(1)
    second = build_resnet18(100)
    assert all(
        torch.equal(a, b)
        for a, b in zip(first.state_dict().values(), second.state_dict().values())
    )
    torch.manual_seed(2)
    other = build_resnet18(100)
    assert not torch.equal(first.conv1.weight, other.conv1.weight)
    for module in first.modules():
        if isinstance(module, torch.nn.Conv2d):
            fan_in = module.in_channels * module.kernel_size[0] * module.kernel_size[1]
            if module.weight.numel() > 10_000:
                assert float(module.weight.detach().std()) == pytest.approx(
                    math.sqrt(2.0 / fan_in), rel=0.05
                )
            assert torch.count_nonzero(module.bias) == 0
        elif isinstance(module, torch.nn.BatchNorm2d):
            assert torch.all(module.weight == 1) and torch.all(module.bias == 0)
            assert torch.all(module.running_mean == 0)
            assert torch.all(module.running_var == 1)
    assert float(first.fc.weight.detach().std()) == pytest.approx(
        math.sqrt(1 / 512), rel=0.05
    )
    assert torch.count_nonzero(first.fc.bias) == 0


def test_class_order_golden_values() -> None:
    """The class order of a seed is pinned; see the GOLDEN note at the top of this file."""
    assert data.class_order(3, 100).tolist() == GOLDEN_ORDER_SEED_3
    assert data.class_order(0, 100)[:10].tolist() == GOLDEN_ORDER_SEED_0_START
    assert data.class_order(3, 100).dtype == np.int64


def test_class_order_is_a_seeded_permutation() -> None:
    """A seed always gives the same permutation, seeds differ, and no global generator matters."""
    first = data.class_order(3, 100)
    assert sorted(first.tolist()) == list(range(100))
    np.random.seed(123)
    torch.manual_seed(123)
    assert np.array_equal(first, data.class_order(3, 100))
    assert not np.array_equal(first, data.class_order(4, 100))
    orders = {tuple(data.class_order(seed, 100).tolist()) for seed in range(50)}
    assert len(orders) == 50


def test_derived_seeds_golden_values() -> None:
    """Each purpose of a run has its own pinned 63-bit seed, none of them the run's seed."""
    derived = {
        purpose: session.derived_seed(3, purpose) for purpose in GOLDEN_DERIVED_SEEDS_3
    }
    assert derived == GOLDEN_DERIVED_SEEDS_3
    assert all(0 <= value < 2**63 for value in derived.values())
    assert session.derived_seed(4, "stream") != derived["stream"]


def test_derived_seed_is_a_label_not_a_secret() -> None:
    """Trying candidate seeds recovers the run's seed, and the documentation does not say otherwise."""
    given = session.derived_seed(1234, "learner")
    found = [
        seed for seed in range(2000) if session.derived_seed(seed, "learner") == given
    ]
    assert found == [1234]
    text = " ".join((session.derived_seed.__doc__ or "").split())
    assert "a hash of the run's seed" in text
    assert "cannot be turned back" not in text


def test_validation_split_takes_first_images_of_each_class(
    tiny_spec: ProblemSpec,
) -> None:
    """Per class, the first images in dataset order are held out, the next ones train, the rest are unused."""
    rng = np.random.default_rng(5)
    labels = rng.permutation(np.repeat(np.arange(tiny_spec.num_classes), 20))
    train, validation = data.split_train_validation(labels, tiny_spec)
    assert train.size == 72 and validation.size == 24
    assert np.array_equal(train, np.sort(train))
    assert np.array_equal(validation, np.sort(validation))
    for class_id in range(tiny_spec.num_classes):
        of_class = np.flatnonzero(labels == class_id)
        assert (
            validation[labels[validation] == class_id].tolist() == of_class[:4].tolist()
        )
        assert train[labels[train] == class_id].tolist() == of_class[4:16].tolist()
    assert not set(train) & set(validation)
    with pytest.raises(ValueError):
        data.split_train_validation(labels[:30], tiny_spec)
    paper_labels = np.tile(np.arange(100), 500)
    paper_train, paper_validation = data.split_train_validation(
        paper_labels, PAPER_SPEC
    )
    assert (paper_train.size, paper_validation.size) == (45_000, 5_000)


def test_to_device_relabels_by_arrival_order_and_normalises(
    tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """Only seen classes are kept, labels become positions in the seen order, pixels are normalised."""
    seen = np.array([4, 1])
    subset = data.to_device(
        tiny_arrays.test_images,
        tiny_arrays.test_labels,
        seen,
        tiny_spec,
        torch.device("cpu"),
    )
    assert subset.images.shape == (12, 3, 32, 32)
    assert subset.images.dtype == torch.float32 and subset.labels.dtype == torch.int64
    keep = np.isin(tiny_arrays.test_labels, seen)
    kept = tiny_arrays.test_labels[keep]
    assert subset.labels.tolist() == [0 if label == 4 else 1 for label in kept]
    source = tiny_arrays.test_images[keep][3]
    for channel in range(3):
        expected = (
            source[5, 9, channel] / 255.0 - tiny_spec.channel_mean[channel]
        ) / tiny_spec.channel_std[channel]
        assert float(subset.images[3, channel, 5, 9]) == pytest.approx(
            expected, abs=1e-6
        )
    nothing = data.to_device(
        tiny_arrays.test_images[:0],
        tiny_arrays.test_labels[:0],
        seen,
        tiny_spec,
        torch.device("cpu"),
    )
    assert nothing.images.shape == (0, 3, 32, 32)


def test_flip_alone_gives_the_image_or_its_mirror() -> None:
    """With crop and rotation off, each image comes back unchanged or mirrored left-right, about half each."""
    spec = replace(PAPER_SPEC, crop_padding=0, max_rotation_degrees=0.0)
    images = torch.randn(2000, 3, 8, 8)
    result = data.augment(images, spec, seeded(7))
    same = (result == images).flatten(1).all(1)
    mirrored = (result == images.flip(3)).flatten(1).all(1)
    assert bool((same ^ mirrored).all())
    assert 0.45 < float(mirrored.float().mean()) < 0.55


def test_crop_offsets_cover_zero_to_eight_with_reflect_padding() -> None:
    """Each crop is the image shifted by 0..8 pixels of a 4-pixel reflect padding, all offsets occurring.

    The input is a ramp whose every value is unique, so each output names its
    flip and offsets. Reflection is computed here by index arithmetic: padded
    position ``p`` shows source ``p - 4``, mirrored about 0 and about 31
    without repeating the edge pixel.
    """
    spec = replace(PAPER_SPEC, max_rotation_degrees=0.0)
    ramp = torch.arange(3 * 32 * 32, dtype=torch.float32).view(3, 32, 32)

    def reflect(position: int) -> int:
        """Return the source index shown at a position of the padded axis."""
        source = position - 4
        return -source if source < 0 else 62 - source if source > 31 else source

    candidates: dict[bytes, tuple[bool, int, int]] = {}
    for flipped in (False, True):
        image = ramp.flip(2) if flipped else ramp
        for top in range(9):
            rows = [reflect(top + r) for r in range(32)]
            for left in range(9):
                columns = [reflect(left + c) for c in range(32)]
                crop = image[:, rows][:, :, columns]
                candidates[crop.numpy().tobytes()] = (flipped, top, left)
    assert len(candidates) == 162
    assert reflect(0) == 4 and reflect(3) == 1 and reflect(39) == 27

    result = data.augment(ramp.expand(4000, 3, 32, 32), spec, seeded(11))
    found = [candidates.get(image.numpy().tobytes()) for image in result]
    assert all(entry is not None for entry in found)
    assert {entry[1] for entry in found} == set(range(9))
    assert {entry[2] for entry in found} == set(range(9))
    counts = np.zeros((9, 9), dtype=int)
    for _, top, left in found:
        counts[top, left] += 1
    assert counts.min() >= 20 and counts.max() <= 90


def rotation_draws(
    batch: int, seed: int, max_degrees: float
) -> tuple[torch.Tensor, torch.Tensor]:
    """Repeat the draws ``augment`` makes when cropping is off.

    The draw order is part of the stream's definition: one uniform number per
    image for the flip, then one per image for the angle. Used by the
    rotation checks to know each image's flip and angle.

    Args:
        batch: Number of images.
        seed: Seed given to :func:`seeded` for the ``augment`` call.
        max_degrees: The spec's largest rotation angle.

    Returns:
        A boolean flip decision and an angle in radians for each image.
    """
    generator = seeded(seed)
    flips = torch.rand(batch, generator=generator) < 0.5
    angles = torch.rand(batch, generator=generator) * math.radians(max_degrees)
    return flips, angles


def test_rotation_matches_hand_computed_nearest_sampling() -> None:
    """Every output pixel is the nearest source pixel under an anticlockwise rotation, or zero outside.

    Expected values are computed here pixel by pixel in float64. With pixel
    centres at ``(c - 15.5, r - 15.5)`` and y pointing down, output pixel
    ``(x, y)`` shows source ``(x cos a - y sin a, x sin a + y cos a)``, which
    turns the picture anticlockwise by ``a`` for a viewer. Pixels whose
    source lies within 0.001 of a pixel boundary are left out.
    """
    spec = replace(PAPER_SPEC, crop_padding=0)
    batch = 6
    images = torch.randn(batch, 3, 32, 32, generator=seeded(0))
    result = data.augment(images, spec, seeded(21))
    flips, angles = rotation_draws(batch, 21, spec.max_rotation_degrees)
    assert float(angles.max()) > math.radians(5)
    compared = 0
    for index in range(batch):
        source = images[index].flip(2) if flips[index] else images[index]
        angle = float(angles[index].double())
        cos, sin = math.cos(angle), math.sin(angle)
        for row in range(32):
            for column in range(32):
                x, y = column - 15.5, row - 15.5
                source_x = x * cos - y * sin + 15.5
                source_y = x * sin + y * cos + 15.5
                if min(abs(source_x % 1 - 0.5), abs(source_y % 1 - 0.5)) < 1e-3:
                    continue
                nearest_x, nearest_y = round(source_x), round(source_y)
                inside = 0 <= nearest_x < 32 and 0 <= nearest_y < 32
                expected = source[:, nearest_y, nearest_x] if inside else torch.zeros(3)
                assert torch.equal(result[index, :, row, column], expected)
                compared += 1
    assert compared > 0.99 * batch * 32 * 32


def test_rotation_is_anticlockwise_by_at_most_fifteen_degrees() -> None:
    """A block right of centre moves up by the drawn angle, never down, never past 15 degrees."""
    spec = replace(PAPER_SPEC, crop_padding=0)
    batch = 400
    block = torch.zeros(3, 32, 32)
    block[:, 14:18, 24:28] = 1.0
    result = data.augment(block.expand(batch, 3, 32, 32), spec, seeded(5))
    flips, angles = rotation_draws(batch, 5, spec.max_rotation_degrees)
    weights = result[:, 0]
    rows = torch.arange(32.0).view(1, 32, 1)
    columns = torch.arange(32.0).view(1, 1, 32)
    mass = weights.sum((1, 2))
    centre_row = (weights * rows).sum((1, 2)) / mass
    centre_column = (weights * columns).sum((1, 2)) / mass
    # Mirrored images carry the block on the left; mirror the measurement back.
    horizontal = torch.where(flips, 15.5 - centre_column, centre_column - 15.5)
    vertical = torch.where(flips, centre_row - 15.5, 15.5 - centre_row)
    measured = torch.rad2deg(torch.atan2(vertical, horizontal))
    assert float((measured - torch.rad2deg(angles)).abs().max()) < 3.0
    assert float(measured.min()) > -3.0 and float(measured.max()) < 18.0
    assert float(measured.max()) > 12.0 and float(measured.min()) < 3.0
    assert float(torch.rad2deg(angles).max()) <= 15.0 and float(angles.min()) >= 0.0
    steep = angles > math.radians(8)
    assert bool(
        (torch.where(flips, -1.0, 1.0)[steep] * (15.5 - centre_row[steep]) > 0.5).all()
    )


def test_rotation_takes_source_pixels_and_fills_corners_with_zero() -> None:
    """Rotation invents no pixel value: outputs are source values or the zero fill; small angles change nothing."""
    spec = replace(PAPER_SPEC, crop_padding=0)
    images = torch.randn(8, 3, 32, 32, generator=seeded(3))
    result = data.augment(images, spec, seeded(9))
    for source, rotated in zip(images, result):
        values = set(source.flatten().tolist()) | {0.0}
        assert set(rotated.flatten().tolist()) <= values
    ones = torch.ones(64, 3, 32, 32)
    turned = data.augment(ones, spec, seeded(9))
    _, angles = rotation_draws(64, 9, spec.max_rotation_degrees)
    steep = angles > math.radians(10)
    assert bool(steep.any())
    assert bool((turned[steep][:, :, 0, 0] == 0).all())
    assert bool((turned[:, :, 12:20, 12:20] == 1).all())
    # At one degree no pixel centre moves by half a pixel, so nearest sampling is exact.
    slight = replace(spec, max_rotation_degrees=1.0)
    barely = data.augment(images, slight, seeded(9))
    for source, rotated in zip(images, barely):
        assert torch.equal(rotated, source) or torch.equal(rotated, source.flip(2))


def test_augmentation_is_determined_by_the_generator_state() -> None:
    """One generator state gives one batch; the generator advances; the input and the global generator are untouched."""
    images = torch.randn(16, 3, 32, 32)
    kept = images.clone()
    first = data.augment(images, PAPER_SPEC, seeded(7))
    assert first.shape == images.shape and first.dtype == torch.float32
    assert torch.equal(images, kept)
    assert torch.equal(first, data.augment(images, PAPER_SPEC, seeded(7)))
    assert not torch.equal(first, data.augment(images, PAPER_SPEC, seeded(8)))
    assert not torch.equal(first, images)
    generator = seeded(7)
    data.augment(images, PAPER_SPEC, generator)
    assert not torch.equal(first, data.augment(images, PAPER_SPEC, generator))
    torch.manual_seed(0)
    before = torch.get_rng_state()
    data.augment(images, PAPER_SPEC, seeded(7))
    assert torch.equal(before, torch.get_rng_state())


def test_training_stream_uses_a_cpu_generator_seeded_for_the_stream(
    tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """The stream is: per epoch one CPU ``randperm``, then one ``augment`` call per mini-batch.

    ``session._batches`` is the only producer of mini-batches. Rebuilding its
    output from a CPU generator pins the order of draws, which makes the
    stream identical on every machine whatever device the learner uses.
    """
    seen = data.class_order(3, tiny_spec.num_classes)[:4]
    train_index, _ = data.split_train_validation(tiny_arrays.train_labels, tiny_spec)
    train = data.to_device(
        tiny_arrays.train_images[train_index],
        tiny_arrays.train_labels[train_index],
        seen,
        tiny_spec,
        torch.device("cpu"),
    )
    produced = list(session._batches(train, tiny_spec, seeded(99)))
    generator = seeded(99)
    assert generator.device == torch.device("cpu")
    expected: list[tuple[int, bytes | None]] = []
    for epoch in range(tiny_spec.epochs_per_increment):
        order = torch.randperm(48, generator=generator)
        assert sorted(order.tolist()) == list(range(48))
        for start in range(0, 48, tiny_spec.batch_size):
            chosen = order[start : start + tiny_spec.batch_size]
            images = data.augment(train.images[chosen], tiny_spec, generator)
            expected.append((epoch, protocol.pack_batch(images, train.labels[chosen])))
        expected.append((epoch, None))
    assert produced == expected
    assert len(produced) == 2 * (6 + 1)

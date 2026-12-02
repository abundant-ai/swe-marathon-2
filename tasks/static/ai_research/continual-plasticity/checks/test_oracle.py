"""Checks of the reference solution: the load-balanced learner in ``solution/learner``.

They run on a CPU with synthetic images. They establish that the learner is
a faithful transcription of the published controller, that what it hands to
the harness is a plain ResNet-18 state dict computing the training-time
network's function, and that it runs through the real learner process. They
say nothing about accuracy on CIFAR-100.
"""

import copy
import io
import lzma
import sys
import tarfile
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")

from incremental_cifar import data, session
from incremental_cifar.learner import Increment, RunContext
from incremental_cifar.resnet import ResNet18, build_resnet18
from incremental_cifar.spec import PAPER_SPEC, ProblemSpec
from torch import Tensor, nn

SOLUTION = Path(__file__).resolve().parents[1] / "solution"
PACKAGE = SOLUTION / "learner"
sys.path.insert(0, str(SOLUTION))

import learner as oracle
from learner.controller import FiringRateController
from learner.folding import BiasFolding
from learner.forward import balanced_forward
from learner.optimizer import parameter_groups
from learner.schedule import step_size_at
from learner.sites import activation_sites

NUM_SITES = 17
NUM_CHANNELS = 3904
MAX_TOTAL_BYTES = 150_000
MAX_XZ_BYTES = 32_000
# In-process checks train on 16x16 images; the network pools to 1x1 at any size.
SIZE = 16


def _quick() -> "oracle.LoadBalancedLearner":
    """Build the learner with a short firing-rate memory.

    With the paper's decay of 0.99 a shift cannot move before the fourth
    mini-batch. A decay of 0.5 moves shifts from the first one, so a few
    steps exercise the whole mechanism.
    """
    return oracle.LoadBalancedLearner(oracle.LoadBalancingConfig(rate_momentum=0.5))


class LoadBalancer(nn.Module):
    """Algorithm 1 of the paper, with its two stated changes for 3D inputs."""

    def __init__(self, d, min_rate, max_rate, momentum=0.99, step=0.001):
        super().__init__()
        self.min_rate, self.max_rate = min_rate, max_rate
        self.momentum, self.step = momentum, step
        self.register_buffer("avg_rate", 0.5 * torch.ones(d))
        self.register_buffer("offset", torch.zeros(d))

    def forward(self, x):
        x = x + self.offset.reshape(1, -1, 1, 1)
        if self.training:
            with torch.no_grad():
                rate = (x > 0).float().mean(dim=[0, 2, 3])
                self.avg_rate += (1 - self.momentum) * (rate - self.avg_rate)
                too_low = (self.avg_rate < self.min_rate).float()
                too_high = (self.avg_rate > self.max_rate).float()
                self.offset += self.step * (too_low - too_high)
        return x


@pytest.fixture
def float64() -> Iterator[None]:
    """Build networks and controllers in float64 for the duration of a test."""
    torch.set_default_dtype(torch.float64)
    try:
        yield
    finally:
        torch.set_default_dtype(torch.float32)


def _network(num_classes: int = 6, seed: int = 0) -> ResNet18:
    """Build an initialised network whose batch norms are not at their defaults."""
    torch.manual_seed(seed)
    net = build_resnet18(num_classes)
    with torch.no_grad():
        for module in net.modules():
            if isinstance(module, nn.BatchNorm2d):
                module.weight.uniform_(0.5, 1.5)
                module.bias.normal_(0.0, 0.3)
                module.running_mean.normal_(0.0, 0.3)
                module.running_var.uniform_(0.5, 1.5)
    return net


def _controller(net: ResNet18, enabled: bool = True) -> FiringRateController:
    """Build the default controller for a network's sites."""
    config = oracle.LoadBalancingConfig()
    return FiringRateController(
        [site.channels for site in activation_sites(net)],
        min_rate=config.min_rate,
        max_rate=config.max_rate,
        momentum=config.rate_momentum,
        step=config.offset_step,
        initial_rate=config.initial_rate,
        device=torch.device("cpu"),
        enabled=enabled,
    )


class _Harness:
    """Drives a learner in this process the way the worker does.

    ``validate`` records the state dict the worker would send and answers
    with the next scripted accuracy.
    """

    def __init__(
        self,
        factory: Callable[[], oracle.LoadBalancedLearner],
        accuracies: list[float],
        spec: ProblemSpec,
        seed: int = 0,
    ) -> None:
        self.net = _network(spec.num_classes, seed)
        self.net.train()
        self.spec = spec
        self.accuracies = list(accuracies)
        self.validated: list[dict[str, Tensor]] = []
        self.learner = factory()
        context = RunContext(spec, seed, torch.device("cpu"), self._validate)
        self.learner.setup(self.net, context)
        self.generator = torch.Generator().manual_seed(seed + 1)

    def _validate(self) -> float:
        self.validated.append(_copy(self.net.state_dict()))
        return self.accuracies[len(self.validated) - 1]

    def begin(self, index: int) -> None:
        classes = torch.arange(self.spec.classes_seen(index))
        new = classes[-self.spec.classes_per_increment :]
        self.class_ids = classes
        self.learner.begin_increment(Increment(index, classes, new))

    def epoch(self, epoch: int, steps: int = 3) -> None:
        self.learner.begin_epoch(epoch)
        for _ in range(steps):
            images = torch.randn(8, 3, SIZE, SIZE, generator=self.generator)
            labels = torch.randint(
                0, len(self.class_ids), (8,), generator=self.generator
            )
            self.learner.train_step(images, labels)
        self.learner.end_epoch(epoch)


def _copy(state: dict[str, Tensor]) -> dict[str, Tensor]:
    return {name: value.detach().clone() for name, value in state.items()}


def _plain(state: dict[str, Tensor], num_classes: int) -> ResNet18:
    """Load a state dict the way the session does: new network, evaluation mode."""
    net = ResNet18(num_classes)
    net.load_state_dict(state)
    return net.eval()


def _same_logits(delivered: Tensor, expected: Tensor) -> bool:
    """Compare float32 logits of two orderings of the same arithmetic.

    The test networks give logits of magnitude 40 to 140, where float32
    rounding through 18 layers reaches a few 1e-5 in absolute terms. The
    float64 check in the folding test bounds the true difference at 1e-10.
    """
    return torch.allclose(delivered, expected, atol=1e-4, rtol=1e-5)


def _reference_forward(
    net: ResNet18, balancers: list[LoadBalancer], images: Tensor
) -> Tensor:
    """Run the network with an Algorithm 1 layer placed before every ReLU."""
    layers = iter(balancers)
    out = torch.relu(next(layers)(net.bn1(net.conv1(images))))
    for block in net.blocks:
        hidden = torch.relu(next(layers)(block.bn1(block.conv1(out))))
        identity = out if block.downsample is None else block.downsample(out)
        out = torch.relu(next(layers)(block.bn2(block.conv2(hidden)) + identity))
    return net.fc(torch.flatten(net.output_pool(out), 1))


def _small_spec() -> ProblemSpec:
    return replace(
        PAPER_SPEC,
        num_classes=6,
        initial_classes=2,
        classes_per_increment=2,
        epochs_per_increment=4,
        batch_size=8,
        eval_batch_size=16,
        train_per_class=12,
        validation_per_class=4,
    )


def test_sites_are_the_seventeen_relu_inputs_of_the_paper() -> None:
    """The paper counts 17 activations covering 3,904 neurons."""
    net = _network(100)
    sites = activation_sites(net)
    assert len(sites) == NUM_SITES
    assert sum(site.channels for site in sites) == NUM_CHANNELS
    state = net.state_dict()
    for site in sites:
        assert state[f"{site.name}.bias"].shape == (site.channels,)
        assert site.norm.bias is dict(net.named_parameters())[f"{site.name}.bias"]
    assert len({id(site.norm) for site in sites}) == NUM_SITES


def test_zero_offsets_reproduce_the_harness_forward() -> None:
    """With every shift at zero the training-time pass is the harness's own."""
    net = _network()
    controller = _controller(net, enabled=False)
    images = torch.randn(4, 3, 32, 32)
    for mode in (net.train, net.eval):
        mode()
        reference = copy.deepcopy(net)
        assert torch.equal(balanced_forward(net, images, controller), reference(images))


def test_folded_state_dict_computes_the_training_network_in_eval_mode() -> None:
    """Folding random shifts gives a plain network with the same predictions."""
    net = _network().eval()
    sites = activation_sites(net)
    controller = _controller(net)
    for offset in controller.offsets:
        offset.normal_(0.0, 0.5)
    images = torch.randn(6, 3, 32, 32)
    with torch.no_grad():
        expected = balanced_forward(net, images, controller)
        unshifted = net(images)
    assert not torch.allclose(expected, unshifted, atol=1e-2)

    before = _copy(net.state_dict())
    folding = BiasFolding(sites)
    folding.fold(controller.offsets)
    folded = _copy(net.state_dict())
    assert folded.keys() == before.keys()
    assert all(folded[k].shape == before[k].shape for k in before)
    assert all(folded[k].dtype == before[k].dtype for k in before)
    with torch.no_grad():
        delivered = _plain(folded, 6)(images)
    assert _same_logits(delivered, expected)

    changed = {name for name in before if not torch.equal(before[name], folded[name])}
    assert changed == {f"{site.name}.bias" for site in sites}
    with pytest.raises(RuntimeError):
        folding.fold(controller.offsets)
    folding.unfold()
    assert all(torch.equal(before[k], v) for k, v in net.state_dict().items())
    with pytest.raises(RuntimeError):
        folding.unfold()


def test_folding_is_exact_in_float64(float64: None) -> None:
    """In float64 the folded network differs from the training-time one by rounding."""
    net = _network().eval()
    controller = _controller(net)
    for offset in controller.offsets:
        offset.normal_(0.0, 0.5)
    images = torch.randn(6, 3, 32, 32)
    with torch.no_grad():
        expected = balanced_forward(net, images, controller)
    BiasFolding(activation_sites(net)).fold(controller.offsets)
    plain = ResNet18(6).double()
    plain.load_state_dict(net.state_dict())
    with torch.no_grad():
        delivered = plain.eval()(images)
    assert torch.allclose(delivered, expected, atol=1e-10, rtol=1e-10)


def test_training_pass_matches_algorithm_one_layers_before_every_relu() -> None:
    """The pass equals the network with the paper's layer inserted at all 17 ReLUs.

    This fixes where each shift is added and what each firing rate is
    measured on, including the block's second ReLU, whose input is the sum
    of ``bn2`` and the shortcut.
    """
    net = _network().train()
    reference = copy.deepcopy(net)
    sites = activation_sites(net)
    momentum = 0.5  # shifts move from the first mini-batch
    balancers = [LoadBalancer(s.channels, 0.49, 0.51, momentum) for s in sites]
    controller = FiringRateController(
        [s.channels for s in sites],
        min_rate=0.49,
        max_rate=0.51,
        momentum=momentum,
        step=0.001,
        initial_rate=0.5,
        device=torch.device("cpu"),
    )
    for _ in range(4):
        images = torch.randn(8, 3, SIZE, SIZE)
        expected = _reference_forward(reference, balancers, images)
        assert torch.equal(balanced_forward(net, images, controller), expected)
    for balancer, offset, rate in zip(
        balancers, controller.offsets, controller.average_rates
    ):
        assert torch.equal(offset, balancer.offset)
        assert torch.equal(rate, balancer.avg_rate)
        assert torch.count_nonzero(offset) > 0
    for module in balancers:
        module.eval()
    net.eval()
    reference.eval()
    images = torch.randn(8, 3, SIZE, SIZE)
    with torch.no_grad():
        expected = _reference_forward(reference, balancers, images)
        assert torch.equal(balanced_forward(net, images, controller), expected)


def test_eval_mode_leaves_the_controller_unchanged() -> None:
    """The shifts are frozen at inference."""
    net = _network().eval()
    controller = _controller(net)
    before = controller.state()
    with torch.no_grad():
        balanced_forward(net, torch.randn(4, 3, 32, 32), controller)
    after = controller.state()
    assert all(map(torch.equal, before.offsets, after.offsets))
    assert all(map(torch.equal, before.average_rates, after.average_rates))


@pytest.mark.parametrize("band", [(0.49, 0.51), (0.05, 0.95)])
def test_controller_matches_algorithm_one(band: tuple[float, float]) -> None:
    """The controller follows a literal transcription of Algorithm 1."""
    torch.manual_seed(3)
    width = 11
    literal = LoadBalancer(width, *band).train()
    controller = FiringRateController(
        [5, width],
        min_rate=band[0],
        max_rate=band[1],
        momentum=0.99,
        step=0.001,
        initial_rate=0.5,
        device=torch.device("cpu"),
    )
    means = torch.linspace(-2.0, 2.0, width).view(1, width, 1, 1)
    for step in range(300):
        x = torch.randn(7, width, 3, 3) + means
        expected = literal(x)
        actual = controller.shift(1, x, update=True)
        assert torch.equal(actual, expected), step
    assert torch.allclose(controller.offsets[1], literal.offset, atol=1e-7)
    assert torch.allclose(controller.average_rates[1], literal.avg_rate, atol=1e-7)
    assert torch.count_nonzero(controller.offsets[0]) == 0
    assert torch.all(controller.average_rates[0] == 0.5)
    if band == (0.49, 0.51):
        assert torch.count_nonzero(controller.offsets[1]) > 0

    literal.eval()
    x = torch.randn(7, width, 3, 3)
    frozen = literal.offset.clone()
    assert torch.equal(controller.shift(1, x, update=False), literal(x))
    assert torch.equal(controller.offsets[1], frozen)


def test_controller_pulls_firing_rates_to_the_target() -> None:
    """Channels that start dead or saturated end up firing about half the time."""
    torch.manual_seed(0)
    controller = FiringRateController(
        [4],
        min_rate=0.49,
        max_rate=0.51,
        momentum=0.99,
        step=0.01,
        initial_rate=0.5,
        device=torch.device("cpu"),
    )
    means = torch.tensor([-3.0, -1.0, 1.0, 3.0]).view(1, 4, 1, 1)
    for _ in range(3000):
        controller.shift(0, torch.randn(64, 4, 2, 2) + means, update=True)
    shifted = controller.shift(0, torch.randn(4096, 4, 2, 2) + means, update=False)
    rates = (shifted > 0).float().mean(dim=(0, 2, 3))
    assert torch.all((rates - 0.5).abs() < 0.1), rates
    assert torch.allclose(controller.offsets[0], -means.flatten(), atol=0.3)


def test_offsets_get_no_gradient_and_no_optimiser_state() -> None:
    """The shifts are constants for backpropagation and unknown to SGD."""
    run = _Harness(_quick, [0.5] * 4, _small_spec())
    learner = run.learner
    run.begin(0)
    run.epoch(0)
    statistics = [*learner.controller.offsets, *learner.controller.average_rates]
    assert all(not t.requires_grad and t.grad is None for t in statistics)
    assert any(torch.count_nonzero(t) for t in learner.controller.offsets)

    optimised = {
        id(p) for group in learner.optimizer.param_groups for p in group["params"]
    }
    assert optimised == {id(p) for p in run.net.parameters()}
    assert not optimised & {id(t) for t in statistics}
    assert len(learner.optimizer.state) == len(optimised)

    images = torch.randn(4, 3, SIZE, SIZE)
    logits = balanced_forward(run.net, images, learner.controller)
    grads = torch.autograd.grad(logits.sum(), list(run.net.parameters()))
    assert all(torch.isfinite(g).all() for g in grads)


def test_l2_is_on_weights_only() -> None:
    """Biases and batch-norm parameters are excluded from the L2 penalty."""
    net = _network(100)
    decayed, plain = parameter_groups(net, 5e-4)
    assert decayed["weight_decay"] == 5e-4 and plain["weight_decay"] == 0.0
    names = {id(p): name for name, p in net.named_parameters()}
    decayed_names = {names[id(p)] for p in decayed["params"]}
    plain_names = {names[id(p)] for p in plain["params"]}
    assert decayed_names | plain_names == set(names.values())
    assert not decayed_names & plain_names
    for name in decayed_names:
        module = net.get_submodule(name.rsplit(".", 1)[0])
        assert isinstance(module, (nn.Conv2d, nn.Linear)) and name.endswith(".weight")
    for name in plain_names:
        module = net.get_submodule(name.rsplit(".", 1)[0])
        assert isinstance(module, nn.BatchNorm2d) or name.endswith(".bias")
    assert len(decayed_names) == 21  # 20 convolutions and the output layer

    everything, nothing = parameter_groups(net, 5e-4, decay_all_parameters=True)
    assert len(everything["params"]) == len(names) and not nothing["params"]

    learner = oracle.make_learner()
    learner.setup(net, RunContext(PAPER_SPEC, 0, torch.device("cpu"), lambda: 0.0))
    groups = learner.optimizer.param_groups
    assert [g["weight_decay"] for g in groups] == [5e-4, 0.0]
    assert all(g["momentum"] == 0.9 and g["lr"] == 0.1 for g in groups)


def test_schedule_is_the_base_systems() -> None:
    """Step size 0.1 cut by 5x at epochs 60, 120 and 160, restarting per increment."""
    config = oracle.LoadBalancingConfig()
    sizes = [step_size_at(config, epoch, 200) for epoch in (0, 59, 60, 120, 160, 199)]
    assert sizes == pytest.approx([0.1, 0.1, 0.02, 0.004, 0.0008, 0.0008])
    run = _Harness(oracle.make_learner, [0.1] * 8, _small_spec())
    for index in range(2):
        run.begin(index)
        seen = []
        for epoch in range(4):
            run.learner.begin_epoch(epoch)
            seen.append(run.learner.optimizer.param_groups[0]["lr"])
            assert len({g["lr"] for g in run.learner.optimizer.param_groups}) == 1
            run.learner.end_epoch(epoch)
        assert seen == pytest.approx([0.1, 0.02, 0.004, 0.0008])
        run.learner.end_increment()


def test_every_delivered_state_dict_is_plain_and_function_preserving() -> None:
    """Validation requests see the folded network; training keeps the trained one."""
    spec = _small_spec()
    run = _Harness(_quick, [0.2, 0.3, 0.1, 0.1], spec)
    learner = run.learner
    probe = torch.randn(5, 3, SIZE, SIZE)
    run.begin(0)
    for epoch in range(4):
        run.learner.begin_epoch(epoch)
        for _ in range(3):
            images = torch.randn(8, 3, SIZE, SIZE, generator=run.generator)
            labels = torch.randint(0, 2, (8,), generator=run.generator)
            learner.train_step(images, labels)
        trained = _copy(run.net.state_dict())
        run.net.eval()
        with torch.no_grad():
            expected = balanced_forward(run.net, probe, learner.controller)
        run.net.train()
        learner.end_epoch(epoch)
        assert not learner.folding.folded
        assert all(torch.equal(trained[k], v) for k, v in run.net.state_dict().items())
        sent = run.validated[-1]
        assert sent.keys() == trained.keys()
        with torch.no_grad():
            delivered = _plain(sent, spec.num_classes)(probe)
        assert _same_logits(delivered, expected)
        assert any(not torch.equal(sent[k], trained[k]) for k in sent)
    assert len(run.validated) == 4


def test_restore_after_early_stopping_keeps_offsets_consistent() -> None:
    """The increment ends on the best epoch's weights, shifts and running rates."""
    spec = _small_spec()
    # Best validation accuracy at the second of four epochs.
    run = _Harness(_quick, [0.2, 0.9, 0.5, 0.9, 0.1, 0.1, 0.1, 0.1], spec)
    learner = run.learner
    run.begin(0)
    snapshots = []
    for epoch in range(4):
        run.epoch(epoch, steps=3)
        snapshots.append((_copy(run.net.state_dict()), learner.controller.state()))
    best_weights, best_controller = snapshots[1]
    last_controller = snapshots[3][1]
    assert any(
        not torch.equal(a, b)
        for a, b in zip(best_controller.offsets, last_controller.offsets)
    )

    learner.end_increment()
    result = _copy(run.net.state_dict())
    # The result is exactly what the harness validated at the best epoch.
    assert all(torch.equal(result[k], run.validated[1][k]) for k in result)
    assert all(torch.isfinite(v).all() for v in result.values())
    restored = learner.controller.state()
    assert all(map(torch.equal, restored.offsets, best_controller.offsets))
    assert all(map(torch.equal, restored.average_rates, best_controller.average_rates))

    # The delivered network computes the restored training-time network.
    probe = torch.randn(5, 3, SIZE, SIZE)
    with torch.no_grad():
        delivered = _plain(result, spec.num_classes)(probe)
    run.begin(1)
    assert not learner.folding.folded
    unfolded = run.net.state_dict()
    assert all(torch.equal(best_weights[k], unfolded[k]) for k in best_weights)
    run.net.eval()
    with torch.no_grad():
        continued = balanced_forward(run.net, probe, learner.controller)
    run.net.train()
    assert _same_logits(delivered, continued)

    # Training continues from that state without counting the shifts twice.
    for site, offset in zip(activation_sites(run.net), restored.offsets):
        folded_bias = result[f"{site.name}.bias"]
        trained_bias = best_weights[f"{site.name}.bias"]
        assert torch.allclose(folded_bias, trained_bias + offset, atol=1e-6)
        assert torch.equal(site.norm.bias, trained_bias)
    run.epoch(0)
    run.learner.end_increment()
    assert len(run.validated) == 5
    assert all(torch.isfinite(v).all() for v in run.net.state_dict().values())


def test_without_early_stopping_the_last_state_is_delivered_folded() -> None:
    """With early stopping off no validation is requested and the end is folded."""
    spec = _small_spec()
    factory = lambda: oracle.LoadBalancedLearner(
        oracle.LoadBalancingConfig(early_stopping=False)
    )
    run = _Harness(factory, [], spec)
    run.begin(0)
    run.epoch(0, steps=3)
    probe = torch.randn(5, 3, SIZE, SIZE)
    run.net.eval()
    with torch.no_grad():
        expected = balanced_forward(run.net, probe, run.learner.controller)
    run.net.train()
    run.learner.end_increment()
    assert not run.validated
    with torch.no_grad():
        delivered = _plain(run.net.state_dict(), spec.num_classes)(probe)
    assert _same_logits(delivered, expected)


def test_separate_offsets_equal_nudging_the_batch_norm_shift(
    float64: None,
) -> None:
    """With no L2 on batch-norm shifts, keeping the shifts apart changes nothing.

    Moving every shift into its batch-norm shift after each step gives the
    same weights. The controller is therefore equivalent to adding plus or
    minus ``offset_step`` to batch-norm shifts directly. The comparison runs
    in float64: this toy problem amplifies float32 rounding within a few steps.
    """
    spec = _small_spec()
    separate = _Harness(_quick, [0.1] * 4, spec)
    merged = _Harness(_quick, [0.1] * 4, spec)
    for run in (separate, merged):
        run.begin(0)
        run.learner.begin_epoch(0)
    generator = torch.Generator().manual_seed(9)
    for _ in range(8):
        images = torch.randn(8, 3, SIZE, SIZE, generator=generator, dtype=torch.float64)
        labels = torch.randint(0, 2, (8,), generator=generator)
        separate.learner.train_step(images, labels)
        merged.learner.train_step(images, labels)
        with torch.no_grad():
            controller = merged.learner.controller
            for site, offset in zip(activation_sites(merged.net), controller.offsets):
                site.norm.bias.add_(offset)
                offset.zero_()
    moved = sum(
        int(torch.count_nonzero(t)) for t in separate.learner.controller.offsets
    )
    assert moved > NUM_CHANNELS // 2
    for run in (separate, merged):
        run.learner.end_increment()
    left, right = separate.net.state_dict(), merged.net.state_dict()
    for name in left:
        assert torch.allclose(left[name], right[name], atol=1e-9, rtol=1e-9), name


def test_runs_in_the_learner_process(tmp_path: Path) -> None:
    """A short run through the session ends with finite accuracies and plain weights."""
    spec = replace(_small_spec(), epochs_per_increment=2)
    arrays = data.synthetic_arrays(spec, test_per_class=6, seed=0)
    states: list[dict[str, Tensor]] = []
    process = session.LearnerProcess("learner:make_learner", paths=(str(SOLUTION),))
    result = session.run(
        process,
        arrays,
        spec,
        seed=0,
        measure_device=torch.device("cpu"),
        time_limit=600.0,
        on_increment=lambda record, state: states.append(state),
    )
    assert len(result.increments) == spec.num_increments == 3
    expected = ResNet18(spec.num_classes).state_dict()
    for record, state in zip(result.increments, states):
        assert record.test_accuracy is not None
        assert 0.0 <= record.test_accuracy <= 1.0
        assert 0.0 <= record.validation_accuracy <= 1.0
        assert state.keys() == expected.keys()
        for name, value in state.items():
            assert value.shape == expected[name].shape, name
            assert value.dtype == expected[name].dtype, name
            assert torch.isfinite(value).all(), name
    assert not torch.equal(states[0]["bn1.bias"], states[-1]["bn1.bias"])


@pytest.mark.parametrize(
    "factory", ["make_learner", "unbalanced", "wide_band", "l2_on_everything"]
)
def test_variant_factories(factory: str) -> None:
    """Every factory builds a learner; only the delivered one is the paper's default."""
    learner = getattr(oracle, factory)()
    assert isinstance(learner, oracle.LoadBalancedLearner)
    is_default = learner.config == oracle.LoadBalancingConfig()
    assert is_default == (factory == "make_learner")
    assert learner.config.balance == (factory != "unbalanced")
    assert learner.config.decay_all_parameters == (factory == "l2_on_everything")
    wide = (learner.config.min_rate, learner.config.max_rate) == (0.05, 0.95)
    assert wide == (factory == "wide_band")
    run = _Harness(getattr(oracle, factory), [0.5] * 4, _small_spec())
    run.begin(0)
    run.epoch(0, steps=5)
    moved = any(torch.count_nonzero(t) for t in run.learner.controller.offsets)
    assert moved or factory in {"unbalanced", "wide_band"}
    assert not (moved and factory == "unbalanced")
    run.learner.end_increment()
    assert all(torch.isfinite(v).all() for v in run.net.state_dict().values())


def test_default_hyperparameters_are_the_papers() -> None:
    """Table 2 and Section 4: alpha 0.001, tau 0.99, target 49-51%, SGD as Dohare."""
    config = oracle.LoadBalancingConfig()
    assert (config.offset_step, config.rate_momentum) == (0.001, 0.99)
    assert (config.min_rate, config.max_rate, config.initial_rate) == (0.49, 0.51, 0.5)
    assert (config.step_size, config.momentum, config.decay_factor) == (0.1, 0.9, 0.2)
    assert config.weight_decay == 5e-4 and config.early_stopping
    assert [round(m * 200) for m in config.milestones] == [60, 120, 160]
    with pytest.raises(Exception):  # noqa: B017 - frozen dataclass
        config.step_size = 1.0  # type: ignore[misc]
    with pytest.raises(ValueError):
        oracle.LoadBalancingConfig(min_rate=0.6, max_rate=0.4)


def test_package_obeys_the_published_limits() -> None:
    """Python source only, at most 150 KB in total and 32 KB under xz."""
    files = sorted(
        p for p in PACKAGE.rglob("*") if p.is_file() and "__pycache__" not in p.parts
    )
    assert files and (PACKAGE / "__init__.py") in files
    assert all(p.suffix == ".py" and not p.is_symlink() for p in files), files
    assert sum(p.stat().st_size for p in files) <= MAX_TOTAL_BYTES
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for path in files:
            content = path.read_bytes()
            member = tarfile.TarInfo(f"learner/{path.relative_to(PACKAGE).as_posix()}")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    packed = lzma.compress(
        buffer.getvalue(), format=lzma.FORMAT_XZ, preset=9 | lzma.PRESET_EXTREME
    )
    assert len(packed) <= MAX_XZ_BYTES


def test_package_cites_the_paper_and_its_licence() -> None:
    """The attribution header names the paper, its arXiv id and CC BY 4.0."""
    header = (PACKAGE / "__init__.py").read_text(encoding="utf-8")
    for needle in ("Load Balancing Neurons", "2611.32691", "CC BY 4.0", "Robine"):
        assert needle in header
    assert callable(oracle.make_learner)

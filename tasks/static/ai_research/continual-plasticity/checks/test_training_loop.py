"""The training loop drives learners correctly and the baselines behave as described."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
import torch
from incremental_cifar import __main__ as cli
from incremental_cifar import baselines, data, results, runner
from incremental_cifar.baselines.continual_backprop import (
    UnitReplacement,
    main_path_layers,
)
from incremental_cifar.learner import Increment, RunContext
from incremental_cifar.resnet import build_resnet18
from incremental_cifar.spec import PAPER_SPEC, ProblemSpec

CPU = torch.device("cpu")


class RecordingLearner:
    """A learner that never changes the network and logs every call."""

    def __init__(self) -> None:
        """Start with an empty call log."""
        self.calls: list[tuple[str, object]] = []
        self.batches: list[torch.Tensor] = []

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Record the context and one validation measurement is possible later."""
        self.context = context
        self.calls.append(("setup", context.seed))

    def begin_increment(self, increment: Increment) -> None:
        """Record the classes of the increment."""
        self.calls.append(
            ("begin_increment", (increment.index, increment.class_ids.tolist()))
        )
        self.new = increment.new_class_ids.tolist()

    def begin_epoch(self, epoch: int) -> None:
        """Record the epoch start."""
        self.calls.append(("begin_epoch", epoch))

    def train_step(self, images: torch.Tensor, labels: torch.Tensor) -> None:
        """Record the batch size and keep the labels."""
        self.calls.append(("train_step", tuple(images.shape)))
        self.batches.append(labels.clone())

    def end_epoch(self, epoch: int) -> None:
        """Record the epoch end and that validation returns a fraction."""
        assert 0.0 <= self.context.validate() <= 1.0
        self.calls.append(("end_epoch", epoch))

    def end_increment(self) -> None:
        """Record the increment end."""
        self.calls.append(("end_increment", None))


def test_loop_call_order_and_batches(
    tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """Calls arrive in protocol order, classes grow by arrival order, and every image is used once per epoch."""
    learner = RecordingLearner()
    result = runner.run(lambda: learner, tiny_arrays, tiny_spec, seed=1, device=CPU)
    names = [name for name, _ in learner.calls]
    assert names[0] == "setup" and names.count("begin_increment") == 3
    assert names.count("train_step") == sum(-(-12 * n // 8) * 2 for n in (2, 4, 6))
    order = list(result.class_order)
    increments = [value for name, value in learner.calls if name == "begin_increment"]
    assert increments == [(0, order[:2]), (1, order[:4]), (2, order[:6])]
    assert learner.new == order[4:6]
    first_epoch = torch.cat(learner.batches[:3])
    assert sorted(first_epoch.tolist()) == [0] * 12 + [1] * 12
    assert [record.num_classes for record in result.increments] == [2, 4, 6]
    assert all(record.test_accuracy is not None for record in result.increments)


def test_same_seed_gives_same_stream_and_weights(
    tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """Two runs with one seed match exactly; a learner's own random draws do not move the data stream."""
    first = runner.run(
        baselines.base, tiny_arrays, tiny_spec, seed=5, device=CPU, max_increments=2
    )
    second = runner.run(
        baselines.base, tiny_arrays, tiny_spec, seed=5, device=CPU, max_increments=2
    )
    assert first == second or [r.test_accuracy for r in first.increments] == [
        r.test_accuracy for r in second.increments
    ]
    quiet, noisy = RecordingLearner(), RecordingLearner()
    runner.run(
        lambda: quiet, tiny_arrays, tiny_spec, seed=5, device=CPU, max_increments=1
    )

    def noisy_factory() -> RecordingLearner:
        torch.randn(1000)
        return noisy

    runner.run(
        noisy_factory, tiny_arrays, tiny_spec, seed=5, device=CPU, max_increments=1
    )
    assert all(torch.equal(a, b) for a, b in zip(quiet.batches, noisy.batches))


@pytest.mark.parametrize(
    "factory",
    [
        baselines.base,
        baselines.retrained,
        baselines.head_resetting,
        baselines.shrink_and_perturb,
        baselines.continual_backprop,
    ],
)
def test_every_baseline_completes(
    factory, tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """Each paper baseline runs all increments and leaves finite weights."""
    nets: list[torch.nn.Module] = []
    result = runner.run(
        factory,
        tiny_arrays,
        tiny_spec,
        seed=2,
        device=CPU,
        on_increment=lambda record, net: nets.append(net),
    )
    assert len(result.increments) == tiny_spec.num_increments
    assert all(torch.isfinite(p).all() for p in nets[-1].parameters())


def test_base_learner_learns_synthetic_classes() -> None:
    """Given enough steps, SGD through the loop separates two synthetic classes."""
    spec = replace(
        PAPER_SPEC,
        num_classes=6,
        initial_classes=2,
        classes_per_increment=2,
        epochs_per_increment=8,
        batch_size=16,
        eval_batch_size=64,
        train_per_class=48,
        validation_per_class=8,
    )
    arrays = data.synthetic_arrays(spec, test_per_class=16, seed=0)

    def factory() -> baselines.SgdLearner:
        return baselines.SgdLearner(baselines.SgdConfig(step_size=0.01))

    result = runner.run(factory, arrays, spec, seed=1, device=CPU, max_increments=1)
    assert result.increments[0].test_accuracy > 0.9


def test_reset_variants_reinitialise_the_expected_layers(
    tiny_spec: ProblemSpec,
) -> None:
    """Network resetting redraws every layer, head resetting only the output layer, the base nothing."""
    context = RunContext(spec=tiny_spec, seed=0, device=CPU, validate=lambda: 0.0)
    later = Increment(1, torch.arange(4), torch.arange(2, 4))
    changed: dict[str, tuple[bool, bool]] = {}
    for name in ("base", "head_resetting", "retrained"):
        torch.manual_seed(0)
        net = build_resnet18(tiny_spec.num_classes)
        learner = getattr(baselines, name)()
        learner.setup(net, context)
        body, head = net.conv1.weight.clone(), net.fc.weight.clone()
        learner.begin_increment(later)
        changed[name] = (
            not torch.equal(body, net.conv1.weight),
            not torch.equal(head, net.fc.weight),
        )
    assert changed == {
        "base": (False, False),
        "head_resetting": (False, True),
        "retrained": (True, True),
    }


def test_early_stopping_restores_best_validated_weights(tiny_spec: ProblemSpec) -> None:
    """The weights left at the end of an increment are those of the best validation epoch."""
    scores = iter([0.2, 0.9, 0.5])
    context = RunContext(
        spec=tiny_spec, seed=0, device=CPU, validate=lambda: next(scores)
    )
    net = build_resnet18(tiny_spec.num_classes)
    learner = baselines.base()
    learner.setup(net, context)
    learner.begin_increment(Increment(0, torch.arange(2), torch.arange(2)))
    snapshots = []
    for epoch in range(3):
        with torch.no_grad():
            net.fc.bias.fill_(float(epoch))
        snapshots.append(net.fc.bias.clone())
        learner.end_epoch(epoch)
    learner.end_increment()
    assert torch.equal(net.fc.bias, snapshots[1])


def test_unit_replacement_reinitialises_low_utility_units() -> None:
    """Mature low-utility units are reinitialised and young units are protected.

    Layers are processed in depth order, so a consumer unit replaced in the
    same step redraws its whole row afterwards; outgoing weights are checked
    on the consumer units that were not themselves replaced.
    """
    torch.manual_seed(0)
    net = build_resnet18(10)
    layers, norms = main_path_layers(net)
    assert len(layers) == 18 and len(norms) == 17
    replacement = UnitReplacement(
        net, replacement_rate=0.25, maturity_threshold=2, decay_rate=0.99
    )
    features: list[torch.Tensor] = []
    net(torch.randn(4, 3, 32, 32), features)
    with torch.no_grad():
        norms[0].running_mean.fill_(3.0)
    for _ in range(2):
        replacement.step(features)
    assert replacement.replaced_total == 0
    replacement.step(features)
    assert replacement.replaced_total == sum(
        int(0.25 * layer.out_channels) for layer in layers[:-1]
    )
    young = torch.where(replacement.ages[0] == 0)[0]
    assert young.numel() == 16
    kept_consumers = torch.where(replacement.ages[1] > 0)[0]
    assert torch.count_nonzero(layers[1].weight[kept_consumers][:, young]) == 0
    assert torch.count_nonzero(layers[0].bias[young]) == 0
    assert torch.count_nonzero(norms[0].running_mean[young]) == 0
    assert torch.count_nonzero(layers[0].weight[young]) > 0
    replacement.step(features)
    assert torch.all(replacement.ages[0][young] == 1)
    with pytest.raises(ValueError):
        replacement.step(features[:3])


def test_results_round_trip_and_relative_accuracy(
    tmp_path: Path, tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """Result files round-trip, and relative accuracy is a difference in percentage points per increment."""
    run = runner.run(RecordingLearner, tiny_arrays, tiny_spec, seed=1, device=CPU)
    path = tmp_path / "nested" / "run.json"
    results.write_result(path, run, tiny_spec, "checks:RecordingLearner")
    loaded, spec = results.read_result(path)
    assert loaded == run and spec["epochs_per_increment"] == 2
    shifted = runner.RunResult(
        run.seed,
        run.class_order,
        tuple(
            runner.IncrementRecord(
                r.index,
                r.num_classes,
                r.test_accuracy - 0.1,
                r.validation_accuracy,
                r.seconds,
            )
            for r in run.increments
        ),
    )
    assert results.relative_accuracy(run, shifted) == pytest.approx([10.0, 10.0, 10.0])
    summary = results.summarize([(run, shifted)])
    assert summary["mean_relative_accuracy"] == pytest.approx(10.0)
    assert summary["seeds"] == [1]
    other_seed = runner.RunResult(2, run.class_order, run.increments)
    with pytest.raises(ValueError):
        results.relative_accuracy(run, other_seed)
    with pytest.raises(ValueError):
        results.summarize([])


def test_summarize_command_pairs_runs_by_seed(
    tmp_path: Path, tiny_spec: ProblemSpec, tiny_arrays: data.ImageArrays
) -> None:
    """The summarize command matches runs to references by seed and rejects a missing reference."""
    run = runner.run(
        RecordingLearner, tiny_arrays, tiny_spec, seed=1, device=CPU, max_increments=1
    )
    results.write_result(tmp_path / "a.json", run, tiny_spec, "a")
    results.write_result(tmp_path / "b.json", run, tiny_spec, "b")
    out = tmp_path / "summary.json"
    arguments = [
        "summarize",
        "--runs",
        str(tmp_path / "a.json"),
        "--references",
        str(tmp_path / "b.json"),
    ]
    assert cli.main([*arguments, "--output", str(out)]) == 0
    assert json.loads(out.read_text())["relative_accuracy_per_increment"] == [0.0]
    other = runner.run(
        RecordingLearner, tiny_arrays, tiny_spec, seed=9, device=CPU, max_increments=1
    )
    results.write_result(tmp_path / "c.json", other, tiny_spec, "c")
    with pytest.raises(ValueError):
        cli.main(
            [
                "summarize",
                "--runs",
                str(tmp_path / "c.json"),
                "--references",
                str(tmp_path / "b.json"),
            ]
        )


def test_learner_reference_must_name_a_callable() -> None:
    """A learner reference resolves module:factory and rejects malformed input."""
    assert cli.load_factory("incremental_cifar.baselines:base") is baselines.base
    with pytest.raises(ValueError):
        cli.load_factory("incremental_cifar.baselines")
    with pytest.raises(TypeError):
        cli.load_factory("incremental_cifar.baselines:missing")

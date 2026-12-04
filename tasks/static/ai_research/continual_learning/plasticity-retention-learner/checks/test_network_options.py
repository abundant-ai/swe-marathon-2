"""A learner chooses activation and normalisation; the layers stay fixed."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
import torch
from plasticity_retention_runtime import (
    Dataset,
    StreamConfig,
    StreamSpec,
    build_network,
    build_stream,
    plan_reads,
    run_stream,
    spec_for,
)
from plasticity_retention_runtime.checkpoint import CheckpointError
from plasticity_retention_runtime.measure import NetworkReader

SPECS = {
    "mlp": StreamSpec((1, 12, 12), 10, "mlp", (16, 16), (), "cpu", 10**7, 60.0),
    "cnn": StreamSpec((1, 12, 12), 10, "cnn", (16,), (4,), "cpu", 10**7, 60.0),
}


class OptionLearner:
    """Plain Adam on a network built with a chosen activation and normalisation."""

    options = ("gelu", "batch")
    declare = True

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network with this class's options."""
        torch.manual_seed(seed)
        self.network = build_network(spec, *self.options)
        self.optimizer = torch.optim.Adam(self.network.parameters(), lr=1e-3)

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one Adam step on the batch."""
        self.network.train()
        loss = torch.nn.functional.cross_entropy(self.network(inputs), labels)
        self.optimizer.zero_grad()
        loss.backward()
        self.optimizer.step()

    def save(self, path: Path) -> None:
        """Write the network, the optimizer, and the declared options."""
        saved = {
            "network": self.network.state_dict(),
            "optimizer": self.optimizer.state_dict(),
        }
        if self.declare:
            saved["network_options"] = {
                "activation": self.options[0],
                "normalization": self.options[1],
            }
        torch.save(saved, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> OptionLearner:
        """Restore a learner from a file written by save()."""
        saved = torch.load(path, weights_only=True)
        learner = cls(spec, 0)
        learner.network.load_state_dict(saved["network"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        return learner


def small_stream(patterns: Dataset) -> object:
    """Return a short class-incremental stream on the pattern dataset."""
    config = StreamConfig(
        name="options",
        dataset="patterns",
        kind="class_incremental",
        n_tasks=3,
        classes_per_task=2,
        examples_per_task=320,
        batch_size=16,
        family="mlp",
        hidden_sizes=(16, 16),
    )
    return build_stream(config, patterns)


@pytest.mark.parametrize("family", ["mlp", "cnn"])
@pytest.mark.parametrize("normalization", ["none", "layer", "batch"])
def test_options_keep_the_layer_sizes(family: str, normalization: str) -> None:
    """Every choice keeps the default network's layers and adds only norms."""
    base = build_network(SPECS[family]).state_dict()
    chosen = build_network(SPECS[family], "tanh", normalization).state_dict()
    assert {k: v.shape for k, v in base.items()}.items() <= {
        k: v.shape for k, v in chosen.items()
    }.items()
    extra = set(chosen) - set(base)
    assert all("norms" in name for name in extra)
    assert bool(extra) == (normalization != "none")


def test_unknown_names_are_refused() -> None:
    """A name that is not on the menu raises instead of falling back."""
    with pytest.raises(ValueError):
        build_network(SPECS["mlp"], activation="swish9")
    with pytest.raises(ValueError):
        build_network(SPECS["mlp"], normalization="group")


def test_declared_options_are_measured(patterns: Dataset, tmp_path: Path) -> None:
    """A learner that declares its options is read on the matching network."""
    stream = small_stream(patterns)
    result = run_stream(
        OptionLearner, OptionLearner.load, stream, tmp_path, device="cpu"
    )
    assert len(result.current_task_accuracy) == 3
    assert min(result.current_task_accuracy.values()) > 0.2


def test_undeclared_options_fail(patterns: Dataset, tmp_path: Path) -> None:
    """A network that differs from what the file declares is refused."""
    stream = small_stream(patterns)
    silent = type("Silent", (OptionLearner,), {"declare": False})
    with pytest.raises(CheckpointError):
        run_stream(silent, silent.load, stream, tmp_path, device="cpu")


def test_options_cannot_change_during_a_stream(
    patterns: Dataset, tmp_path: Path
) -> None:
    """A later file with other options than the first one is refused."""
    stream = small_stream(patterns)
    spec = spec_for(stream, "cpu")
    reader = NetworkReader(stream, spec)
    first, second = tmp_path / "a.pt", tmp_path / "b.pt"
    OptionLearner(spec, 0).save(first)
    other = type("Other", (OptionLearner,), {"options": ("relu", "layer")})
    other(spec, 0).save(second)
    reader.read_state(first)
    with pytest.raises(CheckpointError):
        reader.read_state(second)
    assert dataclasses.is_dataclass(plan_reads(stream, stream.measured_tasks))

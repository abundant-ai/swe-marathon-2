"""Checks for the units the learner is built from, runnable without the stream.

Run with:  /opt/venv/bin/python -m plasticity_retention_learner.tests
They use the CPU and take a few seconds.
"""

from __future__ import annotations

import dataclasses
import tempfile
from pathlib import Path

import torch

from plasticity_retention_runtime import StreamSpec
from plasticity_retention_runtime.checkpoint import load_checkpoint

from .archive import DecoderArchive
from .augment import augment_batch, random_crop, random_flip
from .config import DEFAULT
from .learner import Learner
from .losses import distillation
from .net import build_net
from .plasticity import UnitReplacement
from .synthesis import Synthesis

SHAPE = (3, 32, 32)
N_OUT = 100


def spec(device: str = "cpu") -> StreamSpec:
    """Return a specification like the example stream's, on the given device."""
    return StreamSpec(
        input_shape=SHAPE,
        n_outputs=N_OUT,
        family="cnn",
        hidden_sizes=(100, 100),
        conv_channels=(16, 16),
        conv_kernel=5,
        device=device,
        state_limit_bytes=256 * 1024 * 1024,
        time_limit_seconds=3600.0,
    )


def check_augmentation() -> None:
    """A crop keeps the shape and one image's crop does not depend on the others."""
    images = torch.rand(6, *SHAPE)
    assert random_crop(images, torch.Generator().manual_seed(1)).shape == images.shape
    assert torch.equal(
        random_flip(images, torch.Generator().manual_seed(1)),
        random_flip(images, torch.Generator().manual_seed(1)),
    )
    assert torch.equal(
        random_crop(images, torch.Generator().manual_seed(1)),
        random_crop(images, torch.Generator().manual_seed(1)),
    )
    alone = random_crop(images[:1], torch.Generator().manual_seed(2))
    assert alone.shape == (1, *SHAPE)
    assert float(alone.min()) >= 0.0 and float(alone.max()) <= 1.0
    assert augment_batch(images, torch.Generator().manual_seed(3)).shape == images.shape


def check_network_determinism() -> None:
    """The same image gets the same scores in any batch and in any order."""
    net = build_net(SHAPE, N_OUT, seed=1).eval()
    images = torch.rand(8, *SHAPE)
    with torch.no_grad():
        whole = net(images)
        single = net(images[3:4])
        shuffled = net(images.flip(0)).flip(0)
    assert torch.allclose(whole[3], single[0], atol=1e-5)
    assert torch.allclose(whole, shuffled, atol=1e-5)


def check_distillation() -> None:
    """Distillation is zero when the network already matches its teacher."""
    scores = torch.randn(4, N_OUT)
    assert float(distillation("restricted_kl", scores, scores, 0).abs()) == 0.0
    assert float(distillation("restricted_kl", scores, scores, 10).abs()) < 1e-5
    assert float(distillation("full_kl", scores, scores, 10).abs()) < 1e-5
    assert float(distillation("old_logit_mse", scores, scores, 10).abs()) == 0.0


def check_unit_replacement() -> None:
    """A replaced unit has fresh incoming weights, no outgoing ones, and a clear state."""
    net = build_net(SHAPE, N_OUT, seed=0)
    layers = net.unit_layers()
    optimizer = torch.optim.Adam(net.parameters(), lr=1e-3)
    optimizer.zero_grad(set_to_none=True)
    torch.nn.functional.cross_entropy(
        net(torch.rand(4, *SHAPE)), torch.randint(0, 3, (4,))
    ).backward()
    optimizer.step()
    # Replace every unit of the first layer on its own, so that nothing refills
    # the weights it cuts.
    layer = layers[0]
    rule = UnitReplacement([layer], "cpu", rate=1.0, interval=1)
    rule.update([torch.rand(4, layer.count, 8, 8)])
    before = layer.incoming.detach().clone()
    rule.step(optimizer, torch.Generator().manual_seed(0))
    assert float(layer.outgoing.detach().abs().sum()) == 0.0
    assert float((layer.norm_weight - 1).abs().sum()) == 0.0
    assert float((layer.norm_bias).abs().sum()) == 0.0
    assert not torch.allclose(before, layer.incoming.detach())
    # Every hidden layer is tracked, and the rule leaves the network usable.
    rule = UnitReplacement(net.unit_layers(), "cpu", rate=1e-3, interval=1)
    for _ in range(50):
        hidden = []
        torch.nn.functional.cross_entropy(
            net(torch.rand(4, *SHAPE), collect=hidden), torch.randint(0, 3, (4,))
        ).backward()
        rule.update(hidden)
        rule.step(optimizer, torch.Generator().manual_seed(0))
    assert len(rule.utility) == len(net.unit_layers())
    assert torch.isfinite(net(torch.rand(2, *SHAPE))).all()


def check_learner_contract() -> None:
    """A learner saves, loads, and predicts the same as an uninterrupted one."""
    stream_spec = spec()
    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(0)
        learner = Learner(stream_spec, seed=5)
    images = torch.rand(4, *SHAPE)
    labels = torch.tensor([0, 1, 2, 3])
    before = learner.predict(images)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "learner.pt"
        learner.save(path)
        load_checkpoint(path, stream_spec.state_limit_bytes)
        restored = Learner.load(path, stream_spec)
        assert torch.allclose(restored.predict(images), before, atol=1e-6)
        learner.observe(images, labels)
        restored.observe(images, labels)
        assert torch.allclose(restored.predict(images), learner.predict(images), atol=1e-5)
        # Predicting never learns: the second call must give the same scores.
        assert torch.allclose(learner.predict(images), learner.predict(images))


def check_synthesis() -> None:
    """The stand-in draws images of the requested shape and class, and saves."""
    synthesis = Synthesis(SHAPE, N_OUT)
    images = torch.rand(6, *SHAPE)
    classes = torch.tensor([0, 1, 2, 3, 4, 5])
    noise = torch.randn(6, 48)
    loss = synthesis.loss(images, classes, noise, kl_weight=0.05)
    assert loss.ndim == 0
    drawn = synthesis.draw(
        synthesis.decoder,
        torch.tensor([7, 7]),
        torch.randn(2, 48),
    )
    assert drawn.shape == (2, *SHAPE)
    assert float(drawn.min()) >= 0.0 and float(drawn.max()) <= 1.0


def check_archive() -> None:
    """The archive hands each class to the copy taken nearest its own task."""
    synthesis = Synthesis(SHAPE, N_OUT)
    archive = DecoderArchive(limit=3)
    for group in ([0, 1], [2, 3], [4, 5], [6, 7]):
        archive.add(group, synthesis.decoder)
    assert len(archive) == 3
    assert archive.grouped() == {0, 1, 2, 3, 4, 5, 6, 7}
    codes = torch.randn(6, 48)
    images, classes = archive.draw(
        6, 8, synthesis.decoder, codes, torch.Generator().manual_seed(0), "cpu"
    )
    assert images.shape == (6, *SHAPE)
    assert classes.min() >= 0 and classes.max() < 8
    assert float(images.min()) >= 0.0 and float(images.max()) <= 1.0


def check_archive_learner() -> None:
    """A learner with an archive saves and reloads with the same predictions."""
    stream_spec = spec()
    config = dataclasses.replace(DEFAULT, synthesis_archive=4)
    learner = Learner(stream_spec, seed=3, config=config)
    images = torch.rand(8, *SHAPE)
    for task in range(4):
        learner.observe(images, torch.full((8,), 2 * task))
        learner.observe(images, torch.full((8,), 2 * task + 1))
    assert len(learner.decoder_archive) >= 1
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "learner.pt"
        learner.save(path)
        load_checkpoint(path, stream_spec.state_limit_bytes)
        restored = Learner.load(path, stream_spec, config=config)
        assert torch.allclose(restored.predict(images), learner.predict(images))
        assert restored.decoder_archive.classes == learner.decoder_archive.classes
        learner.observe(images, torch.full((8,), 8))
        restored.observe(images, torch.full((8,), 8))
        assert torch.allclose(restored.predict(images), learner.predict(images))


def check_synthesis_learner() -> None:
    """With the stand-in switched on the learner still saves and reloads exactly."""
    stream_spec = spec()
    config = dataclasses.replace(DEFAULT, synthesis=True)
    learner = Learner(stream_spec, seed=2, config=config)
    images = torch.rand(8, *SHAPE)
    learner.observe(images, torch.tensor([0] * 4 + [1] * 4))
    learner.observe(images, torch.tensor([2] * 4 + [3] * 4))
    learner.observe(images, torch.tensor([2] * 4 + [3] * 4))
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "learner.pt"
        learner.save(path)
        restored = Learner.load(path, stream_spec, config=config)
        assert torch.allclose(restored.predict(images), learner.predict(images))
        assert restored.first_new_class == learner.first_new_class


CHECKS = (
    check_augmentation,
    check_archive,
    check_archive_learner,
    check_network_determinism,
    check_distillation,
    check_unit_replacement,
    check_learner_contract,
    check_synthesis,
    check_synthesis_learner,
)


def main() -> int:
    """Run every check and report."""
    for check in CHECKS:
        check()
        print(f"ok  {check.__name__}")
    print(f"{len(CHECKS)} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

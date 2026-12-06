"""Check prediction invariance and compare a split run to uninterrupted training."""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from typing import Any

import torch
from plasticity_retention_learner import Learner
from plasticity_retention_runtime import StreamSpec


def load_file(path: Path) -> dict[str, Any]:
    """Read a saved learner as plain tensors and values on the CPU.

    Args:
        path: A file written by Learner.save().

    Returns:
        The stored dictionary.
    """
    return torch.load(path, weights_only=True, map_location="cpu")


def exercise(device: str, settings: dict[str, Any] | None) -> None:
    """Interleave saving, restoring, predicting and training on random batches.

    Args:
        device: Torch device string to run on.
        settings: Learner configuration entries, or None for the defaults.

    Raises:
        AssertionError: If a restored learner differs from the live one, if
            predicting changes the learner, or if a saved file is too large.
    """
    spec = StreamSpec((3, 32, 32), 10, "cnn", (8,), (8,), device, 256 * 1024**2, 3600)
    learner = Learner(spec, 17, config=settings)
    generator = torch.Generator(device=device).manual_seed(1)

    def image_batch(size: int) -> torch.Tensor:
        """Draw random images.

        Args:
            size: Number of images.

        Returns:
            Images in [0, 1], shape (size, 3, 32, 32).
        """
        return torch.rand((size, 3, 32, 32), device=device, generator=generator)

    with tempfile.TemporaryDirectory() as directory:
        first, second = (Path(directory) / name for name in ("first.pt", "second.pt"))

        def check_saved_copy() -> Learner:
            """Restore the learner and check that both predict the same.

            Returns:
                The restored copy.

            Raises:
                AssertionError: If the copy predicts differently, a single
                    image scores differently than within a batch, predicting
                    changes the saved state, or the file is too large.
            """
            learner.save(first)
            before = load_file(first)
            copy = Learner.load(first, spec)
            images = image_batch(14)
            predicted = learner.predict(images)
            assert predicted.shape == (14, spec.n_outputs)
            assert bool(torch.isfinite(predicted).all())
            torch.testing.assert_close(copy.predict(images), predicted)
            torch.testing.assert_close(
                copy.predict(images[3:4]), predicted[3:4], rtol=1e-4, atol=2e-6
            )
            learner.save(second)
            after = load_file(second)
            torch.testing.assert_close(before, after, atol=0, rtol=0)
            assert first.stat().st_size < spec.state_limit_bytes
            return copy

        def compare_training(copy: Learner, class_batches: list[list[int]]) -> None:
            """Train the learner and its restored copy on the same batches.

            Args:
                copy: A learner restored from the live one.
                class_batches: The labels of every batch.

            Raises:
                AssertionError: If the two saved states differ afterwards or
                    a file is too large.
            """
            for batch in class_batches:
                inputs = image_batch(len(batch))
                targets = torch.tensor(batch, device=device)
                learner.observe(inputs, targets)
                copy.observe(inputs, targets)
            learner.save(first)
            copy.save(second)
            for learner_path in (first, second):
                assert learner_path.stat().st_size < spec.state_limit_bytes
            torch.testing.assert_close(
                load_file(first), load_file(second), atol=1e-6, rtol=1e-5
            )

        compare_training(check_saved_copy(), [[0, 1, 1], [0, 1], [1, 1, 0, 0]])
        compare_training(
            check_saved_copy(), [[0, 1], [1, 2, 3], [2, 3, 3], [3, 4, 5], [5]]
        )
        compare_training(check_saved_copy(), [[4, 5, 5], [6, 7, 4], [6], [6, 7]])


def main() -> None:
    """Run the checks with the default and two small configurations."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="cuda")
    args = parser.parse_args()
    torch.set_num_threads(2)
    exercise(args.device, None)
    for use_energy in (False, True):
        settings = {
            "warm_classes": 2,
            "burn_examples": 8,
            "contrast": 0.65,
            "replay_ratio": 2,
            "energy_generator": use_energy,
            "balance": 0.32,
        }
        exercise(args.device, settings)
    print(f"Contract checks passed on {args.device}")


if __name__ == "__main__":
    main()

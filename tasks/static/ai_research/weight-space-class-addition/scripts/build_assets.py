"""Author-side asset build. Not shipped to the candidate or the verifier.

Reads the CIFAR-10 python batches and writes:

  tests/private/test-images.u8, test-labels.u8   the 10,000 test images and labels as raw uint8, in
                                                 the layout the grader pins by SHA-256 (git-ignored)
  environment/data/increment_{1..5}.npz          all 5,000 training images of each of the two
                                                 classes of an increment (git-ignored)
  environment/inputs/start.safetensors           random initial weights (PyTorch default
                                                 initialisation, fixed seed)
  environment/inputs/spec.json, tests/spec.json  tensors, classes, increments, conventions
  scripts/manifest.json                          class order, seed, SHA-256 values

usage: python build_assets.py /path/to/cifar-10-batches-py
"""

import hashlib
import json
import pickle
import sys
from pathlib import Path

import numpy as np

TASK = Path(__file__).resolve().parents[1]
CLASSES = ("airplane", "automobile", "bird", "cat", "deer", "dog", "frog", "horse", "ship", "truck")
ORDER = (1, 8, 3, 7, 2, 0, 5, 9, 4, 6)
INCREMENTS = 5
SEED_START = 20261207
TEST_SHA256 = {
    "test-images.u8": "177777c33ba79825320efa646ad04a94bdc3c80e4ebe3bd21724f8cdfd4b9d56",
    "test-labels.u8": "cec8a24a1e92aa2ecaa0bbd3dbfa86bf6cd8759fbd209a832824c8cf0afca9d5",
}
TENSORS = {
    "conv1.weight": [16, 3, 5, 5],
    "conv1.bias": [16],
    "conv2.weight": [32, 16, 5, 5],
    "conv2.bias": [32],
    "conv3.weight": [64, 32, 3, 3],
    "conv3.bias": [64],
    "fc1.weight": [64, 64],
    "fc1.bias": [64],
    "fc2.weight": [10, 64],
    "fc2.bias": [10],
}


def load_batches(root: Path, names: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """Read CIFAR-10 python batches as channel-first uint8 images and uint8 labels.

    Args:
        root: The cifar-10-batches-py directory.
        names: Batch file names, in order.

    Returns:
        (images [N, 3, 32, 32] uint8, labels [N] uint8), in file order.
    """
    xs, ys = [], []
    for name in names:
        with open(root / name, "rb") as fh:
            d = pickle.load(fh, encoding="bytes")
        xs.append(np.asarray(d[b"data"], dtype=np.uint8))
        ys += d[b"labels"]
    return np.concatenate(xs).reshape(-1, 3, 32, 32), np.asarray(ys, dtype=np.uint8)


def sha256(path: Path) -> str:
    """Hex SHA-256 of a file, recorded in the manifest so a rebuild can be compared."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_test_files(root: Path) -> list[Path]:
    """Write the private test files and check them against the grader's pinned hashes.

    Args:
        root: The cifar-10-batches-py directory.

    Returns:
        The two written paths.

    Raises:
        ValueError: A written file does not have the SHA-256 that tests/grade.py pins.
    """
    images, labels = load_batches(root, ["test_batch"])
    private = TASK / "tests" / "private"
    private.mkdir(parents=True, exist_ok=True)
    for stale in private.glob("*.npz"):
        stale.unlink()
    (private / "test-images.u8").write_bytes(images.tobytes())
    (private / "test-labels.u8").write_bytes(labels.tobytes())
    for name, expected in TEST_SHA256.items():
        if sha256(private / name) != expected:
            raise ValueError(f"{name} does not match the hash pinned in tests/grade.py")
    return [private / name for name in TEST_SHA256]


def write_increments(root: Path) -> list[Path]:
    """Write one training file per increment: every training image of its two classes.

    Args:
        root: The cifar-10-batches-py directory.

    Returns:
        The five written paths, in increment order.
    """
    images, labels = load_batches(root, [f"data_batch_{i}" for i in range(1, 6)])
    data = TASK / "environment" / "data"
    data.mkdir(parents=True, exist_ok=True)
    for stale in data.glob("*.npz"):
        stale.unlink()
    paths = []
    for k in range(1, INCREMENTS + 1):
        keep = np.isin(labels, ORDER[2 * k - 2 : 2 * k])
        path = data / f"increment_{k}.npz"
        np.savez_compressed(path, images=images[keep], labels=labels[keep])
        paths.append(path)
    return paths


def write_start() -> Path:
    """Write the random initial weights: PyTorch's default layer initialisation, fixed seed."""
    import torch
    from safetensors.torch import save_file

    torch.manual_seed(SEED_START)
    layers = {
        "conv1": torch.nn.Conv2d(3, 16, 5, padding=2),
        "conv2": torch.nn.Conv2d(16, 32, 5, padding=2),
        "conv3": torch.nn.Conv2d(32, 64, 3, padding=1),
        "fc1": torch.nn.Linear(64, 64),
        "fc2": torch.nn.Linear(64, 10),
    }
    w = {}
    for name, layer in layers.items():
        w[f"{name}.weight"] = layer.weight.detach().clone().float().contiguous()
        w[f"{name}.bias"] = layer.bias.detach().clone().float().contiguous()
    path = TASK / "environment" / "inputs" / "start.safetensors"
    save_file(w, str(path))
    return path


def write_spec() -> None:
    """Write spec.json to the sandbox inputs and to the verifier image, identical."""
    increments = []
    for k in range(1, INCREMENTS + 1):
        new, seen = ORDER[2 * k - 2 : 2 * k], sorted(ORDER[: 2 * k])
        increments.append(
            {
                "increment": k,
                "data": f"/app/inputs/increment_{k}.npz",
                "new_classes": {str(c): CLASSES[c] for c in new},
                "seen_classes": seen,
                "submit": f"/app/submission/model_{k}.safetensors",
                "scored_on": f"the {1000 * len(seen):,} test images of the seen classes, argmax over their logits",
            }
        )
    spec = {
        "task": "wsca-cifar10-increments",
        "dtype": "float32",
        "tensors": TENSORS,
        "architecture": "small CNN: conv5x5(3->16, pad 2) relu maxpool2, conv5x5(16->32, pad 2) relu maxpool2, "
        "conv3x3(32->64, pad 1) relu, global average pool, fc 64->64 relu, fc 64->10",
        "classes": list(CLASSES),
        "input": {
            "shape": [3, 32, 32],
            "layout": "channel (0 red, 1 green, 2 blue), row (top to bottom), column (left to right)",
            "scaling": "x = pixel / 255, each channel in [0, 1]",
        },
        "conv": "cross-correlation as in PyTorch Conv2d: out[o, i, j] = bias[o] + sum_c sum_u sum_v "
        "weight[o, c, u, v] * in[c, i + u, j + v] (after zero padding)",
        "global_average_pool": "g[c] = the mean of the 64 values of channel c of the [64, 8, 8] map",
        "output": "10 logits, class k = the k-th entry of classes; for the file of an increment the prediction is "
        "the argmax over the logits of its seen classes (logits within 1e-9 x max(1, |max logit|) of the maximum "
        "count as tied; ties go to the lowest class index)",
        "metric": "mean over the five increments of the accuracy on the CIFAR-10 test images of the seen classes",
        "start": {
            "file": "/app/inputs/start.safetensors",
            "what": "random initial weights: PyTorch's default initialisation of Conv2d and Linear layers",
        },
        "increment_files": {
            "images": "uint8 array [10000, 3, 32, 32], channel (0 red, 1 green, 2 blue), row, column; divide by "
            "255 for the network",
            "labels": "uint8 array [10000], class index; all 5,000 CIFAR-10 training images of each of the two "
            "classes of the increment",
        },
        "increments": increments,
    }
    text = json.dumps(spec, indent=1) + "\n"
    (TASK / "environment" / "inputs" / "spec.json").write_text(text)
    (TASK / "tests" / "spec.json").write_text(text)


def main() -> None:
    """Build the assets named in the module docstring and write the manifest."""
    root = Path(sys.argv[1])
    assets = [*write_test_files(root), *write_increments(root), write_start()]
    write_spec()
    manifest = {
        "order": {str(c): CLASSES[c] for c in ORDER},
        "seed_start": SEED_START,
        "sha256": {str(p.relative_to(TASK)): sha256(p) for p in assets},
    }
    (TASK / "scripts" / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()

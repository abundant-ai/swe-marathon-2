"""Author-side asset build. Not shipped to the candidate or the verifier.

Reads the CIFAR-100 python archive and writes:

  tests/private/cifar100_test.npz                the 10,000 test images and fine labels (git-ignored)
  environment/data/increment_{1..10}.npz         all 500 training images of each of the ten classes
                                                 of an increment (git-ignored)
  environment/data/start.safetensors             random initial weights (PyTorch default
                                                 initialisation, fixed seed; git-ignored)
  environment/inputs/spec.json, tests/spec.json  tensors, classes, increments, conventions
  scripts/manifest.json                          class order, seeds, SHA-256 values

tests/grade.py pins the SHA-256 of the test file; this script refuses to finish if they differ.

usage: python build_assets.py /path/to/cifar-100-python.tar.gz
"""

import hashlib
import importlib.util
import json
import pickle
import re
import sys
import tarfile
from pathlib import Path

import numpy as np

TASK = Path(__file__).resolve().parents[1]
INCREMENTS = 10
PER_INCREMENT = 10
SEED_ORDER = 20261208
SEED_START = 20261209


def load(archive: tarfile.TarFile, member: str) -> tuple[np.ndarray, np.ndarray]:
    """Read one split of the CIFAR-100 archive.

    Args:
        archive: The opened cifar-100-python.tar.gz.
        member: "train" or "test".

    Returns:
        (images [N, 3, 32, 32] uint8, fine labels [N] uint8), in file order.
    """
    d = pickle.load(archive.extractfile(f"cifar-100-python/{member}"), encoding="bytes")
    images = np.asarray(d[b"data"], dtype=np.uint8).reshape(-1, 3, 32, 32)
    return np.ascontiguousarray(images), np.asarray(d[b"fine_labels"], dtype=np.uint8)


def sha256(path: Path) -> str:
    """Hex SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_model() -> object:
    """Import the task's network definition from the sandbox inputs."""
    spec = importlib.util.spec_from_file_location("wsca_model", TASK / "environment" / "inputs" / "model.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> None:
    """Build the assets named in the module docstring and write the manifest."""
    import torch
    from safetensors.torch import save_file

    archive = tarfile.open(sys.argv[1])  # noqa: SIM115 - read once, script exits
    names = [
        n.decode()
        for n in pickle.load(archive.extractfile("cifar-100-python/meta"), encoding="bytes")[b"fine_label_names"]
    ]
    order = [int(c) for c in np.random.default_rng(SEED_ORDER).permutation(100)]
    xtr, ytr = load(archive, "train")
    xte, yte = load(archive, "test")

    private = TASK / "tests" / "private"
    private.mkdir(parents=True, exist_ok=True)
    test_path = private / "cifar100_test.npz"
    np.savez(test_path, images=xte, labels=yte)

    data = TASK / "environment" / "data"
    data.mkdir(parents=True, exist_ok=True)
    increments, paths = [], []
    for k in range(1, INCREMENTS + 1):
        new = order[PER_INCREMENT * (k - 1) : PER_INCREMENT * k]
        keep = np.isin(ytr, new)
        path = data / f"increment_{k}.npz"
        np.savez_compressed(path, images=xtr[keep], labels=ytr[keep])
        paths.append(path)
        increments.append(
            {
                "increment": k,
                "data": f"/app/inputs/increment_{k}.npz",
                "new_classes": {str(c): names[c] for c in new},
                "seen_classes": sorted(order[: PER_INCREMENT * k]),
                "submit": f"/app/submission/model_{k}.safetensors",
            }
        )

    model = load_model()
    torch.manual_seed(SEED_START)
    state = model.float_state(model.Net())
    start_path = data / "start.safetensors"
    save_file(state, str(start_path))

    spec = {
        "task": "wsca-cifar100-increments",
        "dtype": "float32",
        "tensors": {name: list(t.shape) for name, t in state.items()},
        "architecture": "ResNet-18 for 32x32 images at half width (stem 32; blocks 32, 32, 64, 64, 128, 128, 256, "
        "256; batch norm), global average pool, linear 256 -> 100; defined in /app/inputs/model.py",
        "classes": names,
        "input": {
            "shape": [3, 32, 32],
            "layout": "channel (0 red, 1 green, 2 blue), row (top to bottom), column (left to right)",
            "scaling": "x = pixel / 255; model.py subtracts MEAN and divides by STD per channel inside forward",
        },
        "output": "100 logits, class k = the k-th entry of classes; for the file of an increment the prediction is "
        "the argmax over the logits of its seen classes (ties go to the lowest class index)",
        "evaluation": "Net() from model.py in evaluation mode (stored batch-norm statistics), float64, CPU",
        "metric": "mean over the ten increments of the accuracy on the CIFAR-100 test images of the seen classes",
        "start": {
            "file": "/app/inputs/start.safetensors",
            "what": "random initial weights: PyTorch's default initialisation of Net()",
        },
        "increment_files": {
            "images": "uint8 array [5000, 3, 32, 32], channel, row, column; divide by 255 for the network",
            "labels": "uint8 array [5000], class index (CIFAR-100 fine label); all 500 CIFAR-100 training images "
            "of each of the ten classes of the increment",
        },
        "increments": increments,
    }
    text = json.dumps(spec, indent=1) + "\n"
    (TASK / "environment" / "inputs" / "spec.json").write_text(text)
    (TASK / "tests" / "spec.json").write_text(text)

    pinned = re.search(r'TEST_SHA256 = "([0-9a-f]*)"', (TASK / "tests" / "grade.py").read_text()).group(1)
    if pinned != sha256(test_path):
        raise ValueError(f"tests/grade.py pins {pinned or 'nothing'}; the built test file is {sha256(test_path)}")
    manifest = {
        "order": order,
        "seeds": {"order": SEED_ORDER, "start": SEED_START},
        "sha256": {str(p.relative_to(TASK)): sha256(p) for p in [test_path, *paths, start_path]},
    }
    (TASK / "scripts" / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest["sha256"], indent=2))


if __name__ == "__main__":
    main()

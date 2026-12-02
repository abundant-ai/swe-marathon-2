"""Author-side asset build. Not shipped to the candidate or the verifier.

Reads the CIFAR-10 python batches and writes (all git-ignored):

  environment/data/cifar10_train.npz    the 50,000 training images and labels, for the sandbox
  tests/private/cifar10_train.npz       the same file, for the verifier's own protocol runs
  tests/private/cifar10_test.npz        the 10,000 test images and labels, verifier only

and scripts/manifest.json with their SHA-256 values. Images are uint8 [N, 32, 32, 3].

tests/reference.json (the two anchors of the reward) is not built here: it comes from running
the scratch and continual-backpropagation learners through the verifier's protocol on a GPU.

usage: python build_assets.py /path/to/cifar-10-batches-py
"""

import hashlib
import json
import pickle
import sys
from pathlib import Path

import numpy as np

TASK = Path(__file__).resolve().parents[1]


def load_batches(root: Path, names: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """Read CIFAR-10 python batches as channel-last uint8 images and int64 labels.

    Args:
        root: The cifar-10-batches-py directory.
        names: Batch file names, in order.

    Returns:
        (images [N, 32, 32, 3] uint8, labels [N] int64), in file order.
    """
    xs, ys = [], []
    for name in names:
        with open(root / name, "rb") as fh:
            d = pickle.load(fh, encoding="bytes")
        xs.append(np.asarray(d[b"data"], dtype=np.uint8))
        ys += d[b"labels"]
    images = np.concatenate(xs).reshape(-1, 3, 32, 32).transpose(0, 2, 3, 1)
    return np.ascontiguousarray(images), np.asarray(ys, dtype=np.int64)


def sha256(path: Path) -> str:
    """Hex SHA-256 of a file, recorded in the manifest so a rebuild can be compared."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    """Write the three data files and the manifest."""
    root = Path(sys.argv[1])
    train = load_batches(root, [f"data_batch_{i}" for i in range(1, 6)])
    test = load_batches(root, ["test_batch"])
    targets = {
        TASK / "environment" / "data" / "cifar10_train.npz": train,
        TASK / "tests" / "private" / "cifar10_train.npz": train,
        TASK / "tests" / "private" / "cifar10_test.npz": test,
    }
    for path, (images, labels) in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, images=images, labels=labels)
    manifest = {
        "train_images": len(train[1]),
        "test_images": len(test[1]),
        "sha256": {str(p.relative_to(TASK)): sha256(p) for p in targets},
    }
    (TASK / "scripts" / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )
    print(manifest)


if __name__ == "__main__":
    main()

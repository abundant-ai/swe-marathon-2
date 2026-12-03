"""Author-side asset build. Not shipped to the candidate or the verifier.

Reads the CIFAR-100 python archive and writes (all git-ignored):

  environment/data/cifar100_train.npz    the 50,000 training images and fine labels, for the sandbox
  tests/private/cifar100_train.npz       the same file, for the verifier's own protocol run
  tests/private/cifar100_test.npz        the 10,000 test images and fine labels, verifier only

  environment/data/start.pt, instance.json   start checkpoint and class order of the sandbox instance
  tests/private/start.pt, instance.json      the same for the grading instance

and scripts/manifest.json with their SHA-256 values. Images are uint8 [N, 32, 32, 3]. The class order of an
instance is numpy's default_rng(seed).permutation(100); the checkpoints are trained by
scripts/replication/tf_lab.py on Oddish (see the README) and are only copied here.

tests/reference.json (the reward anchors of the grading instance) is not built here; see the README.

usage: python build_assets.py /path/to/cifar-100-python.tar.gz SANDBOX_START.pt GRADING_START.pt
"""

import hashlib
import json
import pickle
import shutil
import sys
import tarfile
from pathlib import Path

import numpy as np

TASK = Path(__file__).resolve().parents[1]
SANDBOX_SEED, GRADING_SEED = 0, 1


def load(archive: tarfile.TarFile, member: str) -> tuple[np.ndarray, np.ndarray]:
    """Read one split of the archive as channel-last uint8 images and int64 fine labels."""
    d = pickle.load(archive.extractfile(f"cifar-100-python/{member}"), encoding="bytes")
    images = np.asarray(d[b"data"], dtype=np.uint8).reshape(-1, 3, 32, 32).transpose(0, 2, 3, 1)
    return np.ascontiguousarray(images), np.asarray(d[b"fine_labels"], dtype=np.int64)


def sha256(path: Path) -> str:
    """Hex SHA-256 of a file, recorded in the manifest so a rebuild can be compared."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    """Write the data files, the two instances and the manifest."""
    with tarfile.open(sys.argv[1]) as archive:
        train, test = load(archive, "train"), load(archive, "test")
    if np.bincount(train[1], minlength=100).tolist() != [500] * 100 or np.bincount(test[1]).tolist() != [100] * 100:
        raise SystemExit("unexpected class counts")
    targets = {
        TASK / "environment" / "data" / "cifar100_train.npz": train,
        TASK / "tests" / "private" / "cifar100_train.npz": train,
        TASK / "tests" / "private" / "cifar100_test.npz": test,
    }
    for path, (images, labels) in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, images=images, labels=labels)
    instances = {"environment/data": (SANDBOX_SEED, sys.argv[2]), "tests/private": (GRADING_SEED, sys.argv[3])}
    for folder, (seed, checkpoint) in instances.items():
        order = [int(c) for c in np.random.default_rng(seed).permutation(100)]
        (TASK / folder / "instance.json").write_text(json.dumps({"class_order": order}) + "\n")
        shutil.copyfile(checkpoint, TASK / folder / "start.pt")
        for name in ("instance.json", "start.pt"):
            targets[TASK / folder / name] = None
    manifest = {
        "train_images": len(train[1]),
        "test_images": len(test[1]),
        "sha256": {str(p.relative_to(TASK)): sha256(p) for p in targets},
    }
    (TASK / "scripts" / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(manifest)


if __name__ == "__main__":
    main()

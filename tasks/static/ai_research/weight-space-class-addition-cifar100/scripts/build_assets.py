"""Author-side asset build. Not shipped to the candidate or the verifier.

Writes (all git-ignored):

  environment/data/start.pt           the starting weights: the network trained on the 50 old classes
  environment/data/new_classes.npz    100 labelled training images of each of the 50 new classes
  tests/private/cifar100_test.npz     the 10,000 test images and fine labels, verifier only
  solution/model.pt                   the reference weights (the network trained on all 100 classes), if given

and, tracked, environment/data-independent files: environment/app/classes.json and tests/classes.json (the
old and new class ids) and scripts/manifest.json (SHA-256 values). Images are uint8 [N, 32, 32, 3].

The class order is numpy's default_rng(ORDER_SEED).permutation(100): the first 50 are the old classes. The
budget images are drawn by default_rng(BUDGET_SEED) from each new class's 500 training images. The two weight
files are trained on Oddish (see the README) and only copied here. tests/reference.json is not built here.

usage: python build_assets.py SOURCE START.pt [REFERENCE.pt]

SOURCE is the CIFAR-100 python archive (cifar-100-python.tar.gz) or a directory holding cifar100_train.npz
and cifar100_test.npz written by an earlier build.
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
ORDER_SEED, BUDGET_SEED, OLD_CLASSES, BUDGET_PER_CLASS = 0, 20261206, 50, 100


def load_archive(path: Path) -> dict:
    """Both splits of the archive as channel-last uint8 images and int64 fine labels."""
    out = {}
    with tarfile.open(path) as archive:
        for split in ("train", "test"):
            d = pickle.load(archive.extractfile(f"cifar-100-python/{split}"), encoding="bytes")
            images = np.asarray(d[b"data"], dtype=np.uint8).reshape(-1, 3, 32, 32).transpose(0, 2, 3, 1)
            out[split] = (np.ascontiguousarray(images), np.asarray(d[b"fine_labels"], dtype=np.int64))
    return out


def sha256(path: Path) -> str:
    """Hex SHA-256 of a file, recorded in the manifest so a rebuild can be compared."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    """Write the data files, the class lists and the manifest."""
    source = Path(sys.argv[1])
    if source.is_dir():
        data = {
            s: (d["images"], d["labels"]) for s in ("train", "test") for d in [np.load(source / f"cifar100_{s}.npz")]
        }
    else:
        data = load_archive(source)
    (train_x, train_y), (test_x, test_y) = data["train"], data["test"]
    if np.bincount(train_y, minlength=100).tolist() != [500] * 100 or np.bincount(test_y).tolist() != [100] * 100:
        raise SystemExit("unexpected class counts")
    order = [int(c) for c in np.random.default_rng(ORDER_SEED).permutation(100)]
    classes = {"old_classes": sorted(order[:OLD_CLASSES]), "new_classes": sorted(order[OLD_CLASSES:])}
    rng = np.random.default_rng(BUDGET_SEED)
    rows = np.sort(
        np.concatenate(
            [rng.choice(np.flatnonzero(train_y == c), BUDGET_PER_CLASS, replace=False) for c in classes["new_classes"]]
        )
    )
    written = {}
    for folder in ("environment/data", "tests/private"):
        (TASK / folder).mkdir(parents=True, exist_ok=True)
    budget = TASK / "environment" / "data" / "new_classes.npz"
    np.savez_compressed(budget, images=train_x[rows], labels=train_y[rows])
    test = TASK / "tests" / "private" / "cifar100_test.npz"
    np.savez_compressed(test, images=test_x, labels=test_y)
    start = TASK / "environment" / "data" / "start.pt"
    shutil.copyfile(sys.argv[2], start)
    written.update({p: sha256(p) for p in (budget, test, start)})
    if len(sys.argv) > 3:
        reference = TASK / "solution" / "model.pt"
        shutil.copyfile(sys.argv[3], reference)
        written[reference] = sha256(reference)
    for folder in ("environment/app", "tests"):
        (TASK / folder / "classes.json").write_text(json.dumps(classes) + "\n")
    manifest = {
        "budget_images": len(rows),
        "test_images": len(test_y),
        "sha256": {str(p.relative_to(TASK)): h for p, h in written.items()},
    }
    (TASK / "scripts" / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(manifest)


if __name__ == "__main__":
    main()

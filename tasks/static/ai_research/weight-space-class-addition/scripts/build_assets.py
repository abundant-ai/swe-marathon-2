"""Author-side asset build. Not shipped to the candidate or the verifier.

Reads the CIFAR-10 python batches and writes the binary assets of the task:

  tests/private/test-images.u8, test-labels.u8   the 10,000 test images and labels as raw
                                                 uint8, in the layout WeightBench's grader
                                                 pins by SHA-256 (git-ignored)
  environment/inputs/new_classes.npz             100 training images of each new class
  environment/inputs/start.safetensors           the starting network (only with --train)
  solution/model.safetensors                     the full-data reference (only with --train)
  scripts/manifest.json                          classes, seeds, accuracies, SHA-256 values

Without --train the two weight files are left as they are and only measured. Training uses
the recipe of WeightBench's reference: AdamW (learning rate 3e-3, one-cycle, weight decay
5e-4), 40 epochs, batch 128, random horizontal flips and 4-pixel crops, pixel / 255, on the
first 45,000 training images (all ten classes for the reference, the old classes for the
starting network, whose other logits are masked and other fc2 rows set to zero).

usage: python build_assets.py /path/to/cifar-10-batches-py [--train]
"""

import argparse
import hashlib
import importlib.util
import json
import pickle
import sys
from pathlib import Path

import numpy as np

TASK = Path(__file__).resolve().parents[1]
CLASSES = (
    "airplane",
    "automobile",
    "bird",
    "cat",
    "deer",
    "dog",
    "frog",
    "horse",
    "ship",
    "truck",
)
OLD_COUNT = 5
SEED_OLD_CLASSES = 20261204
SEED_NEW_IMAGES = 20261205
SEED_TRAINING = 0
PER_NEW_CLASS = 100
TRAIN_POOL = 45000
EPOCHS = 40
BATCH = 128
TEST_SHA256 = {
    "test-images.u8": "177777c33ba79825320efa646ad04a94bdc3c80e4ebe3bd21724f8cdfd4b9d56",
    "test-labels.u8": "cec8a24a1e92aa2ecaa0bbd3dbfa86bf6cd8759fbd209a832824c8cf0afca9d5",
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


def old_classes() -> list[int]:
    """The classes the starting network knows: OLD_COUNT of ten, drawn with a fixed seed."""
    drawn = np.random.default_rng(SEED_OLD_CLASSES).choice(10, OLD_COUNT, replace=False)
    return sorted(int(c) for c in drawn)


def sha256(path: Path) -> str:
    """Hex SHA-256 of a file, recorded in the manifest so a rebuild can be compared."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_test_files(root: Path) -> None:
    """Write the private test files and check them against the grader's pinned hashes.

    Args:
        root: The cifar-10-batches-py directory.

    Raises:
        ValueError: A written file does not have the SHA-256 that tests/grade.py pins.
    """
    images, labels = load_batches(root, ["test_batch"])
    private = TASK / "tests" / "private"
    private.mkdir(parents=True, exist_ok=True)
    (private / "test-images.u8").write_bytes(images.tobytes())
    (private / "test-labels.u8").write_bytes(labels.tobytes())
    for name, expected in TEST_SHA256.items():
        if sha256(private / name) != expected:
            raise ValueError(f"{name} does not match the hash pinned in tests/grade.py")


def write_new_class_images(
    images: np.ndarray, labels: np.ndarray, new: list[int]
) -> Path:
    """Write the training budget: PER_NEW_CLASS images of each new class.

    Args:
        images: The first TRAIN_POOL training images, [N, 3, 32, 32] uint8.
        labels: Their labels.
        new: The new classes, ascending.

    Returns:
        Path of the written npz, with `images` and `labels` in ascending index order.
    """
    rng = np.random.default_rng(SEED_NEW_IMAGES)
    pick = np.sort(
        np.concatenate(
            [
                rng.choice(np.flatnonzero(labels == c), PER_NEW_CLASS, replace=False)
                for c in new
            ]
        )
    )
    path = TASK / "environment" / "inputs" / "new_classes.npz"
    np.savez_compressed(path, images=images[pick], labels=labels[pick])
    return path


def train(
    images: np.ndarray, labels: np.ndarray, classes: list[int], out: Path
) -> None:
    """Train the network on the given classes with WeightBench's reference recipe.

    Called with all ten classes for the reference and with the old classes for the starting
    network. Needs torch. Logits of classes outside `classes` are masked during training and
    their fc2 rows are zero in the saved file.

    Args:
        images: Training pool, [N, 3, 32, 32] uint8.
        labels: Their labels.
        classes: Classes to train on; images of other classes are not used.
        out: Destination safetensors file.
    """
    import torch
    import torch.nn.functional as F
    from safetensors.torch import save_file

    torch.manual_seed(SEED_TRAINING)
    keep = np.isin(labels, classes)
    x = torch.from_numpy(images[keep]).float() / 255
    y = torch.from_numpy(labels[keep].astype(np.int64))
    conv = {
        "conv1": torch.nn.Conv2d(3, 16, 5, padding=2),
        "conv2": torch.nn.Conv2d(16, 32, 5, padding=2),
        "conv3": torch.nn.Conv2d(32, 64, 3, padding=1),
    }
    fc = {"fc1": torch.nn.Linear(64, 64), "fc2": torch.nn.Linear(64, 10)}
    layers = conv | fc
    mask = torch.full((10,), -1e9)
    mask[classes] = 0.0

    def forward(z: "torch.Tensor") -> "torch.Tensor":
        z = F.max_pool2d(F.relu(conv["conv1"](z)), 2)
        z = F.max_pool2d(F.relu(conv["conv2"](z)), 2)
        z = F.relu(conv["conv3"](z)).mean(dim=(2, 3))
        return fc["fc2"](F.relu(fc["fc1"](z)))

    params = [p for m in layers.values() for p in m.parameters()]
    opt = torch.optim.AdamW(params, lr=3e-3, weight_decay=5e-4)
    steps = len(x) // BATCH
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 3e-3, total_steps=EPOCHS * steps)
    for _ in range(EPOCHS):
        perm = torch.randperm(len(x))
        for b in range(steps):
            idx = perm[b * BATCH : (b + 1) * BATCH]
            xb = x[idx]
            flip = torch.rand(len(idx)) < 0.5
            xb = F.pad(
                torch.where(flip.view(-1, 1, 1, 1), xb.flip(3), xb), (4, 4, 4, 4)
            )
            i, j = torch.randint(0, 9, (2,)).tolist()
            loss = F.cross_entropy(
                forward(xb[:, :, i : i + 32, j : j + 32]) + mask, y[idx]
            )
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
    w = {}
    for name, layer in layers.items():
        w[f"{name}.weight"] = layer.weight.detach().clone().float().contiguous()
        w[f"{name}.bias"] = layer.bias.detach().clone().float().contiguous()
    others = [c for c in range(10) if c not in classes]
    w["fc2.weight"][others] = 0.0
    w["fc2.bias"][others] = 0.0
    save_file(w, str(out))


def grade(path: Path) -> dict:
    """Score a weight file with the task's own grader on the private test files.

    Args:
        path: A safetensors file with the ten tensors.

    Returns:
        The grader's result: `metric` (accuracy) and `correct_per_class` among others.
    """
    tests = TASK / "tests"
    sys.path.insert(0, str(tests))
    spec = importlib.util.spec_from_file_location("wsca_grade", tests / "grade.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.PRIVATE = tests / "private"
    from safetensors.numpy import load_file

    return module.evaluate(load_file(str(path)))


def main() -> None:
    """Build the assets named in the module docstring and write the manifest."""
    ap = argparse.ArgumentParser()
    ap.add_argument("cifar_root", type=Path)
    ap.add_argument("--train", action="store_true")
    args = ap.parse_args()

    old = old_classes()
    new = [c for c in range(10) if c not in old]
    write_test_files(args.cifar_root)
    images, labels = load_batches(
        args.cifar_root, [f"data_batch_{i}" for i in range(1, 6)]
    )
    images, labels = images[:TRAIN_POOL], labels[:TRAIN_POOL]
    data_path = write_new_class_images(images, labels, new)

    start_path = TASK / "environment" / "inputs" / "start.safetensors"
    reference_path = TASK / "solution" / "model.safetensors"
    if args.train:
        train(images, labels, old, start_path)
        train(images, labels, list(range(10)), reference_path)
    start, reference = grade(start_path), grade(reference_path)
    print("start", start["metric"], "reference", reference["metric"])

    private = TASK / "tests" / "private"
    assets = [start_path, data_path, reference_path, *sorted(private.iterdir())]
    manifest = {
        "old_classes": {c: CLASSES[c] for c in old},
        "new_classes": {c: CLASSES[c] for c in new},
        "seeds": {
            "old_classes": SEED_OLD_CLASSES,
            "new_images": SEED_NEW_IMAGES,
            "training": SEED_TRAINING,
        },
        "images_per_new_class": PER_NEW_CLASS,
        "old_class_training_images": int(np.isin(labels, old).sum()),
        "start": {
            "accuracy": start["metric"],
            "correct_per_class": start["correct_per_class"],
        },
        "reference": {
            "accuracy": reference["metric"],
            "correct_per_class": reference["correct_per_class"],
        },
        "sha256": {str(p.relative_to(TASK)): sha256(p) for p in assets},
    }
    (TASK / "scripts" / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()

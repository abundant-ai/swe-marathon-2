"""Author-side asset build. Not shipped to the candidate or the verifier.

Reads the CIFAR-10 python batches and writes:

  environment/resources/base.safetensors   base weights (old classes only, new rows zeroed);
                                           rewritten only with --retrain-base
  environment/data/new_categories.npz      every training-split image of the seven new classes,
                                           100 labels kept per class, a fifth of them made wrong, and -1 for the rest
                                           (git-ignored, about 100 MB)
  tests/heldout.npz                        500 test-split images per class (uint8) and labels
  tests/reference.json                     old classes, the target accuracy, and the base
                                           weights' accuracies on tests/heldout.npz
  scripts/manifest.json                    seeds, counts, measured accuracies and SHA-256 of
                                           every asset

FLOOR_ACCURACY and TARGET_ACCURACY are the weaker-group accuracies that earn no reward and
full reward. They are set by hand from reference-solution and solver runs (see the README); this script only copies it into reference.json.

usage: python build_assets.py /path/to/cifar-10-batches-py [--retrain-base]
"""

import argparse
import hashlib
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "environment" / "resources"))
import model as M

OLD = (0, 3, 6)  # airplane, cat, frog
EPOCHS = 30
HELDOUT_PER_CLASS = 500
SEED_BASE = 11
FLOOR_ACCURACY = 0.35
TARGET_ACCURACY = 0.50
LABELLED_PER_CLASS = 100
SEED_LABELS = 21
WRONG_LABEL_RATE = 0.2
SEED_WRONG = 31


def load_split(root: Path, names: list[str]) -> tuple[np.ndarray, np.ndarray]:
    xs, ys = [], []
    for name in names:
        with open(root / name, "rb") as fh:
            d = pickle.load(fh, encoding="bytes")
        xs.append(d[b"data"])
        ys += d[b"labels"]
    x = np.concatenate(xs).reshape(-1, 3, 32, 32).transpose(0, 2, 3, 1)
    return np.ascontiguousarray(x), np.asarray(ys, dtype=np.int64)


def init_weights(seed: int) -> dict[str, torch.Tensor]:
    g = torch.Generator().manual_seed(seed)
    w = {}
    for name, shape in M.SHAPES.items():
        if name.endswith("bias"):
            w[name] = torch.zeros(shape)
        else:
            fan_in = int(np.prod(shape[1:]))
            w[name] = torch.randn(shape, generator=g) * (2.0 / fan_in) ** 0.5
    return w


def augment(x: torch.Tensor) -> torch.Tensor:
    if torch.rand(1).item() < 0.5:
        x = x.flip(3)
    p = F.pad(x, (4, 4, 4, 4), mode="reflect")
    i, j = torch.randint(0, 9, (2,)).tolist()
    return p[:, :, i : i + 32, j : j + 32]


def train(
    x: np.ndarray, y: np.ndarray, allowed: tuple[int, ...], seed: int, device: str
) -> dict[str, torch.Tensor]:
    torch.manual_seed(seed)
    w = {k: v.to(device).requires_grad_(True) for k, v in init_weights(seed).items()}
    xt = M.preprocess(x).to(device)
    yt = torch.from_numpy(y).to(device)
    mask = torch.full((10,), -1e9, device=device)
    mask[list(allowed)] = 0.0
    opt = torch.optim.SGD(
        w.values(), lr=0.05, momentum=0.9, weight_decay=5e-4, nesterov=True
    )
    n = len(xt)
    steps = EPOCHS * (n // 128)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 0.1, total_steps=steps)
    for _ in range(EPOCHS):
        perm = torch.randperm(n, device=device)
        for b in range(n // 128):
            idx = perm[b * 128 : (b + 1) * 128]
            loss = F.cross_entropy(M.forward(w, augment(xt[idx])) + mask, yt[idx])
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
    return {k: v.detach().cpu() for k, v in w.items()}


def group_accuracy(
    w: dict[str, torch.Tensor], x: np.ndarray, y: np.ndarray
) -> dict[str, float]:
    pred = M.predict(w, x)
    old = np.isin(y, OLD)
    return {
        "old": float((pred[old] == y[old]).mean()),
        "new": float((pred[~old] == y[~old]).mean()),
    }


def hide_labels(labels: np.ndarray, per_class: int, seed: int) -> np.ndarray:
    """Keep the label of a fixed number of images per class and replace the rest with -1.

    Called by main for the shipped new-category data.

    Args:
        labels: True class index of each image.
        per_class: Number of labels to keep in each class.
        seed: Seed of the random choice.

    Returns:
        An int64 copy of `labels` with -1 wherever the label is withheld.
    """
    out = labels.astype(np.int64).copy()
    rng = np.random.default_rng(seed)
    keep = np.zeros(len(out), dtype=bool)
    for c in np.unique(out):
        keep[rng.choice(np.flatnonzero(out == c), per_class, replace=False)] = True
    out[~keep] = -1
    return out


def corrupt_labels(labels: np.ndarray, rate: float, seed: int) -> np.ndarray:
    """Replace a fixed share of the given labels of each class with another class.

    Called by main after hide_labels. Entries equal to -1 (no label) are left alone.

    Args:
        labels: Shipped labels, -1 where the label is withheld.
        rate: Share of each class's given labels to make wrong.
        seed: Seed of the random choice.

    Returns:
        A copy in which round(rate * n) of the n given labels of each class name a different
        class, drawn uniformly from the other classes that have given labels.
    """
    out = labels.copy()
    rng = np.random.default_rng(seed)
    classes = sorted(int(c) for c in np.unique(labels) if c >= 0)
    for c in classes:
        members = np.flatnonzero(labels == c)
        wrong = rng.choice(members, round(rate * len(members)), replace=False)
        out[wrong] = rng.choice([k for k in classes if k != c], len(wrong))
    return out


def sha256(path: Path) -> str:
    """Hex SHA-256 of a file, recorded in the manifest so a rebuild can be compared."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    """Build every binary asset from the CIFAR-10 batches named on the command line."""
    ap = argparse.ArgumentParser()
    ap.add_argument("cifar_root", type=Path)
    ap.add_argument("--retrain-base", action="store_true")
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = ap.parse_args()

    xtr, ytr = load_split(args.cifar_root, [f"data_batch_{i}" for i in range(1, 6)])
    xte, yte = load_split(args.cifar_root, ["test_batch"])
    keep = np.concatenate(
        [np.flatnonzero(yte == c)[:HELDOUT_PER_CLASS] for c in range(10)]
    )
    xh, yh = xte[keep], yte[keep]
    new = [c for c in range(10) if c not in OLD]

    res = TASK / "environment" / "resources"
    base_path = res / "base.safetensors"
    if args.retrain_base:
        sel = np.isin(ytr, OLD)
        base = train(xtr[sel], ytr[sel], OLD, SEED_BASE, args.device)
        base["fc2.weight"][new] = 0.0
        base["fc2.bias"][new] = 0.0
        M.save_weights(base, base_path)
    base_acc = group_accuracy(M.load_weights(base_path), xh, yh)
    print("base", base_acc)

    data_path = TASK / "environment" / "data" / "new_categories.npz"
    data_path.parent.mkdir(exist_ok=True)
    sel = np.isin(ytr, new)
    shipped_labels = corrupt_labels(
        hide_labels(ytr[sel], LABELLED_PER_CLASS, SEED_LABELS),
        WRONG_LABEL_RATE,
        SEED_WRONG,
    )
    np.savez_compressed(data_path, images=xtr[sel], labels=shipped_labels)

    heldout_path = TASK / "tests" / "heldout.npz"
    np.savez_compressed(heldout_path, images=xh, labels=yh.astype(np.uint8))
    reference_path = TASK / "tests" / "reference.json"
    reference_path.write_text(
        json.dumps(
            {
                "old_classes": list(OLD),
                "floor_accuracy": FLOOR_ACCURACY,
                "target_accuracy": TARGET_ACCURACY,
                "base": base_acc,
            },
            indent=2,
        )
        + "\n"
    )
    (TASK / "scripts" / "manifest.json").write_text(
        json.dumps(
            {
                "old_classes": list(OLD),
                "base_epochs": EPOCHS,
                "seeds": {"base": SEED_BASE, "labels": SEED_LABELS},
                "labelled_per_class": LABELLED_PER_CLASS,
                "wrong_label_rate": WRONG_LABEL_RATE,
                "seed_wrong_labels": SEED_WRONG,
                "new_category_images": int(sel.sum()),
                "heldout_per_class": HELDOUT_PER_CLASS,
                "floor_accuracy": FLOOR_ACCURACY,
                "target_accuracy": TARGET_ACCURACY,
                "accuracy": {"base": base_acc},
                "sha256": {
                    str(p.relative_to(TASK)): sha256(p)
                    for p in (base_path, data_path, heldout_path)
                },
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()

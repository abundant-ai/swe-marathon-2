"""Author-side asset build. Not shipped to the candidate or the verifier.

Trains the base network (old classes only) and the joint reference (all classes) on the CIFAR-10
training split, then writes:

  environment/resources/base.safetensors      base weights, new-class output rows zeroed
  environment/resources/examples/<class>_<n>.png   K training images per class
  solution/model.safetensors                  joint reference weights (the oracle)
  tests/heldout.npz                           500 test images per class (uint8) and labels
  tests/reference.json                        reference and base accuracies on tests/heldout.npz
  scripts/manifest.json                       seeds, split, example indices, measured accuracies

usage: python build_assets.py /path/to/cifar-10-batches-py [--device cuda]
"""

import argparse
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "environment" / "resources"))
import model as M

OLD = (0, 3, 6)  # airplane, cat, frog
K = 2
EPOCHS = 30
HELDOUT_PER_CLASS = 500
SEED_BASE, SEED_JOINT, SEED_EXAMPLES = 11, 12, 13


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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cifar_root", type=Path)
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = ap.parse_args()

    xtr, ytr = load_split(args.cifar_root, [f"data_batch_{i}" for i in range(1, 6)])
    xte, yte = load_split(args.cifar_root, ["test_batch"])
    keep = np.concatenate(
        [np.flatnonzero(yte == c)[:HELDOUT_PER_CLASS] for c in range(10)]
    )
    xh, yh = xte[keep], yte[keep]

    joint = train(xtr, ytr, tuple(range(10)), SEED_JOINT, args.device)
    sel = np.isin(ytr, OLD)
    base = train(xtr[sel], ytr[sel], OLD, SEED_BASE, args.device)
    new = [c for c in range(10) if c not in OLD]
    base["fc2.weight"][new] = 0.0
    base["fc2.bias"][new] = 0.0

    ref, b = group_accuracy(joint, xh, yh), group_accuracy(base, xh, yh)
    print("joint", ref, "base", b)

    res = TASK / "environment" / "resources"
    M.save_weights(base, res / "base.safetensors")
    (TASK / "solution").mkdir(exist_ok=True)
    M.save_weights(joint, TASK / "solution" / "model.safetensors")
    np.savez_compressed(
        TASK / "tests" / "heldout.npz", images=xh, labels=yh.astype(np.uint8)
    )
    (TASK / "tests" / "reference.json").write_text(
        json.dumps({"old_classes": list(OLD), "reference": ref, "base": b}, indent=2)
        + "\n"
    )

    rng = np.random.default_rng(SEED_EXAMPLES)
    ex_dir = res / "examples"
    ex_dir.mkdir(exist_ok=True)
    picked = {}
    for c, name in enumerate(M.CLASSES):
        idx = rng.choice(np.flatnonzero(ytr == c), size=K, replace=False)
        picked[name] = [int(i) for i in idx]
        for n, i in enumerate(idx, 1):
            Image.fromarray(xtr[i]).save(ex_dir / f"{name}_{n}.png")
    (TASK / "scripts" / "manifest.json").write_text(
        json.dumps(
            {
                "old_classes": list(OLD),
                "k": K,
                "epochs": EPOCHS,
                "seeds": {
                    "base": SEED_BASE,
                    "joint": SEED_JOINT,
                    "examples": SEED_EXAMPLES,
                },
                "example_train_indices": picked,
                "heldout_per_class": HELDOUT_PER_CLASS,
                "accuracy": {"reference": ref, "base": b},
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()

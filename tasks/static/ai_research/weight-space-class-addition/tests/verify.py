"""Grade the submitted /app/model.safetensors on held-out photographs.

The submission is data only: one safetensors file holding the ten tensors of the fixed network
in model.py. Nothing the candidate wrote is executed. The file is rejected (reward 0) unless it
is a regular file of plausible size whose tensors have exactly the expected names, shapes and
dtype and are all finite.

Reward. With A_old and A_new the accuracies on held-out images of the original and the added
classes (predictions taken over all ten logits), R_old, R_new the accuracies of the reference
network trained on the full training split (reference.json), and C_g = 1 / |g| the accuracy that
always answering one class of the group gets (1/3 old, 1/7 new):

    part_g = clip((A_g - C_g) / (R_g - C_g), 0, 1)     for g in {old, new}
    reward = min(part_old, part_new)

The shipped base network scores 0 (it never beats C_new) and the reference scores 1.

usage: python verify.py                      real run (/app/model.safetensors, /logs/verifier)
       python verify.py FILE [--logs DIR]    author-side scoring of any weight file
"""

import argparse
import json
import math
import os
import stat
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import model as M

MAX_BYTES = 2_000_000
BATCH = 1000


def read_submission(path: Path) -> tuple[dict | None, str]:
    """Load and validate the weight file. Returns (weights, "") or (None, reason)."""
    try:
        st = os.lstat(path)
    except OSError:
        return None, "missing"
    if not stat.S_ISREG(st.st_mode):
        return None, "not a regular file"
    if st.st_size > MAX_BYTES:
        return None, f"file too large ({st.st_size} bytes)"
    try:
        from safetensors.torch import load

        weights = load(path.read_bytes())
    except Exception as exc:  # noqa: BLE001 - any parse failure is an invalid submission
        return None, f"unreadable safetensors: {type(exc).__name__}"
    return check_tensors(weights)


def check_tensors(weights: dict) -> tuple[dict | None, str]:
    import torch

    if set(weights) != set(M.SHAPES):
        return None, "tensor names do not match the network"
    for name, shape in M.SHAPES.items():
        t = weights[name]
        if tuple(t.shape) != shape:
            return None, f"{name}: shape {tuple(t.shape)}, expected {shape}"
        if t.dtype != torch.float32:
            return None, f"{name}: dtype {t.dtype}, expected float32"
        if not bool(torch.isfinite(t).all()):
            return None, f"{name}: non-finite values"
    return weights, ""


def group_accuracy(
    weights: dict, images: np.ndarray, labels: np.ndarray, old: list[int]
) -> dict[str, float]:
    pred = np.concatenate(
        [
            M.predict(weights, images[i : i + BATCH])
            for i in range(0, len(images), BATCH)
        ]
    )
    is_old = np.isin(labels, old)
    return {
        "old": float((pred[is_old] == labels[is_old]).mean()),
        "new": float((pred[~is_old] == labels[~is_old]).mean()),
    }


def reward_from(
    acc: dict[str, float], ref: dict[str, float], n_old: int
) -> tuple[float, dict[str, float]]:
    floor = {"old": 1.0 / n_old, "new": 1.0 / (len(M.CLASSES) - n_old)}
    parts = {
        g: min(1.0, max(0.0, (acc[g] - floor[g]) / (ref[g] - floor[g])))
        for g in ("old", "new")
    }
    return min(parts.values()), parts


def score_file(path: Path) -> dict:
    weights, reason = read_submission(path)
    if weights is None:
        return {"status": "invalid", "reason": reason, "reward": 0.0}
    ref = json.loads((HERE / "reference.json").read_text())
    data = np.load(HERE / "heldout.npz")
    acc = group_accuracy(
        weights, data["images"], data["labels"].astype(np.int64), ref["old_classes"]
    )
    reward, parts = reward_from(acc, ref["reference"], len(ref["old_classes"]))
    if not math.isfinite(reward):
        reward = 0.0
    return {
        "status": "scored",
        "accuracy": acc,
        "parts": parts,
        "reference": ref["reference"],
        "reward": reward,
    }


def write_result(logs: Path, result: dict) -> None:
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "details.json").write_text(json.dumps(result, indent=2) + "\n")
    (logs / "reward.json").write_text(
        json.dumps({"reward": round(float(result["reward"]), 6)}) + "\n"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?", default="/app/model.safetensors")
    ap.add_argument("--logs", default="/logs/verifier")
    args = ap.parse_args()
    logs = Path(args.logs)
    write_result(logs, {"status": "started", "reward": 0.0})
    result = score_file(Path(args.file))
    write_result(logs, result)
    print(json.dumps(result))
    print(f"reward {result['reward']:.6f}")


if __name__ == "__main__":
    main()

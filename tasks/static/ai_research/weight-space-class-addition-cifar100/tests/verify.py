"""Grade a submitted weight file on the CIFAR-100 test images.

/app/submission/model.pt is loaded into a fresh copy of the fixed network (model.py, strict state dict,
finite values) and tested on the 10,000 test images, argmax over all 100 logits. With A that accuracy,

    reward = clip((A - LOW) / (HIGH - LOW), 0, 1)

LOW is the accuracy of the starting weights left unchanged; HIGH is that of the same network trained on the
full training set of all 100 classes. Both are in reference.json.

A missing, oversized or invalid weight file scores 0. A fault of the grader (missing test data, unusable
reference, any unexpected exception) exits non-zero and leaves no reward file.

usage: python verify.py [WEIGHTS] [--logs DIR] [--reference PATH] [--private DIR]
"""

import argparse
import json
import os
import stat
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import model

MAX_BYTES = 60_000_000


class EvaluationError(RuntimeError):
    """The grader could not produce a trustworthy reward; no reward may be written."""


def read_reference(path: Path) -> dict:
    """Read the reward anchors.

    Args:
        path: reference.json with `status`, `low_accuracy` and `high_accuracy`.

    Returns:
        The parsed reference.

    Raises:
        EvaluationError: The file is missing or its anchors are unusable.
    """
    try:
        ref = json.loads(path.read_text())
        if ref.get("status") != "ready":
            raise ValueError(f"status is {ref.get('status')!r}")
        low, high = float(ref["low_accuracy"]), float(ref["high_accuracy"])
        if not 0.0 < low < high <= 1.0:
            raise ValueError("anchors unusable")
    except Exception as exc:
        raise EvaluationError(f"reference unusable: {exc!r}") from exc
    return ref


def score(accuracy: float, ref: dict) -> float:
    """Reward for a test accuracy."""
    low, high = float(ref["low_accuracy"]), float(ref["high_accuracy"])
    return min(1.0, max(0.0, (accuracy - low) / (high - low)))


def main() -> int:
    """Grade the submission; return 0 after writing a reward and 2 after a grader fault."""
    ap = argparse.ArgumentParser()
    ap.add_argument("weights", nargs="?", default="/app/submission/model.pt")
    ap.add_argument("--logs", default="/logs/verifier")
    ap.add_argument("--reference", default=str(HERE / "reference.json"))
    ap.add_argument("--private", default=str(HERE / "private"))
    args = ap.parse_args()
    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)
    for name in ("reward.json", "details.json", "error.txt"):
        (logs / name).unlink(missing_ok=True)
    try:
        ref = read_reference(Path(args.reference))
        try:
            test = np.load(Path(args.private) / "cifar100_test.npz")
            images, labels = test["images"], test["labels"]
            if len(labels) != 10000 or np.bincount(labels, minlength=100).tolist() != [100] * 100:
                raise ValueError("unexpected test data")
        except Exception as exc:
            raise EvaluationError(f"private data unusable: {exc!r}") from exc
        details: dict = {"low_accuracy": ref["low_accuracy"], "high_accuracy": ref["high_accuracy"]}
        submitted = Path(args.weights)
        try:
            st = os.lstat(submitted)
            regular = stat.S_ISREG(st.st_mode) and st.st_size <= MAX_BYTES
        except (FileNotFoundError, NotADirectoryError):
            regular = False
        net = model.load_weights(submitted) if regular else None
        if net is None:
            reason = "weights do not fit the network or are not finite" if regular else "no regular model.pt"
            details.update(status="invalid", reason=reason)
            reward = 0.0
        else:
            value = model.accuracy(net, images, labels)
            if not np.isfinite(value):
                raise EvaluationError("accuracy is not finite")
            classes = json.loads((HERE / "classes.json").read_text())
            per_class = {}
            for name in ("old_classes", "new_classes"):
                keep = np.isin(labels, classes[name])
                per_class[name.replace("classes", "accuracy")] = model.accuracy(net, images[keep], labels[keep])
            reward = score(value, ref)
            details.update(status="scored", accuracy=value, **per_class)
        details["reward"] = reward
    except Exception as exc:  # noqa: BLE001 - every grader fault is reported the same way
        (logs / "error.txt").write_text(f"{type(exc).__name__}: {exc}\n")
        print(f"evaluation error: {exc}", file=sys.stderr)
        return 2
    (logs / "details.json").write_text(json.dumps(details, indent=2) + "\n")
    (logs / "reward.json").write_text(json.dumps({"reward": reward}) + "\n")
    print(json.dumps(details))
    return 0


if __name__ == "__main__":
    sys.exit(main())

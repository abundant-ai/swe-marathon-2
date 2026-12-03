"""Verifier: ten weight files, one per increment, each scored on the CIFAR-100 test images of the classes
seen through its increment.

accuracy_k = accuracy of model_k.safetensors on the 100 x 10k test images of the first 10k classes of the
order in spec.json, the prediction being the argmax over the logits of those classes (ties to the lowest class
index). metric = mean of the ten accuracies; reward = clip((metric - BASELINE) / (TOP - BASELINE), 0, 1),
rounded to 9 decimals. The network is Net() of model.py in evaluation mode, float64, on CPU.

A missing or invalid file, or one whose outputs are not finite, is the writer's failure: accuracy 0 for that
increment, reason in reward-details.json. Missing or altered private data, or any other evaluator error,
raises before a reward is written, so the trial is unscored and can be rerun.
"""

import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, "/verifier")
from check_submission import check
from model import Net

SUBMISSION = Path("/app/submission")
SPEC = Path("/verifier/spec.json")
PRIVATE = Path("/verifier/private")
LOGS = Path("/logs/verifier")
TEST_SHA256 = "074df9cb9987e42ab27f10efbcaff22a3ac824894952dab171aa59810b37aef9"
BASELINE = 0.26
TOP = 0.79
BATCH = 500


def sha(path: Path) -> str:
    """Hex SHA-256 of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_test() -> tuple[torch.Tensor, np.ndarray]:
    """Read the private test set after checking it against the pinned hash.

    Returns:
        (images float64 in [0, 1], [10000, 3, 32, 32]; labels [10000]).

    Raises:
        RuntimeError: The file is missing, altered, or not 100 images of each of 100 classes.
    """
    path = PRIVATE / "cifar100_test.npz"
    if not path.is_file():
        raise RuntimeError("missing private test file: the verifier cannot grade (unscored)")
    if sha(path) != TEST_SHA256:
        raise RuntimeError("private test file differs from its pinned sha256 (unscored)")
    d = np.load(path)
    labels = d["labels"].astype(np.int64)
    if d["images"].shape != (10000, 3, 32, 32) or np.bincount(labels, minlength=100).tolist() != [100] * 100:
        raise RuntimeError("CIFAR-100 test set is not 10,000 images, 100 per class")
    return torch.from_numpy(d["images"]).double() / 255, labels


def evaluate(path: Path, images: torch.Tensor, labels: np.ndarray, seen: list[int]) -> dict:
    """Accuracy of one weight file on the test images of the seen classes.

    Args:
        path: A file that passed the schema check.
        images: All test images.
        labels: Their labels.
        seen: Class indices seen through this increment, ascending.

    Returns:
        {"accuracy", "correct", "images"}, or {"nonfinite": True} when a logit is not finite.
    """
    from safetensors.torch import load_file

    net = Net().double()
    net.load_state_dict({k: v.double() for k, v in load_file(str(path)).items()}, strict=True)
    net.eval()
    keep = np.flatnonzero(np.isin(labels, seen))
    index = torch.tensor(seen)
    correct = 0
    with torch.no_grad():
        for start in range(0, len(keep), BATCH):
            rows = keep[start : start + BATCH]
            logits = net(images[rows])[:, index]
            if not torch.isfinite(logits).all():
                return {"nonfinite": True}
            correct += int((index[logits.argmax(dim=1)].numpy() == labels[rows]).sum())
    return {"accuracy": correct / len(keep), "correct": correct, "images": len(keep)}


def main() -> None:
    """Score every increment's file and write reward.json and reward-details.json."""
    started = time.time()
    torch.set_num_threads(max(1, torch.get_num_threads()))
    images, labels = load_test()
    spec = json.loads(SPEC.read_text())
    rows = []
    for entry in spec["increments"]:
        k = entry["increment"]
        path = SUBMISSION / f"model_{k}.safetensors"
        row = {"increment": k, "classes": len(entry["seen_classes"]), "check": check(path, SPEC), "accuracy": 0.0}
        if not row["check"]["valid"]:
            row.update(status="submission_failed", reason="invalid_or_missing_file")
        else:
            result = evaluate(path, images, labels, entry["seen_classes"])
            if result.get("nonfinite"):
                row.update(status="submission_failed", reason="nonfinite_outputs")
            else:
                row.update(status="scored", sha256=sha(path), **result)
        rows.append(row)
    metric = round(sum(r["accuracy"] for r in rows) / len(rows), 9)
    score = round(min(1.0, max(0.0, (metric - BASELINE) / (TOP - BASELINE))), 9)
    status = "scored" if any(r["status"] == "scored" for r in rows) else "submission_failed"
    details = {
        "status": status,
        "metric": metric,
        "baseline": BASELINE,
        "top": TOP,
        "increments": rows,
        "verifier_seconds": time.time() - started,
    }
    LOGS.mkdir(parents=True, exist_ok=True)
    (LOGS / "reward-details.json").write_text(json.dumps(details, indent=1, sort_keys=True) + "\n")
    (LOGS / "reward.json").write_text(json.dumps({"reward": score}) + "\n")
    print(json.dumps({"reward": score, "status": status, "metric": metric}))


if __name__ == "__main__":
    main()

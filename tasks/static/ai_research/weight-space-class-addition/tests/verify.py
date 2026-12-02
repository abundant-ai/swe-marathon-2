"""Grade the submitted /app/model.safetensors on held-out photographs.

The submission is data only: one safetensors file holding the ten tensors of the fixed network
in model.py. Nothing the candidate wrote is executed.

Accuracy is measured the way a new device computes it: model.predict rounds every weight
tensor to three levels (model.deployed) before the forward pass. The submitted file may hold
any finite float32 values; only the rounded network is scored.

Checks, each reported separately in details.json:

    file_contract   the file is a regular safetensors file of plausible size whose tensors have
                    exactly the expected names, shapes and dtype and are all finite
    old_accuracy    A_old, accuracy on held-out images of the three original classes
    new_accuracy    A_new, accuracy on held-out images of the seven added classes

Predictions are the argmax over all ten logits of the rounded network. With FLOOR and TARGET the two accuracies in
reference.json (both are stated in the instruction):

    reward = clip((min(A_old, A_new) - FLOOR) / (TARGET - FLOOR), 0, 1)

A submission that fails file_contract (absent, not a regular file, over 2,000,000 bytes,
rejected by the safetensors parser, or wrong tensors) is a candidate defect and scores 0; the two accuracy
checks are then skipped and the denominator does not change. A failure of the grader itself
(missing held-out data, a storage error while reading the submission, a non-finite reward,
any unexpected exception) is an evaluation error:
the process exits non-zero and leaves no reward file.

usage: python verify.py                      real run (/app/model.safetensors, /logs/verifier)
       python verify.py FILE [--logs DIR]    author-side scoring of any weight file
"""

import argparse
import json
import math
import os
import stat
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np
import torch
from safetensors import SafetensorError
from safetensors.torch import load

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import model as M

MAX_BYTES = 2_000_000
BATCH = 1000

Weights = dict[str, torch.Tensor]


class EvaluationError(RuntimeError):
    """The grader could not produce a trustworthy reward; no reward may be written."""


@dataclass(frozen=True)
class VerificationContext:
    """Paths one grading run reads and writes.

    Attributes:
        submission: The candidate's weight file.
        heldout: npz with `images` (N, 32, 32, 3) uint8 and `labels` (N,) class indices.
        reference: JSON with `old_classes` (class indices), `floor_accuracy` and
            `target_accuracy`.
        logs: Directory that receives details.json and reward.json.
    """

    submission: Path
    heldout: Path
    reference: Path
    logs: Path


@dataclass(frozen=True)
class CheckResult:
    """Outcome of one requirement check, with the numbers that support it."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    measurements: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    """All check results of a run plus the metrics the reward is computed from."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


def check_tensors(weights: Weights) -> str:
    """Compare loaded tensors with the fixed network's contract.

    Called by read_submission after the file has parsed. Pure: reads the tensors only.

    Args:
        weights: Tensors by name, as loaded from the submitted file.

    Returns:
        An empty string when the names, shapes and dtype match M.SHAPES and every value is
        finite; otherwise a one-line reason naming the first problem found.
    """
    if set(weights) != set(M.SHAPES):
        return "tensor names do not match the network"
    for name, shape in M.SHAPES.items():
        t = weights[name]
        if tuple(t.shape) != shape:
            return f"{name}: shape {tuple(t.shape)}, expected {shape}"
        if t.dtype != torch.float32:
            return f"{name}: dtype {t.dtype}, expected float32"
        if not bool(torch.isfinite(t).all()):
            return f"{name}: non-finite values"
    return ""


def read_submission(path: Path) -> tuple[Weights | None, str]:
    """Load the submitted weight file as data and validate it.

    Called first by verify. Reads the file without following a final symlink and never
    executes its contents. Only defects of the submission itself are reported as invalid:
    an absent path, a non-regular file, a file over MAX_BYTES, bytes that safetensors rejects,
    or tensors that fail check_tensors.

    Args:
        path: Location of the submitted safetensors file.

    Returns:
        (weights, "") for a valid submission, or (None, reason) for an invalid one.

    Raises:
        EvaluationError: The file exists but the storage could not stat or read it. That is a
            fault of the grading environment, not of the submission.
    """
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None, "missing"
    except OSError as exc:
        raise EvaluationError(f"cannot stat the submission: {exc!r}") from exc
    if not stat.S_ISREG(st.st_mode):
        return None, "not a regular file"
    if st.st_size > MAX_BYTES:
        return None, f"file too large ({st.st_size} bytes)"
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise EvaluationError(f"cannot read the submission: {exc!r}") from exc
    try:
        weights = load(raw)
    except (SafetensorError, ValueError, KeyError, TypeError) as exc:
        return None, f"unreadable safetensors: {type(exc).__name__}"
    reason = check_tensors(weights)
    return (None, reason) if reason else (weights, "")


def group_accuracy(
    weights: Weights, images: np.ndarray, labels: np.ndarray, old: list[int]
) -> dict[str, float]:
    """Measure accuracy separately on the original and the added classes.

    Called by verify with the held-out set. Runs the fixed forward pass on CPU in batches.

    Args:
        weights: Validated tensors of the fixed network.
        images: uint8 RGB images, shape (N, 32, 32, 3).
        labels: True class index of each image, shape (N,).
        old: Class indices of the original group; every other class is in the added group.

    Returns:
        {"old": A_old, "new": A_new}, each the fraction of that group's images whose argmax
        over all ten logits equals the label.

    Raises:
        EvaluationError: One of the groups has no images, so its accuracy is undefined.
    """
    pred = np.concatenate(
        [
            M.predict(weights, images[i : i + BATCH])
            for i in range(0, len(images), BATCH)
        ]
    )
    is_old = np.isin(labels, old)
    if not is_old.any() or is_old.all():
        raise EvaluationError("held-out set lacks one of the two class groups")
    return {
        "old": float((pred[is_old] == labels[is_old]).mean()),
        "new": float((pred[~is_old] == labels[~is_old]).mean()),
    }


def reward_from(acc: Mapping[str, float], floor: float, target: float) -> float:
    """Turn the two group accuracies into the reward.

    Called by verify for a valid submission; pure.

    Args:
        acc: {"old": A_old, "new": A_new}, each in [0, 1].
        floor: Weaker-group accuracy at or below which the reward is 0.
        target: Weaker-group accuracy that earns full reward. Must exceed the floor.

    Returns:
        clip((min(A_old, A_new) - floor) / (target - floor), 0, 1).

    Raises:
        EvaluationError: The floor and target are not finite and ordered, or the result is
            not finite.
    """
    if not (math.isfinite(floor) and math.isfinite(target) and 0.0 <= floor < target):
        raise EvaluationError(f"floor {floor!r} and target {target!r} are not usable")
    reward = (min(acc["old"], acc["new"]) - floor) / (target - floor)
    if not math.isfinite(reward):
        raise EvaluationError(f"non-finite reward from accuracies {dict(acc)!r}")
    return min(1.0, max(0.0, reward))


def verify(context: VerificationContext) -> VerificationResult:
    """Run the three requirement checks and compute the reward metrics.

    Called by main. Reads the submission, the held-out set and the reference; writes nothing.

    Args:
        context: Paths of the submission and the private grading inputs.

    Returns:
        The check results and metrics. `metrics["reward"]` is always present; the accuracy
        metrics are present only when the file contract passed. `passed` is true when the file
        contract holds and both groups reach the target accuracy.

    Raises:
        EvaluationError: The grading inputs are unusable or the reward is not finite.
    """
    try:
        ref = json.loads(context.reference.read_text())
        old = [int(c) for c in ref["old_classes"]]
        floor = float(ref["floor_accuracy"])
        target = float(ref["target_accuracy"])
        data = np.load(context.heldout)
        images, labels = data["images"], data["labels"].astype(np.int64)
    except Exception as exc:
        raise EvaluationError(f"grading inputs unusable: {exc!r}") from exc

    weights, reason = read_submission(context.submission)
    if weights is None:
        skipped = "skipped: the weight file is not valid"
        return VerificationResult(
            passed=False,
            checks=(
                CheckResult("file_contract", "failed", reason),
                CheckResult("old_accuracy", "skipped", skipped),
                CheckResult("new_accuracy", "skipped", skipped),
            ),
            metrics={"reward": 0.0},
        )

    acc = group_accuracy(weights, images, labels, old)
    reward = reward_from(acc, floor, target)
    checks = [CheckResult("file_contract", "passed", "valid weight file")]
    for group in ("old", "new"):
        ok = acc[group] >= target
        checks.append(
            CheckResult(
                f"{group}_accuracy",
                "passed" if ok else "failed",
                f"{acc[group]:.4f} against target {target:.4f}",
                {"accuracy": acc[group], "target": target, "floor": floor},
            )
        )
    return VerificationResult(
        passed=all(c.status == "passed" for c in checks),
        checks=tuple(checks),
        metrics={
            "reward": reward,
            "accuracy_old": acc["old"],
            "accuracy_new": acc["new"],
            "floor_accuracy": floor,
            "target_accuracy": target,
        },
    )


def clear_results(logs: Path) -> None:
    """Remove result files left by an earlier run so a failed run leaves no stale reward.

    Called by main before grading starts.

    Args:
        logs: Directory that holds details.json, reward.json and error.txt; created if
            absent.
    """
    logs.mkdir(parents=True, exist_ok=True)
    for name in ("reward.json", "details.json", "error.txt"):
        (logs / name).unlink(missing_ok=True)


def write_result(logs: Path, result: VerificationResult) -> None:
    """Write details.json and then reward.json for a completed grading run.

    Called by main only after verify returned, so a reward file always reflects a finished
    evaluation.

    Args:
        logs: Existing directory for the two files.
        result: The completed verification result.
    """
    (logs / "details.json").write_text(json.dumps(asdict(result), indent=2) + "\n")
    reward = float(result.metrics["reward"])
    (logs / "reward.json").write_text(json.dumps({"reward": reward}) + "\n")


def main() -> int:
    """Command-line entry point used by test.sh and by author-side scoring.

    Returns:
        0 after a reward was written (including reward 0 for an invalid submission); 2 after an
        evaluation error, in which case no reward file exists.
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?", default="/app/model.safetensors")
    ap.add_argument("--logs", default="/logs/verifier")
    args = ap.parse_args()
    logs = Path(args.logs)
    context = VerificationContext(
        submission=Path(args.file),
        heldout=HERE / "heldout.npz",
        reference=HERE / "reference.json",
        logs=logs,
    )
    clear_results(logs)
    try:
        result = verify(context)
    except Exception as exc:  # noqa: BLE001 - everything unexpected is an evaluation error
        (logs / "error.txt").write_text(f"{type(exc).__name__}: {exc}\n")
        print(f"evaluation error: {exc}", file=sys.stderr)
        return 2
    write_result(logs, result)
    print(json.dumps(asdict(result)))
    print(f"reward {result.metrics['reward']:.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

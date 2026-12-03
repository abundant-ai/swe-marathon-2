"""Grade a submitted editor by running it through the protocol on an instance it has not seen.

The editor in /app/submission/editor.py is run through the ten increments of /opt/protocol/protocol.py on the
private instance: another class order and the start checkpoint trained on its first 50 classes. Every
increment runs in its own process, as an unprivileged user, with only the images of its five new classes and
the calibration images, under the protocol's time and state limits. The weights each increment saves are
loaded into a fresh copy of the fixed network by this (root) process and tested on the held-out test images
of the classes seen so far (100 per class).

reference.json holds the two anchors of the reward for the private instance. With A the test accuracy over
all 100 classes after the last increment,

    reward = clip((A - LOW) / (HIGH - LOW), 0, 1)

LOW is the accuracy of the start checkpoint left unchanged; HIGH is that of the network trained on all 100
classes at once.

An increment that fails, runs out of time, overfills its state directory or leaves weights that do not fit
the network counts as accuracy 0, and so do the later increments. A missing or oversized editor file scores
0. A fault of the grader (missing private data, unusable reference, any unexpected exception) exits non-zero
and leaves no reward file.

usage: python verify.py [EDITOR] [--logs DIR] [--last K] [--reference PATH] [--private DIR] [--work DIR]
"""

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PROTOCOL_DIR = Path(os.environ.get("CLASS_ADDITION_PROTOCOL_DIR", "/opt/protocol"))
sys.path.insert(0, str(PROTOCOL_DIR))
import protocol

MAX_EDITOR_BYTES = 200_000
UNPRIVILEGED_UID = 65534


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


def hand_over(path: Path) -> None:
    """Give a run directory to the unprivileged user."""
    if os.geteuid() == 0:
        shutil.chown(path, UNPRIVILEGED_UID, UNPRIVILEGED_UID)


def clear_leftovers() -> None:
    """End every process of the unprivileged user and delete its files in the shared temporary directories,
    so that nothing but the state directory carries over to the next increment."""
    if os.geteuid() != 0:
        return
    subprocess.run(["pkill", "-KILL", "-u", str(UNPRIVILEGED_UID)], check=False)
    for shared in ("/tmp", "/var/tmp", "/dev/shm"):
        subprocess.run(
            ["find", shared, "-xdev", "-mindepth", "1", "-user", str(UNPRIVILEGED_UID), "-delete"],
            check=False,
            capture_output=True,
        )


def score(accuracy: float, ref: dict) -> float:
    """Reward for a final test accuracy."""
    low, high = float(ref["low_accuracy"]), float(ref["high_accuracy"])
    return min(1.0, max(0.0, (accuracy - low) / (high - low)))


def main() -> int:
    """Grade the submission; return 0 after writing a reward and 2 after a grader fault."""
    ap = argparse.ArgumentParser()
    ap.add_argument("editor", nargs="?", default="/app/submission/editor.py")
    ap.add_argument("--logs", default="/logs/verifier")
    ap.add_argument("--last", type=int, default=protocol.INCREMENTS)
    ap.add_argument("--reference", default=str(HERE / "reference.json"))
    ap.add_argument("--private", default=str(HERE / "private"))
    ap.add_argument("--work", default="/var/lib/class_addition_grading")
    args = ap.parse_args()
    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)
    for name in ("reward.json", "details.json", "error.txt"):
        (logs / name).unlink(missing_ok=True)
    try:
        private = Path(args.private)
        ref = read_reference(Path(args.reference))
        try:
            train = dict(np.load(private / "cifar100_train.npz"))
            test = dict(np.load(private / "cifar100_test.npz"))
            order = json.loads((private / "instance.json").read_text())["class_order"]
            if len(train["labels"]) != 50000 or len(test["labels"]) != 10000 or sorted(order) != list(range(100)):
                raise ValueError("unexpected data")
            if protocol.load_weights(private / "start.pt") is None:
                raise ValueError("start checkpoint does not fit the network")
        except Exception as exc:
            raise EvaluationError(f"private data unusable: {exc!r}") from exc
        submitted = Path(args.editor)
        details: dict = {"low_accuracy": ref["low_accuracy"], "high_accuracy": ref["high_accuracy"]}
        try:
            st = os.lstat(submitted)
            valid = stat.S_ISREG(st.st_mode) and st.st_size <= MAX_EDITOR_BYTES
        except (FileNotFoundError, NotADirectoryError):
            valid = False
        if not valid:
            details.update(status="invalid", reason=f"no regular editor.py of at most {MAX_EDITOR_BYTES} bytes")
            reward = 0.0
        else:
            work = Path(args.work)
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True)
            work.chmod(0o755)
            private_copy = work / "editor.py"
            shutil.copyfile(submitted, private_copy)
            private_copy.chmod(0o644)

            def evaluate(net: protocol.Net, k: int) -> float:
                classes = protocol.seen_classes(order, k)
                keep = np.isin(test["labels"], classes)
                value = protocol.accuracy(net, test["images"][keep], test["labels"][keep], classes)
                return value if np.isfinite(value) else 0.0

            run = protocol.run_stream(
                private_copy,
                train,
                order,
                private / "start.pt",
                work / "run",
                evaluate,
                args.last,
                uid=UNPRIVILEGED_UID if os.geteuid() == 0 else None,
                own=hand_over,
                after=clear_leftovers,
            )
            final = run["accuracy"][-1]
            reward = score(final, ref) if args.last == protocol.INCREMENTS else 0.0
            details.update(status="scored", final_accuracy=final, **run)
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

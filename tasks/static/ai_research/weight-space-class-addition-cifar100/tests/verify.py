"""Grade a submitted learner by running it through the protocol on a class order it has not seen.

The learner in /app/submission/learner.py is run through the twenty increments of /opt/protocol/protocol.py
at the full number of epochs for the grading seed. Every increment runs in its own process, as an
unprivileged user, with a training file that holds only the classes available at that increment and a time
limit. The weights each increment saves are then loaded into a fresh copy of the fixed network by this (root)
process and tested on the held-out test images of the available classes (100 per class).

reference.json holds, for the grading seed, the test accuracy S_k of the network trained from scratch at
every increment, and the two anchors of the reward. With A_k the learner's test accuracy after increment k,

    metric = mean over the scored increments of 100 * (A_k - S_k)      (percentage points)
    reward = clip((metric - LOW) / (HIGH - LOW), 0, 1)

where LOW and HIGH are the two anchors in reference.json (LOW 0 is the from-scratch level).

An increment that fails, runs out of time or leaves weights that do not fit the network counts as accuracy
0, and so do the later increments. A missing or oversized learner file scores 0. A fault of the grader
(missing private data, missing or unusable reference, any unexpected exception) exits non-zero and leaves no
reward file.

usage: python verify.py [LEARNER] [--logs DIR] [--epochs N] [--last K] [--reference PATH]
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
import torch

HERE = Path(__file__).resolve().parent
PROTOCOL_DIR = Path(os.environ.get("PLASTICITY_PROTOCOL_DIR", "/opt/protocol"))
sys.path.insert(0, str(PROTOCOL_DIR))
import protocol

MAX_LEARNER_BYTES = 1_000_000
UNPRIVILEGED_UID = 65534


class EvaluationError(RuntimeError):
    """The grader could not produce a trustworthy reward; no reward may be written."""


def increment_timeout(increment: int) -> int:
    """Seconds an increment may take: 300 plus 100 per increment index (the data grows with it)."""
    return 300 + 100 * increment


def read_reference(path: Path, epochs: int, last: int) -> dict:
    """Read the from-scratch accuracies and the reward anchors.

    Args:
        path: reference.json with `epochs`, `seed`, `scratch` (one test accuracy per increment),
            `first_scored_increment`, `low_points` and `high_points`.
        epochs: Epochs per increment being graded; must equal the file's.
        last: Number of increments being graded.

    Returns:
        The parsed reference.

    Raises:
        EvaluationError: The file is missing, was built for other settings, or its anchors are unusable.
    """
    try:
        ref = json.loads(path.read_text())
        if ref.get("status") != "ready":
            raise ValueError(f"status is {ref.get('status')!r}")
        if ref["epochs"] != epochs:
            raise ValueError(f"reference built for {ref['epochs']} epochs, grading {epochs}")
        scratch = [float(v) for v in ref["scratch"]]
        if len(scratch) < last or not all(0.0 < v <= 1.0 for v in scratch):
            raise ValueError("scratch accuracies missing or out of range")
        first = int(ref["first_scored_increment"])
        low, high = float(ref["low_points"]), float(ref["high_points"])
        if not (1 <= first <= last and np.isfinite(low) and np.isfinite(high) and high > low):
            raise ValueError("anchors unusable")
        int(ref["seed"])
    except Exception as exc:
        raise EvaluationError(f"reference unusable: {exc!r}") from exc
    return ref


def increment_file(train: dict, classes: np.ndarray, path: Path) -> None:
    """Write the training file of one increment: only the classes available at it."""
    keep = np.isin(train["labels"], classes)
    np.savez(path, images=train["images"][keep], labels=train["labels"][keep])
    path.chmod(0o644)


def demote() -> None:
    """Drop root in the child process that runs the submitted learner."""
    os.setgroups([])
    os.setgid(UNPRIVILEGED_UID)
    os.setuid(UNPRIVILEGED_UID)


def test_accuracy(weights: Path, test: dict, classes: np.ndarray, device: str) -> float:
    """Load saved weights into a fresh network and test them on the available classes.

    Returns 0.0 when the file is absent, does not fit the fixed network or gives a non-finite result.
    """
    try:
        state = torch.load(weights, map_location=device, weights_only=True)
        net = protocol.Net().to(device)
        net.load_state_dict(state, strict=True)
    except Exception:  # noqa: BLE001 - any unloadable file is a failed increment
        return 0.0
    keep = np.isin(test["labels"], classes)
    x = protocol.normalise(test["images"][keep], device)
    y = torch.from_numpy(test["labels"][keep]).to(device).long()
    mask = torch.full((protocol.CLASSES,), -1e9, device=device)
    mask[torch.from_numpy(classes).to(device)] = 0.0
    value = protocol.accuracy(net, x, y, mask)
    return value if np.isfinite(value) else 0.0


def run_protocol(learner: Path, seed: int, epochs: int, last: int, train: dict, test: dict, work: Path) -> dict:
    """Run the increments in separate unprivileged processes and test each result.

    Args:
        learner: A private copy of the submitted file.
        seed: Class order, validation split and random streams.
        epochs: Epochs per increment.
        last: Number of increments to run.
        train: Training arrays (`images`, `labels`).
        test: Test arrays.
        work: Scratch directory, handed to the unprivileged user.

    Returns:
        {"accuracy": [test accuracy per increment], "seconds": [...], "notes": [one line per failure]}.
    """
    device = "cuda" if torch.cuda.is_available() else "cpu"
    order = protocol.class_order(seed)
    out = work / "run"
    out.mkdir(parents=True)
    if os.geteuid() == 0:
        shutil.chown(work, UNPRIVILEGED_UID, UNPRIVILEGED_UID)
        shutil.chown(out, UNPRIVILEGED_UID, UNPRIVILEGED_UID)
    accuracies, seconds, notes, alive = [], [], [], True
    for k in range(1, last + 1):
        classes = order[: protocol.CLASSES_PER_INCREMENT * k]
        if alive:
            data = work / f"train_{k}.npz"
            increment_file(train, classes, data)
            cmd = [sys.executable, str(PROTOCOL_DIR / "protocol.py"), str(learner), str(seed), str(out)]
            cmd += ["--epochs", str(epochs), "--data", str(data), "--increment", str(k)]
            limit = increment_timeout(k)
            try:
                done = subprocess.run(
                    cmd,
                    preexec_fn=demote if os.geteuid() == 0 else None,
                    cwd=str(work),
                    env={"PATH": os.environ.get("PATH", ""), "HOME": str(work)},
                    capture_output=True,
                    text=True,
                    timeout=limit,
                    check=False,
                )
                if done.returncode != 0:
                    alive = False
                    notes.append(f"increment {k}: exit {done.returncode}: {done.stderr[-300:]}")
            except subprocess.TimeoutExpired:
                alive = False
                notes.append(f"increment {k}: exceeded {limit} s")
            data.unlink(missing_ok=True)
        row = out / f"increment_{k}.json"
        try:
            seconds.append(float(json.loads(row.read_text())["seconds"]) if alive else None)
        except Exception:  # noqa: BLE001 - the timing row is informational
            seconds.append(None)
        accuracies.append(test_accuracy(out / f"increment_{k}.pt", test, classes, device) if alive else 0.0)
    return {"accuracy": accuracies, "seconds": seconds, "notes": notes}


def score(accuracy: list[float], ref: dict) -> tuple[float, float]:
    """(metric in percentage points, reward) for per-increment test accuracies."""
    first = int(ref["first_scored_increment"])
    gaps = [100.0 * (a - s) for a, s in zip(accuracy, ref["scratch"], strict=False)][first - 1 :]
    metric = float(np.mean(gaps))
    low, high = float(ref["low_points"]), float(ref["high_points"])
    return metric, min(1.0, max(0.0, (metric - low) / (high - low)))


def main() -> int:
    """Grade the submission; return 0 after writing a reward and 2 after a grader fault."""
    ap = argparse.ArgumentParser()
    ap.add_argument("learner", nargs="?", default="/app/submission/learner.py")
    ap.add_argument("--logs", default="/logs/verifier")
    ap.add_argument("--epochs", type=int, default=protocol.EPOCHS)
    ap.add_argument("--last", type=int, default=protocol.INCREMENTS)
    ap.add_argument("--reference", default=str(HERE / "reference.json"))
    ap.add_argument("--private", default=str(HERE / "private"))
    ap.add_argument("--work", default="/tmp/plasticity_grading")
    args = ap.parse_args()
    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)
    for name in ("reward.json", "details.json", "error.txt"):
        (logs / name).unlink(missing_ok=True)
    try:
        private = Path(args.private)
        ref = read_reference(Path(args.reference), args.epochs, args.last)
        try:
            train = dict(np.load(private / "cifar100_train.npz"))
            test = dict(np.load(private / "cifar100_test.npz"))
            if len(train["labels"]) != 50000 or len(test["labels"]) != 10000:
                raise ValueError("unexpected number of images")
        except Exception as exc:
            raise EvaluationError(f"private data unusable: {exc!r}") from exc
        submitted = Path(args.learner)
        details: dict = {"low_points": ref["low_points"], "high_points": ref["high_points"]}
        try:
            st = os.lstat(submitted)
            valid = stat.S_ISREG(st.st_mode) and st.st_size <= MAX_LEARNER_BYTES
        except (FileNotFoundError, NotADirectoryError):
            valid = False
        if not valid:
            details.update(status="invalid", reason="no regular learner.py of at most 1 MB")
            reward = 0.0
        else:
            work = Path(args.work)
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True)
            work.chmod(0o755)
            private_copy = work / "learner.py"
            shutil.copyfile(submitted, private_copy)
            private_copy.chmod(0o644)
            run = run_protocol(private_copy, int(ref["seed"]), args.epochs, args.last, train, test, work)
            metric, reward = score(run["accuracy"], ref)
            details.update(status="scored", metric_points=metric, scratch=ref["scratch"][: args.last], **run)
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

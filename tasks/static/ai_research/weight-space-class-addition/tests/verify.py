"""Grade a submitted learner by running it through the protocol on unseen class orders.

For each seed in SEEDS the learner in /app/submission/learner.py is run through the five
increments of /opt/protocol/protocol.py at the full number of epochs. Every increment runs in
its own process, as an unprivileged user, with a training file that holds only the classes
available at that increment and a time limit. The weights each increment saves are then loaded
into a fresh copy of the fixed network by this (root) process and tested on the held-out test
images of the available classes.

With A the learner's test accuracy averaged over seeds and increments, and S and C the same
averages for the scratch reference (the base learner on a network re-initialised at every
increment) and for continual backpropagation, both read from reference.json:

    reward = clip((A - S) / (C - S), 0, 1)

An increment that fails, runs out of time or leaves weights that do not fit the network counts
as accuracy 0, and so do the later increments of that seed. A missing or oversized learner
file scores 0. A fault of the grader (missing private data, missing or unusable reference,
any unexpected exception) exits non-zero and leaves no reward file.

usage: python verify.py [LEARNER] [--logs DIR] [--epochs N] [--seeds 101,102]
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
PROTOCOL_DIR = Path(os.environ.get("WSCA_PROTOCOL_DIR", "/opt/protocol"))
sys.path.insert(0, str(PROTOCOL_DIR))
import protocol

SEEDS = (101, 102, 103)
MAX_LEARNER_BYTES = 1_000_000
INCREMENT_TIMEOUT_SEC = 1500
UNPRIVILEGED_UID = 65534


class EvaluationError(RuntimeError):
    """The grader could not produce a trustworthy reward; no reward may be written."""


def read_reference(
    path: Path, seeds: tuple[int, ...], epochs: int
) -> tuple[float, float]:
    """Read the two anchors of the scale for the seeds and epochs being graded.

    Args:
        path: reference.json with `epochs`, and per-seed lists of five test accuracies under
            `scratch` and `continual_backprop`.
        seeds: Seeds being graded; every one must be in the file.
        epochs: Epochs per increment being graded; must equal the file's.

    Returns:
        (S, C): mean test accuracy over seeds and increments of the two references.

    Raises:
        EvaluationError: The file is missing, was built for other settings, or does not put
            continual backpropagation above scratch.
    """
    try:
        ref = json.loads(path.read_text())
        if ref["epochs"] != epochs:
            raise ValueError(
                f"reference built for {ref['epochs']} epochs, grading {epochs}"
            )
        scratch = float(np.mean([ref["scratch"][str(s)] for s in seeds]))
        cbp = float(np.mean([ref["continual_backprop"][str(s)] for s in seeds]))
    except Exception as exc:
        raise EvaluationError(f"reference anchors unusable: {exc!r}") from exc
    if not cbp > scratch:
        raise EvaluationError(
            f"continual backpropagation ({cbp}) is not above scratch ({scratch})"
        )
    return scratch, cbp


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

    Returns 0.0 when the file is absent or does not fit the fixed network.
    """
    try:
        state = torch.load(weights, map_location=device, weights_only=True)
        net = protocol.Net().to(device)
        net.load_state_dict(state, strict=True)
    except Exception:  # noqa: BLE001 - any unloadable file is a failed increment
        return 0.0
    keep = np.isin(test["labels"], classes)
    x = (
        torch.from_numpy(test["images"][keep]).to(device).permute(0, 3, 1, 2).float()
        / 255
    )
    mean = torch.tensor(protocol.MEAN, device=device).view(1, 3, 1, 1)
    std = torch.tensor(protocol.STD, device=device).view(1, 3, 1, 1)
    y = torch.from_numpy(test["labels"][keep]).to(device).long()
    mask = torch.full((10,), -1e9, device=device)
    mask[torch.from_numpy(classes).to(device)] = 0.0
    value = protocol.accuracy(net.eval(), (x - mean) / std, y, mask)
    return value if np.isfinite(value) else 0.0


def run_seed(
    learner: Path, seed: int, epochs: int, train: dict, test: dict, work: Path
) -> dict:
    """Run one seed's five increments in separate unprivileged processes and test each result.

    Args:
        learner: A private copy of the submitted file.
        seed: Class order, validation split and random streams.
        epochs: Epochs per increment.
        train: Training arrays (`images`, `labels`).
        test: Test arrays.
        work: Scratch directory for this seed, owned by the unprivileged user.

    Returns:
        {"accuracy": [five test accuracies], "notes": [one line per failed increment]}.
    """
    device = "cuda" if torch.cuda.is_available() else "cpu"
    order = protocol.class_order(seed)
    out = work / "run"
    out.mkdir(parents=True)
    shutil.chown(work, UNPRIVILEGED_UID, UNPRIVILEGED_UID)
    shutil.chown(out, UNPRIVILEGED_UID, UNPRIVILEGED_UID)
    accuracies, notes, alive = [], [], True
    for k in range(1, protocol.INCREMENTS + 1):
        classes = order[: protocol.CLASSES_PER_INCREMENT * k]
        if alive:
            data = work / f"train_{k}.npz"
            increment_file(train, classes, data)
            cmd = [
                sys.executable,
                str(PROTOCOL_DIR / "protocol.py"),
                str(learner),
                str(seed),
                str(out),
                "--epochs",
                str(epochs),
                "--data",
                str(data),
                "--increment",
                str(k),
            ]
            try:
                done = subprocess.run(
                    cmd,
                    preexec_fn=demote if os.geteuid() == 0 else None,
                    cwd=str(work),
                    env={"PATH": os.environ.get("PATH", ""), "HOME": str(work)},
                    capture_output=True,
                    text=True,
                    timeout=INCREMENT_TIMEOUT_SEC,
                    check=False,
                )
                if done.returncode != 0:
                    alive = False
                    notes.append(
                        f"increment {k}: exit {done.returncode}: {done.stderr[-300:]}"
                    )
            except subprocess.TimeoutExpired:
                alive = False
                notes.append(f"increment {k}: exceeded {INCREMENT_TIMEOUT_SEC} s")
            data.unlink(missing_ok=True)
        weights = out / f"increment_{k}.pt"
        accuracies.append(
            test_accuracy(weights, test, classes, device) if alive else 0.0
        )
    return {"accuracy": accuracies, "notes": notes}


def reward_from(mean_accuracy: float, scratch: float, cbp: float) -> float:
    """clip((A - S) / (C - S), 0, 1); the caller has checked that C > S."""
    return min(1.0, max(0.0, (mean_accuracy - scratch) / (cbp - scratch)))


def main() -> int:
    """Grade the submission; return 0 after writing a reward and 2 after a grader fault."""
    ap = argparse.ArgumentParser()
    ap.add_argument("learner", nargs="?", default="/app/submission/learner.py")
    ap.add_argument("--logs", default="/logs/verifier")
    ap.add_argument("--epochs", type=int, default=protocol.EPOCHS)
    ap.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    ap.add_argument("--private", default=str(HERE / "private"))
    ap.add_argument("--work", default="/tmp/wsca_grading")
    args = ap.parse_args()
    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)
    for name in ("reward.json", "details.json", "error.txt"):
        (logs / name).unlink(missing_ok=True)
    seeds = tuple(int(s) for s in args.seeds.split(","))
    try:
        private = Path(args.private)
        scratch, cbp = read_reference(HERE / "reference.json", seeds, args.epochs)
        try:
            train = dict(np.load(private / "cifar10_train.npz"))
            test = dict(np.load(private / "cifar10_test.npz"))
        except Exception as exc:
            raise EvaluationError(f"private data unusable: {exc!r}") from exc
        submitted = Path(args.learner)
        details: dict = {"scratch": scratch, "continual_backprop": cbp, "seeds": {}}
        try:
            st = os.lstat(submitted)
            valid = stat.S_ISREG(st.st_mode) and st.st_size <= MAX_LEARNER_BYTES
        except (FileNotFoundError, NotADirectoryError):
            valid = False
        if not valid:
            details.update(
                status="invalid", reason="no regular learner.py of at most 1 MB"
            )
            reward = 0.0
        else:
            work = Path(args.work)
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True)
            work.chmod(0o755)
            private_copy = work / "learner.py"
            shutil.copyfile(submitted, private_copy)
            private_copy.chmod(0o644)
            for seed in seeds:
                seed_dir = work / f"seed_{seed}"
                seed_dir.mkdir()
                details["seeds"][str(seed)] = run_seed(
                    private_copy, seed, args.epochs, train, test, seed_dir
                )
            mean_accuracy = float(
                np.mean([r["accuracy"] for r in details["seeds"].values()])
            )
            reward = reward_from(mean_accuracy, scratch, cbp)
            details.update(status="scored", mean_accuracy=mean_accuracy)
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

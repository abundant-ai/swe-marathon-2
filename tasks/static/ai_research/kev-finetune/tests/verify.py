"""Stage /app/model, score it and the released Kev-0.8B with Kev's benchmark as an unprivileged uid, and write the reward:
clip((S - S_released) / (TARGET - S_released), 0, 1), S = mean accuracy over transfer-v4 test and decision-v7 test."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

APP_MODEL = Path("/app/model")
TARGET = 1.0
GRADED = ("transfer_test", "decision_test")
TESTS = Path("/tests")
WORK = Path("/var/lib/kev-verifier")
LOGS = Path("/logs/verifier")
VENV_PYTHON = "/opt/kev/.venv/bin/python"
GRADER_UID = 10021

CHECKPOINT_FILES = {
    "adapter_config.json": 1 << 20,
    "adapter_model.safetensors": 4 << 30,
    "head.pt": 256 << 20,
}
GRADER_TIMEOUT_SEC = 5400


class CandidateError(Exception):
    """The delivered checkpoint cannot earn credit; the message says why."""


def copy_regular_file(src: Path, dst: Path, limit: int) -> None:
    try:
        before = os.lstat(src)
    except FileNotFoundError:
        raise CandidateError(f"{src} is missing") from None
    if not stat.S_ISREG(before.st_mode):
        raise CandidateError(f"{src} is not a regular file")
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            before.st_dev,
            before.st_ino,
        ):
            raise CandidateError(f"{src} changed while it was opened")
        if opened.st_size > limit:
            raise CandidateError(
                f"{src} is {opened.st_size} bytes, over the {limit}-byte limit"
            )
        with os.fdopen(fd, "rb", closefd=False) as reader, open(dst, "xb") as writer:
            copied = 0
            while chunk := reader.read(1 << 20):
                copied += len(chunk)
                if copied > limit:
                    raise CandidateError(f"{src} grew past the {limit}-byte limit")
                writer.write(chunk)
    finally:
        os.close(fd)


def stage_checkpoint(dst: Path) -> None:
    try:
        info = os.lstat(APP_MODEL)
    except FileNotFoundError:
        raise CandidateError("/app/model does not exist") from None
    if not stat.S_ISDIR(info.st_mode):
        raise CandidateError("/app/model is not a directory")
    dst.mkdir(parents=True)
    for name, limit in CHECKPOINT_FILES.items():
        copy_regular_file(APP_MODEL / name, dst / name, limit)


def improvement(suites: dict) -> dict:
    score = sum(suites[n]["acc"] for n in GRADED) / len(GRADED)
    released = sum(suites[f"released_{n}"]["acc"] for n in GRADED) / len(GRADED)
    if (
        released >= TARGET
    ):  # nothing left to improve; Kev-0.8B is far below this on both suites
        raise ValueError(
            f"released accuracy {released} leaves no room below the target"
        )
    reward = min(1.0, max(0.0, (score - released) / (TARGET - released)))
    return {"score": score, "released": released, "target": TARGET, "reward": reward}


def read_report(path: Path) -> dict:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise CandidateError(f"{path.name} was not written") from None
    if not stat.S_ISREG(info.st_mode) or info.st_size > (64 << 20):
        raise CandidateError(f"{path.name} is not a usable report")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        return json.loads(handle.read())


def run_grader(model: Path, out: Path) -> subprocess.CompletedProcess:
    env = {
        "PATH": "/opt/kev/.venv/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(out / "home"),
        "HF_HOME": "/opt/hf",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }

    def drop() -> None:
        os.setgroups([])
        os.setgid(GRADER_UID)
        os.setuid(GRADER_UID)

    return subprocess.run(
        [VENV_PYTHON, "-I", str(TESTS / "grader.py"), str(model), str(out)],
        cwd="/opt/kev",
        env=env,
        preexec_fn=drop,
        check=False,
        capture_output=True,
        text=True,
        timeout=GRADER_TIMEOUT_SEC,
    )


def summary(report: dict) -> dict:
    """Validate and extract clean benchmark metrics from a `kev.benchmark` report."""
    clean = report["clean"]
    if not isinstance(clean, dict):
        raise TypeError(f"benchmark report has non-dict clean={clean!r}")
    n, acc = clean["n"], clean["acc"]
    if (
        type(n) is not int
        or n <= 0
        or type(acc) not in (int, float)
        or not 0.0 <= acc <= 1.0
    ):
        raise ValueError(f"benchmark report has n={n!r}, acc={acc!r}")
    return {
        "n": clean["n"],
        "acc": clean["acc"],
        "brier": clean["brier"],
        "ece": clean["ece"],
        "by_task": {
            task: {"n": v["n"], "acc": v["acc"]}
            for task, v in report.get("tasks", {}).items()
        },
    }


def write_reward(reward: float, metrics: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    (LOGS / "metrics.json").write_text(json.dumps(metrics, indent=1))
    (LOGS / "reward.txt").write_text(f"{reward:.6f}\n")
    print(
        json.dumps(
            {"reward": reward, **{k: v for k, v in metrics.items() if k != "suites"}},
            indent=1,
        )
    )


def _lock_verifier_boundaries() -> None:
    """Lock down /logs/verifier and /app before staging or running UID 10021.

    Harbor prepares `/logs/verifier` and `/app` as world-writable/readable
    (`0777`). Tightening them to `0700` owned by root and clearing any stray
    verifier output files prevents UID 10021 from reading unstaged candidate
    files or planting a reward file or symlink.
    """
    if LOGS.is_symlink():
        LOGS.unlink()
    LOGS.mkdir(parents=True, exist_ok=True)
    os.chown(LOGS, 0, 0)
    os.chmod(LOGS, 0o700)
    for name in ("reward.json", "reward.txt", "metrics.json", "grader.log"):
        (LOGS / name).unlink(missing_ok=True)
    if APP_MODEL.parent == Path("/app") and APP_MODEL.parent.exists():
        os.chown(APP_MODEL.parent, 0, 0)
        os.chmod(APP_MODEL.parent, 0o700)


def main() -> int:
    started = time.time()
    check = subprocess.run(
        [
            VENV_PYTHON,
            "-I",
            "-c",
            "import torch; raise SystemExit(0 if torch.cuda.is_available() else 1)",
        ],
        check=False,
        capture_output=True,
        timeout=600,
    )
    if check.returncode != 0:
        print("verifier environment has no usable GPU", file=sys.stderr)
        return 1
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(mode=0o711, parents=True)
    _lock_verifier_boundaries()
    model, out = WORK / "model", WORK / "out"
    metrics: dict = {"suites": {}}
    try:
        stage_checkpoint(model)
        for path in [model, *model.iterdir()]:
            os.chown(path, 0, 0)
            os.chmod(path, 0o755 if path.is_dir() else 0o644)
        out.mkdir(mode=0o700)
        (out / "home").mkdir(mode=0o700)
        for path in (out, out / "home"):
            os.chown(path, GRADER_UID, GRADER_UID)
        result = run_grader(model, out)
        (LOGS).mkdir(parents=True, exist_ok=True)
        (LOGS / "grader.log").write_text(
            result.stdout[-200_000:] + "\n--- stderr ---\n" + result.stderr[-200_000:]
        )
        if result.returncode not in (0, 2):
            print(
                f"verifier problem (grader exit {result.returncode}); no reward written",
                file=sys.stderr,
            )
            return 1
        if result.returncode != 0:
            raise CandidateError(
                f"Kev could not load or score the checkpoint (grader exit {result.returncode}); see grader.log"
            )
        try:
            for name in GRADED:
                metrics["suites"][f"released_{name}"] = summary(
                    read_report(out / f"released_{name}" / "report.json")
                )
        except (CandidateError, KeyError, ValueError, TypeError) as exc:
            print(
                f"released-model report unusable ({exc}); no reward written",
                file=sys.stderr,
            )
            return 1
        try:  # the grader exited 0, so every report was written by kev.benchmark; a bad one is not the candidate's
            for name in GRADED:
                metrics["suites"][name] = summary(
                    read_report(out / name / "report.json")
                )
        except (CandidateError, KeyError, ValueError, TypeError) as exc:
            print(
                f"candidate report unusable after a clean grader run ({exc}); no reward written",
                file=sys.stderr,
            )
            return 1
        try:
            metrics["checkpoint"] = read_report(out / "checkpoint.json")
        except (CandidateError, ValueError, OSError) as exc:
            print(
                f"checkpoint metadata report unusable ({exc}); no reward written",
                file=sys.stderr,
            )
            return 1
        try:
            metrics["improvement"] = improvement(metrics["suites"])
        except ValueError as exc:
            print(f"{exc}; no reward written", file=sys.stderr)
            return 1
        reward = metrics["improvement"]["reward"]
    except CandidateError as exc:
        reward = 0.0
        metrics["error"] = str(exc)
    except subprocess.TimeoutExpired as exc:
        LOGS.mkdir(parents=True, exist_ok=True)
        stdout = (
            (exc.stdout or "")
            if isinstance(exc.stdout, str)
            else (exc.stdout or b"").decode("utf-8", "replace")
        )
        stderr = (
            (exc.stderr or "")
            if isinstance(exc.stderr, str)
            else (exc.stderr or b"").decode("utf-8", "replace")
        )
        (LOGS / "grader.log").write_text(
            stdout[-200_000:] + "\n--- stderr ---\n" + stderr[-200_000:]
        )
        print(
            f"scoring did not finish within {GRADER_TIMEOUT_SEC} s; no reward written",
            file=sys.stderr,
        )
        return 1
    metrics["seconds"] = round(time.time() - started, 1)
    write_reward(reward, metrics)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

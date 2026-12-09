"""Entry point of the check: replay the private sessions against the submitted server and publish the result."""

from __future__ import annotations

import contextlib
import json
import os
import pwd
import stat
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

# test.sh starts this file with Python -I; imports resolve only from this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier.replay import (
    RUN_AS,
    EvaluationError,
    Progress,
    end_user_processes,
    evaluate,
)

REWARD_FILES = ("reward.txt", "reward.json")
PENDING = ".reward.pending"
PLACEHOLDER = (
    b"0.000000"  # a reward in [0, 1] written with six decimals always has this length
)
MANIFEST = ".fsmaint-manifest"  # written into /app/server by the collect hook (environment/fsmaint-sweep)
MANIFEST_READ = (
    1 << 16
)  # the hook writes at most about 50 KB: a first line, 40 one-line changes and its own lines
# The step allows 6,000 s, and that clock also covers copying the tests in and the results out. The replay ends at
# 5,400 s and winds down within about two minutes; whatever the replay is doing at this point, the reward is
# published from what it has decided, with a note.
HARD_STOP_SEC = 5_640
RUNNING = {
    "status": "evaluation_error",
    "error": "the check did not finish: no reward was published",
}


def reserve(output: Path) -> None:
    """Before any submitted code runs, write a placeholder the size of the reward under another name, and a summary
    that calls the check unfinished.

    The server may fill the disk while it runs. The reward is later written over the
    placeholder's bytes in place and renamed, which needs no free space. If the checker dies before
    that (memory taken from it, say), no reward file exists, so the result is an error without a reward and
    never a 0, and the summary says so.
    """
    with open(output / PENDING, "wb") as placeholder:
        placeholder.write(PLACEHOLDER)
        placeholder.flush()
        os.fsync(placeholder.fileno())
    with contextlib.suppress(OSError):
        (output / "metrics.json").write_text(json.dumps(RUNNING) + "\n")


def publish(output: Path, metrics: dict[str, Any]) -> None:
    """Write the reward first, then the summary, then the per-session diagnostics.

    The reward goes over the placeholder `reserve` wrote, when there is one; the diagnostics can be
    large, and a full disk or any other failure writing them costs only those files.
    """
    results = metrics.pop("results", [])
    reward = f"{metrics['reward']:.6f}".encode()
    pending = output / PENDING
    if pending.is_file():
        with open(pending, "r+b") as placeholder:
            placeholder.write(reward)
            placeholder.truncate(len(reward))
        os.replace(pending, output / "reward.txt")
    else:
        (output / "reward.txt").write_bytes(reward)
    with contextlib.suppress(
        OSError
    ):  # the "unfinished" summary from `reserve`; the real one follows if there is room
        (output / "metrics.json").unlink(missing_ok=True)
    for name, text in (
        (
            "metrics.json",
            json.dumps(dict(metrics, status="completed"), indent=1, sort_keys=True)
            + "\n",
        ),
        ("session_results.json", json.dumps(results)),
    ):
        try:
            (output / name).write_text(text)
        except OSError as exc:
            print(f"could not write {name}: {exc}", flush=True)


def run_bounded(
    call: Callable[[], dict[str, Any]], progress: Progress, seconds: float
) -> dict[str, Any]:
    """Run the replay, and if it has not returned within `seconds`, stop waiting and return the reward from what it
    has decided, with a note. The server's processes are ended after the reward is published.

    Raises:
        EvaluationError: The replay raised one, or ran out of time before it had read the sessions.
    """
    outcome: dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["metrics"] = call()
        except BaseException as exc:  # noqa: BLE001 - handed to the caller
            outcome["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(max(1.0, seconds))
    if "error" in outcome:
        raise outcome["error"]
    if "metrics" in outcome:
        return outcome["metrics"]
    if (
        progress.ballast is not None
    ):  # the replay's own clean-up has not run: room for the results
        progress.ballast.release()
    metrics = progress.summary(
        "the check did not finish before the step's time limit: the reward counts the sessions it "
        "had decided, and the others as not matched"
    )
    if metrics is None:
        raise EvaluationError("The check did not finish before the step's time limit")
    return metrics


def arrived(server: Path) -> tuple[int, int]:
    """Entries (files, directories and links; the manifest left out) under `server`, and bytes in its files (each file
    once, however many names it has), counted as the collect hook counts them."""
    entries = size = 0
    files: set[tuple[int, int]] = set()
    folders = [str(server)]
    while folders:
        folder = folders.pop()
        try:
            listing = os.scandir(folder)
        except OSError:
            continue
        with listing:
            for entry in listing:
                if folder == str(server) and entry.name == MANIFEST:
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                entries += 1
                if stat.S_ISDIR(info.st_mode):
                    folders.append(entry.path)
                elif (
                    stat.S_ISREG(info.st_mode)
                    and (info.st_dev, info.st_ino) not in files
                ):
                    files.add((info.st_dev, info.st_ino))
                    size += info.st_size
    return entries, size


def manifest_notes(server: Path) -> list[str]:
    return manifest_record(server)["notes"]


def manifest_record(server: Path) -> dict[str, list[str]]:
    """Validate the collected submission before main() runs the replay.

    The collect hook writes a manifest even for an empty or refused submission.
    Require a readable, complete header and check its counts against the files
    that arrived. A valid refusal remains a scored submission. Extra bytes from
    hard links expanded during copying are allowed and recorded in the notes.
    Read at most MANIFEST_READ bytes to bound memory use.

    Args:
        server: Submitted directory copied into the verifier container.

    Returns:
        Notes for the metrics and the hook's diagnostic lines under sweep_log.
        Diagnostic lines do not affect the reward.

    The collect hook runs as root after the work and writes the manifest for
    every tree, an empty or refused one included, and nothing the work leaves
    behind can stop it. A tree without a manifest therefore means the hook did
    not run or the copy was cut short: a fault of the collection, not of the
    submission, so it is an error without a reward, never a score.

    Raises:
        EvaluationError: The directory or manifest is missing or unreadable,
            the manifest header is malformed or truncated, or fewer entries or
            bytes arrived than the manifest records. No replay should run and
            no reward should be published for these collection errors.
    """
    try:
        empty = (
            server.is_symlink()
            or not server.is_dir()
            or next(server.iterdir(), None) is None
        )
    except OSError:
        empty = True
    if empty:
        raise EvaluationError(
            "Nothing arrived: /app/server is missing or empty, though the collect hook writes a manifest for every tree"
        )
    manifest = server / MANIFEST
    try:
        if manifest.is_file() and not manifest.is_symlink():
            with open(manifest, "rb") as handle:
                contents = handle.read(MANIFEST_READ)
        else:
            raise EvaluationError(
                "The collect hook's manifest is missing or is not a regular file"
            )
    except OSError as exc:
        raise EvaluationError("The collect hook's manifest could not be read") from exc
    if b"\n" not in contents:
        raise EvaluationError(
            "The collect hook's manifest header is missing or truncated"
        )
    lines = contents.decode(errors="replace").splitlines()
    rest = [line for line in lines[1:] if line.strip()]
    sweep_log = [line for line in rest if line.startswith("sweep: ")][-20:]
    notes = [
        f"collect hook: {line}" for line in rest if not line.startswith("sweep: ")
    ][:20]
    record = {"notes": notes, "sweep_log": sweep_log}
    head = lines[0].split()
    if head == ["refused"]:
        record["notes"] = notes or ["collect hook: /app/server was not copied"]
        return record
    if (
        len(head) == 3
        and head[0] == "complete"
        and all(value.isascii() and value.isdigit() for value in head[1:])
    ):
        entries, size = arrived(server)
        try:
            counted = int(head[1]), int(head[2])
        except ValueError as exc:
            raise EvaluationError(
                "The collect hook's manifest contains invalid counts"
            ) from exc
        if entries < counted[0] or size < counted[1]:
            raise EvaluationError(
                f"The copy arrived incomplete: {entries:,} of {counted[0]:,} entries and {size:,} of "
                f"{counted[1]:,} bytes"
            )
        if (entries, size) != counted:
            record["notes"] = notes + [
                (
                    f"more arrived than the collect hook's manifest counts ({entries:,} entries and {size:,} bytes, "
                    f"against {counted[0]:,} and {counted[1]:,}): hard links the copy could not keep arrive as "
                    "copies; /app/server was scored as it arrived"
                )
            ]
        return record
    raise EvaluationError("The collect hook's manifest header is malformed")


def main() -> int:
    """Run one check in this fresh container.

    Returns:
        Zero for a completed check, including a failed submission; one for
        an error, which leaves no reward file.
    """
    started = time.monotonic()
    tests = Path(__file__).resolve().parent
    output = Path("/logs/verifier")
    output.mkdir(parents=True, exist_ok=True)
    for name in REWARD_FILES + ("metrics.json", PENDING):
        (output / name).unlink(missing_ok=True)
    code, published = 1, False
    try:
        if os.geteuid() != 0:
            raise EvaluationError(
                "Verifier must start as root to isolate submitted code"
            )
        for closed in (tests, output):
            closed.chmod(0o700)
        reserve(output)
        server = Path("/app/server")
        record = manifest_record(
            server
        )  # before the sandbox seals it; raises when nothing arrived
        sessions = tests / "private" / "sessions.json.gz"
        progress = Progress()
        metrics = run_bounded(
            lambda: evaluate(
                server, sessions, Path("/work"), output, progress=progress
            ),
            progress,
            HARD_STOP_SEC - (time.monotonic() - started),
        )
        metrics["notes"] = record["notes"] + metrics["notes"]
        metrics["sweep_log"] = record[
            "sweep_log"
        ]  # the collect hook's own lines: recorded, never scored
        publish(output, metrics)
        published, code = True, 0
        print(
            f"reward: {metrics['reward']:.6f} ({metrics['units_matched']}/{metrics['units_total']} units)",
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001 - every unexpected failure before the reward is out invalidates the check
        if not published:  # once published, a later failure (a print to a full disk) never takes the reward back
            message = (
                str(exc)
                if isinstance(exc, EvaluationError)
                else f"Verifier error: {type(exc).__name__}"
            )
            with contextlib.suppress(Exception):
                print(f"check error: {message}", flush=True)
            for name in REWARD_FILES + (PENDING,):
                with contextlib.suppress(OSError):
                    (output / name).unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                (output / "metrics.json").write_text(
                    json.dumps({"status": "evaluation_error", "error": message}) + "\n"
                )
                (output / "verifier_error.txt").write_text(traceback.format_exc())
    finally:
        with contextlib.suppress(Exception):
            end_user_processes(pwd.getpwnam(RUN_AS).pw_uid)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["chmod", "-R", "a+rX", str(output)],
                check=False,
                capture_output=True,
                timeout=60,
            )
    return code


if __name__ == "__main__":
    status = main()
    with contextlib.suppress(Exception):
        sys.stdout.flush()
    os._exit(status)  # without waiting for a replay thread the hard stop left behind

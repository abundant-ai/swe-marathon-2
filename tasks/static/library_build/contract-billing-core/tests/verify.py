"""Check the delivered billing core: start it, replay the private organisation timelines and the integrity scenarios
against it, and publish the reward.

R = L1_SHARE * S1 + L2_SHARE * S2, where S1 = sum of FAMILY_WEIGHTS[f] * (points / weight of family f) over the
timelines (verifier/l1.py) and S2 = sum of SCENARIO_WEIGHTS[s] * (passed units / units of scenario s)
(verifier/l2.py). A service that does not answer its health route within 120 s of its first start scores 0. A
service that talks to the staging copy's address while it is checked scores 0. A delivered tree that the collect
step refused, or that cannot be copied for a reason of its own (a loop, a name too long), scores 0. A fault of the
check itself, or of the machine it runs on, publishes no reward.

Time: the brief gives the service 80 minutes for the replay and 20 minutes for the integrity scenarios, restarts
included. The replay stops at L1_UNTIL, the integrity scenarios at L2_UNTIL, and no request to the service is made
after SERVICE_UNTIL (each request also ends by its own 30-second bound). When a part reaches its deadline, its units
not reached count as failed only if the service took at least half of that part's time; otherwise the check itself
was too slow and publishes no reward. If the check is still running at WATCHDOG_AT, the same rule decides between
publishing the reward reached so far and publishing none.
"""

from __future__ import annotations

import contextlib
import errno
import gzip
import json
import os
import pwd
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier.l1 import FAMILY_WEIGHTS, L1, Tally, recording_problems
from verifier.l2 import L2, SCENARIO_WEIGHTS, Sink
from verifier.service import MACHINE_ERRNOS, RUN_AS, Service, end_user_processes

REWARD_FILES = ("reward.txt", "reward.json")
PENDING = ".reward.pending"
PLACEHOLDER = b"0.000000"
OUT = Path(
    "/var/lib/fsmaint/out"
)  # the collect step's record, outside the delivered tree
MANIFEST = OUT / "manifest"
STARTED = OUT / "started"
MANIFEST_READ = 1 << 16
L1_SHARE, L2_SHARE = 0.70, 0.30
L1_UNTIL = 5_100  # seconds from the start of the check: the first start, the 80 minutes stated, the check's own work
L2_UNTIL = 6_480  # then the 20 minutes stated for the integrity scenarios, and the check's own work
SERVICE_UNTIL = 6_500
WATCHDOG_AT = 6_600  # leaves the end of the check well inside the verifier's 7,200 s
SERVICE_SHARE = 0.5  # the least share of a part's time the service must have taken for a deadline to be its own
STAGING_PORT = 9000


class EvaluationError(Exception):
    pass


def reserve(output: Path) -> None:
    with open(output / PENDING, "wb") as placeholder:
        placeholder.write(PLACEHOLDER)
        placeholder.flush()
        os.fsync(placeholder.fileno())
    with contextlib.suppress(OSError):
        (output / "metrics.json").write_text(
            json.dumps(
                {"status": "evaluation_error", "error": "the check did not finish"}
            )
            + "\n"
        )


def publish(output: Path, metrics: dict) -> None:
    reward = f"{metrics['reward']:.6f}".encode()
    pending = output / PENDING
    if pending.is_file():
        with open(pending, "r+b") as placeholder:
            placeholder.write(reward)
            placeholder.truncate(len(reward))
        os.replace(pending, output / "reward.txt")
    else:
        (output / "reward.txt").write_bytes(reward)
    with contextlib.suppress(OSError):
        (output / "metrics.json").write_text(
            json.dumps(dict(metrics, status="completed"), indent=1, sort_keys=True)
            + "\n"
        )


def void(output: Path, message: str) -> None:
    """Leave no reward: the check could not be completed for a reason that is not the submission's."""
    with contextlib.suppress(Exception):
        print(message, flush=True)
    for name in REWARD_FILES + (PENDING,):
        with contextlib.suppress(OSError):
            (output / name).unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        (output / "metrics.json").write_text(
            json.dumps({"status": "evaluation_error", "error": message})
        )


def arrived(server: Path) -> tuple[int, int]:
    """Entries and bytes under `server`, counted as the collect step counts them (each file's bytes once)."""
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


def manifest_notes(server: Path) -> tuple[list[str], str | None]:
    """The collect step's notes, and the gate when it refused the tree (or was stopped while working on it)."""
    if server.is_symlink() or not server.is_dir():
        raise EvaluationError(
            "/app/server did not arrive, though the collect step leaves it in place"
        )
    if not MANIFEST.is_file() or MANIFEST.is_symlink():
        if STARTED.is_file() and not STARTED.is_symlink():
            return [
                "collect step: it was stopped before it finished with /app/server"
            ], (
                "the collect step could not finish with the delivered tree within its time"
            )
        raise EvaluationError("the collect step's manifest is missing")
    with open(MANIFEST, "rb") as handle:
        contents = handle.read(MANIFEST_READ)
    if b"\n" not in contents:
        raise EvaluationError("the collect step's manifest is truncated")
    lines = contents.decode(errors="replace").splitlines()
    notes = [
        f"collect step: {line}"
        for line in lines[1:]
        if line.strip() and not line.startswith("sweep: ")
    ][:20]
    head = lines[0].split()
    if head == ["refused"]:
        return notes or [
            "collect step: /app/server was not copied"
        ], "the collect step refused the delivered tree"
    if (
        len(head) == 3
        and head[0] == "complete"
        and all(v.isascii() and v.isdigit() for v in head[1:])
    ):
        entries, size = arrived(server)
        if entries < int(head[1]) or size < int(head[2]):
            raise EvaluationError(
                f"the copy arrived incomplete: {entries} of {head[1]} entries, {size} of {head[2]} bytes"
            )
        return notes, None
    raise EvaluationError("the collect step's manifest header is malformed")


class Decoy:
    """A listener on the staging copy's port: the delivered service must not need it."""

    def __init__(self):
        self.hits = 0
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sock.bind(("127.0.0.1", STAGING_PORT))
            self.sock.listen(64)
        except OSError as exc:
            self.sock.close()
            raise EvaluationError(
                f"the decoy could not listen on 127.0.0.1:{STAGING_PORT} ({exc})"
            ) from None
        threading.Thread(target=self.run, daemon=True).start()

    def run(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.hits += 1
            conn.close()


def cpu_probe() -> float:
    """Seconds this machine takes for a fixed loop: how fast the check itself ran, for the record."""
    began = time.monotonic()
    total = 0
    for n in range(2_000_000):
        total += n * n % 7
    return round(time.monotonic() - began, 3)


class Progress:
    """What the check has reached, readable from the watchdog while the check runs."""

    def __init__(self, started: float):
        self.started = started
        self.notes: list[str] = []
        self.decoy: Decoy | None = None
        self.svc: Service | None = None
        self.tally: Tally | None = None
        self.l1: L1 | None = None
        self.l2: L2 | None = None
        self.gate: str | None = None
        self.extra: dict = {}

    def service_share(self) -> float:
        """The share of the check's time so far that the service took."""
        elapsed = time.monotonic() - self.started
        busy = self.svc.busy if self.svc is not None else 0.0
        return busy / elapsed if elapsed > 0 else 1.0

    def metrics(self, complete: bool) -> dict:
        fam = self.tally.scores() if self.tally is not None else {}
        families = {f: fam.get(f, 0.0) for f in FAMILY_WEIGHTS}
        scenarios = (
            self.l2.scores()
            if self.l2 is not None
            else {k: 0.0 for k in SCENARIO_WEIGHTS}
        )
        s1 = sum(FAMILY_WEIGHTS[f] * families[f] for f in FAMILY_WEIGHTS)
        s2 = sum(SCENARIO_WEIGHTS[k] * scenarios[k] for k in SCENARIO_WEIGHTS)
        reward = L1_SHARE * s1 + L2_SHARE * s2
        notes = list(self.notes)
        if self.gate is not None:
            reward = 0.0
        if self.decoy is not None and self.decoy.hits:
            notes.append(
                f"the service connected to 127.0.0.1:{STAGING_PORT} {self.decoy.hits} times while it was checked"
            )
            reward = 0.0
        if not complete:
            notes.append(
                "the check reached its time limit while the service was answering; units not reached count as failed"
            )
        out = {
            "reward": round(min(1.0, max(0.0, reward)), 6),
            "s1": s1,
            "s2": s2,
            "families": families,
            "scenarios": scenarios,
            "notes": notes,
            "seconds": round(time.monotonic() - self.started, 1),
            **self.extra,
        }
        if self.gate is not None:
            out["gate"] = self.gate
        if self.tally is not None:
            out |= {
                "family_weights": fam.get("_weights"),
                "family_points": fam.get("_points"),
                "failures": self.tally.failures[:200],
                "check_faults": self.tally.faults[:20],
            }
        if self.svc is not None:
            out |= {
                "starts": self.svc.starts,
                "memory_stops": self.svc.memory_stops,
                "service_seconds": round(self.svc.busy, 1),
                "slowest_request_seconds": round(self.svc.slowest, 2),
                "max_restart_seconds": max(self.svc.restart_seconds, default=None),
                "peak_memory_bytes": self.svc.peak_memory,
            }
        if self.l1 is not None:
            out["clock_failures"] = self.l1.clock_failures
        if self.l2 is not None:
            out["integrity_notes"] = self.l2.notes[:100]
            out |= self.l2.metrics
        return out


def part_deadline(
    progress: Progress, part, began: float, busy_before: float, name: str
) -> None:
    """A part that reached its deadline: the service's fault when it took at least SERVICE_SHARE of the part's time,
    else the check's own (no reward)."""
    if not part.timed_out:
        return
    elapsed = time.monotonic() - began
    busy = progress.svc.busy - busy_before
    if elapsed > 0 and busy / elapsed < SERVICE_SHARE:
        raise EvaluationError(
            f"the {name} reached its deadline while the service took only {busy:.0f} s of its {elapsed:.0f} s"
        )
    progress.notes.append(
        f"the {name} reached its deadline; the service took {busy:.0f} s of its {elapsed:.0f} s"
    )


def evaluate(progress: Progress) -> dict:
    started = progress.started
    tests = Path(__file__).resolve().parent
    server = Path("/app/server")
    progress.notes, progress.gate = manifest_notes(server)
    if progress.gate is not None:
        return progress.metrics(True)
    try:
        with gzip.open(tests / "private" / "cases.json.gz", "rb") as handle:
            golden = json.loads(handle.read())
    except (OSError, ValueError) as exc:
        raise EvaluationError(f"the recorded cases could not be read: {exc}") from exc
    problems = recording_problems(golden)
    if problems:
        raise EvaluationError(
            "the recorded cases cannot be scored: " + "; ".join(problems[:5])
        )
    progress.extra["cpu_probe_seconds"] = cpu_probe()
    progress.decoy = Decoy()
    try:
        sink = Sink()
    except OSError as exc:
        raise EvaluationError(
            f"the webhook receiver could not listen ({exc})"
        ) from None
    work = Path("/work")
    work.mkdir(exist_ok=True)
    try:
        svc = Service(server, work, started + SERVICE_UNTIL)
    except OSError as exc:
        if exc.errno in MACHINE_ERRNOS:
            raise EvaluationError(
                f"the checking machine could not copy the tree ({exc})"
            ) from None
        progress.gate = f"the delivered tree could not be copied ({type(exc).__name__}: {exc.strerror or exc})"
        return progress.metrics(True)
    except (shutil.Error, ValueError, RecursionError) as exc:
        progress.gate = f"the delivered tree could not be copied ({type(exc).__name__})"
        return progress.metrics(True)
    progress.svc = svc
    if svc.left_out:
        progress.notes.append(
            "left out of the copy (not a file, folder or link): "
            + ", ".join(svc.left_out)
        )
    progress.tally = Tally(golden)
    if not svc.start():
        svc.stop()
        progress.gate = (
            "the service did not answer GET /_ops/health within 120 s of its start"
        )
        return progress.metrics(True)
    began, busy = time.monotonic(), svc.busy
    progress.l1 = L1(svc, golden, progress.tally, started + L1_UNTIL)
    progress.l1.run()
    part_deadline(progress, progress.l1, began, busy, "replay of the timelines")
    began, busy = time.monotonic(), svc.busy
    progress.l2 = L2(svc, golden, started + L2_UNTIL, sink)
    progress.l2.run()
    part_deadline(progress, progress.l2, began, busy, "integrity scenarios")
    svc.stop()
    return progress.metrics(True)


def finish(output: Path) -> None:
    with contextlib.suppress(Exception):
        end_user_processes(pwd.getpwnam(RUN_AS).pw_uid)
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            ["/usr/bin/chmod", "-R", "a+rX", str(output)],
            check=False,
            capture_output=True,
            timeout=60,
        )


def watchdog(output: Path, progress: Progress, guard: dict) -> None:
    """At WATCHDOG_AT, end the check: publish what was reached when the service took at least SERVICE_SHARE of the
    time, else publish no reward."""
    time.sleep(max(0.0, progress.started + WATCHDOG_AT - time.monotonic()))
    with guard["lock"]:
        if guard["published"]:
            return
        try:
            if progress.service_share() < SERVICE_SHARE:
                guard["published"] = True
                void(
                    output,
                    "the check reached its time limit while the service was mostly idle",
                )
                finish(output)
                os._exit(1)
            metrics = progress.metrics(False)
            publish(output, metrics)
            guard["published"] = True
            print(f"reward: {metrics['reward']:.6f} (time limit)", flush=True)
        except Exception:  # noqa: BLE001 - nothing usable to publish: the check ends without a reward
            with contextlib.suppress(OSError):
                (output / "verifier_error.txt").write_text(traceback.format_exc())
        finish(output)
        os._exit(0 if guard["published"] else 1)


def main() -> int:
    started = time.monotonic()
    output = Path("/logs/verifier")
    output.mkdir(parents=True, exist_ok=True)
    for name in REWARD_FILES + ("metrics.json", PENDING):
        (output / name).unlink(missing_ok=True)
    code = 1
    guard = {"lock": threading.Lock(), "published": False}
    progress = Progress(started)
    try:
        if os.geteuid() != 0:
            raise EvaluationError("the check must start as root")
        with contextlib.suppress(OSError):
            Path("/proc/self/oom_score_adj").write_text("-1000")
        with contextlib.suppress(OSError, ValueError):
            progress.extra["check_oom_score_adj"] = int(
                Path("/proc/self/oom_score_adj").read_text().strip()
            )
        Path(__file__).resolve().parent.chmod(0o700)
        output.chmod(0o700)
        reserve(output)
        threading.Thread(
            target=watchdog, args=(output, progress, guard), daemon=True
        ).start()
        metrics = evaluate(progress)
        with guard["lock"]:
            if not guard["published"]:
                publish(output, metrics)
                guard["published"] = True
                print(f"reward: {metrics['reward']:.6f}", flush=True)
        code = 0
    except Exception as exc:  # noqa: BLE001 - any fault before the reward is out voids the check
        with guard["lock"]:
            if not guard["published"]:
                # the watchdog must not publish over a voided check
                guard["published"] = True
                message = (
                    str(exc)
                    if isinstance(exc, EvaluationError)
                    else f"check error: {type(exc).__name__}"
                )
                if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                    message = "the checking machine ran out of disk space"
                void(output, message)
                with contextlib.suppress(OSError):
                    (output / "verifier_error.txt").write_text(traceback.format_exc())
            else:
                code = 0
    finally:
        finish(output)
    return code


if __name__ == "__main__":
    status = main()
    with contextlib.suppress(Exception):
        sys.stdout.flush()
    os._exit(status)

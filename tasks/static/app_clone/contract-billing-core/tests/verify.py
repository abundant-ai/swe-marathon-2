"""Check the delivered billing core: start it, replay the private organisation timelines and the integrity scenarios
against it, and publish the reward.

R = 0.70 * S1 + 0.30 * S2, where S1 = sum of FAMILY_WEIGHTS[f] * (points / weight of family f) over the timelines
(verifier/l1.py) and S2 = sum of SCENARIO_WEIGHTS[s] * (passed units / units of scenario s) (verifier/l2.py). A
service that does not answer its health route within 120 s of its first start scores 0. A service that talks to the
staging copy's address while it is checked scores 0. A fault of the check itself publishes no reward.
"""

from __future__ import annotations

import contextlib
import gzip
import json
import os
import pwd
import socket
import stat
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier.l1 import FAMILY_WEIGHTS, L1, Tally
from verifier.l2 import L2, SCENARIO_WEIGHTS
from verifier.service import RUN_AS, Service, end_user_processes

REWARD_FILES = ("reward.txt", "reward.json")
PENDING = ".reward.pending"
PLACEHOLDER = b"0.000000"
MANIFEST = ".fsmaint-manifest"
MANIFEST_READ = 1 << 16
L1_SHARE, L2_SHARE = 0.70, 0.30
L1_UNTIL = 5_100  # seconds from the start of the check
L2_UNTIL = 6_600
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


def arrived(server: Path) -> tuple[int, int]:
    """Entries (manifest left out) and bytes under `server`, counted as the collect hook counts them."""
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
    """Check what arrived against the collect hook's manifest; a refused or empty tree is scored as it is."""
    if server.is_symlink() or not server.is_dir():
        raise EvaluationError(
            "/app/server did not arrive, though the collect hook leaves it in place"
        )
    manifest = server / MANIFEST
    if not manifest.is_file() or manifest.is_symlink():
        raise EvaluationError("the collect hook's manifest is missing")
    with open(manifest, "rb") as handle:
        contents = handle.read(MANIFEST_READ)
    if b"\n" not in contents:
        raise EvaluationError("the collect hook's manifest is truncated")
    lines = contents.decode(errors="replace").splitlines()
    notes = [
        f"collect hook: {line}"
        for line in lines[1:]
        if line.strip() and not line.startswith("sweep: ")
    ][:20]
    head = lines[0].split()
    if head == ["refused"]:
        return notes or ["collect hook: /app/server was not copied"]
    if (
        len(head) == 3
        and head[0] == "complete"
        and all(v.isascii() and v.isdigit() for v in head[1:])
    ):
        entries, size = arrived(server)
        if entries < int(head[1]) or size < int(head[2]):
            raise EvaluationError(
                f"the copy arrived incomplete: {entries} of {head[1]} entries, {size} of "
                f"{head[2]} bytes"
            )
        return notes
    raise EvaluationError("the collect hook's manifest header is malformed")


class Decoy:
    """A listener on the staging copy's port: the delivered service must not need it."""

    def __init__(self):
        self.hits = 0
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sock.bind(("127.0.0.1", STAGING_PORT))
            self.sock.listen(64)
        except OSError:
            self.sock.close()
            self.sock = None
            return
        threading.Thread(target=self.run, daemon=True).start()

    def run(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.hits += 1
            conn.close()


def evaluate(started: float) -> dict:
    tests = Path(__file__).resolve().parent
    server = Path("/app/server")
    notes = manifest_notes(server)
    try:
        with gzip.open(tests / "private" / "cases.json.gz", "rb") as handle:
            golden = json.loads(handle.read())
    except (OSError, ValueError) as exc:
        raise EvaluationError(f"the recorded cases could not be read: {exc}") from exc
    decoy = Decoy()
    work = Path("/work")
    work.mkdir(exist_ok=True)
    svc = Service(server, work)
    tally = Tally(golden)
    metrics = {"notes": notes}
    if not svc.start():
        svc.stop()
        families = {f: 0.0 for f in FAMILY_WEIGHTS}
        return dict(
            metrics,
            reward=0.0,
            s1=0.0,
            s2=0.0,
            families=families,
            scenarios={k: 0.0 for k in SCENARIO_WEIGHTS},
            gate="the service did not answer GET /_ops/health within 120 s of its start",
        )
    l1 = L1(svc, golden, tally, started + L1_UNTIL)
    l1.run()
    fam = tally.scores()
    s1 = sum(FAMILY_WEIGHTS[f] * fam[f] for f in FAMILY_WEIGHTS)
    l2 = L2(svc, golden, started + L2_UNTIL)
    scenarios = l2.run()
    s2 = sum(SCENARIO_WEIGHTS[k] * scenarios[k] for k in SCENARIO_WEIGHTS)
    svc.stop()
    reward = L1_SHARE * s1 + L2_SHARE * s2
    if decoy.hits:
        notes.append(
            f"the service connected to 127.0.0.1:{STAGING_PORT} {decoy.hits} times while it was checked"
        )
        reward = 0.0
    return dict(
        metrics,
        reward=round(min(1.0, max(0.0, reward)), 6),
        s1=s1,
        s2=s2,
        families={f: fam[f] for f in FAMILY_WEIGHTS},
        family_weights=fam["_weights"],
        family_points=fam["_points"],
        scenarios=scenarios,
        starts=svc.starts,
        clock_failures=l1.clock_failures,
        failures=tally.failures[:200],
        integrity_notes=l2.notes[:100],
        seconds=round(time.monotonic() - started, 1),
    )


def main() -> int:
    started = time.monotonic()
    output = Path("/logs/verifier")
    output.mkdir(parents=True, exist_ok=True)
    for name in REWARD_FILES + ("metrics.json", PENDING):
        (output / name).unlink(missing_ok=True)
    code, published = 1, False
    try:
        if os.geteuid() != 0:
            raise EvaluationError("the check must start as root")
        Path(__file__).resolve().parent.chmod(0o700)
        output.chmod(0o700)
        reserve(output)
        metrics = evaluate(started)
        publish(output, metrics)
        published, code = True, 0
        print(f"reward: {metrics['reward']:.6f}", flush=True)
    except Exception as exc:  # noqa: BLE001 - any fault before the reward is out voids the check
        if not published:
            message = (
                str(exc)
                if isinstance(exc, EvaluationError)
                else f"check error: {type(exc).__name__}"
            )
            with contextlib.suppress(Exception):
                print(message, flush=True)
            for name in REWARD_FILES + (PENDING,):
                with contextlib.suppress(OSError):
                    (output / name).unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                (output / "metrics.json").write_text(
                    json.dumps({"status": "evaluation_error", "error": message})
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
    os._exit(status)

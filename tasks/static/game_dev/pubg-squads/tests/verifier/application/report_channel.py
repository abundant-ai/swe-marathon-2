"""Receive advisory Unreal samples into a host-owned directory for one native seat."""

from __future__ import annotations

import json
import os
import socket
import struct
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MAX_REPORT = 524288


def belongs_to_launch(pid: int, launcher: int) -> bool:
    """Check the peer's process ancestry in the supervisor's own PID namespace.

    Args:
        pid: PID supplied by the Linux kernel for the connected socket.
        launcher: The root process launched for this particular desktop.

    Returns:
        Whether the peer is the launcher or one of its living descendants.
    """
    while pid > 1 and pid != launcher:
        try:
            status = Path(f"/proc/{pid}/status").read_text()
            parent = next(row for row in status.splitlines() if row.startswith("PPid:"))
            pid = int(parent.split()[1])
        except (OSError, ValueError, StopIteration):
            return False
    return pid == launcher


@contextmanager
def report_socket(path: Path) -> Iterator[socket.socket]:
    """Expose just the local socket to a seat, keeping the evidence directory private.

    Args:
        path: Socket in the short-lived directory prepared for this client.

    Yields:
        A listening Unix stream to the supervisor.
    """
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        path.chmod(0o622)
        listener.listen(4)
        listener.settimeout(0.15)
        try:
            yield listener
        finally:
            path.unlink(missing_ok=True)


@contextmanager
def collect_reports(
    listener: socket.socket,
    directory: Path,
    launcher: int,
    uid: int,
    executable: Path | frozenset[Path] | None = None,
) -> Iterator[None]:
    """Accept fresh advisory reports from one kernel-attributed sender for this seat.

    Args:
        listener: Socket bound before the game started.
        directory: Mode-0700 supervisor-owned directory outside the game's mounts.
        launcher: Root PID of the supervised game process tree.
        uid: Runtime account for this native player.
        executable: Frozen packaged executable or set of eligible native clients.

    Yields:
        While the game runs, the supervisor stores its last complete report atomically.
        A report describes the game's view. Separate player evidence establishes outcomes.
    """
    eligible = frozenset({executable}) if isinstance(executable, Path) else executable
    stop = threading.Event()
    errors: list[OSError] = []

    def receive() -> None:
        """Associate the sending process and sequence with the original launch."""
        sender = None
        last_sequence = -1
        try:
            while not stop.is_set():
                try:
                    peer, _ = listener.accept()
                except TimeoutError:
                    continue
                with peer:
                    pid, peer_uid, _ = struct.unpack(
                        "3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                    )
                    if (
                        peer_uid != uid
                        or (sender is not None and pid != sender)
                        or not belongs_to_launch(pid, launcher)
                    ):
                        continue
                    if eligible is not None:
                        try:
                            running = Path(f"/proc/{pid}/exe")
                            if not any(running.samefile(path) for path in eligible):
                                continue
                        except OSError:
                            continue
                    peer.settimeout(0.15)
                    data = bytearray()
                    try:
                        while len(data) <= MAX_REPORT:
                            part = peer.recv(min(65536, MAX_REPORT + 1 - len(data)))
                            if not part:
                                break
                            data.extend(part)
                    except (TimeoutError, ConnectionError):
                        continue
                if not data or len(data) > MAX_REPORT:
                    continue
                try:
                    record = json.loads(data)
                except (ValueError, UnicodeError, RecursionError):
                    continue
                if (
                    not isinstance(record, dict)
                    or type(record.get("seq")) is not int
                    or record["seq"] <= last_sequence
                    or not isinstance(record.get("pawns"), list)
                    or not isinstance(record.get("roster"), list)
                ):
                    continue
                sender, last_sequence = pid, record["seq"]
                temporary = directory / "incoming.tmp"
                record["host_received_ns"] = time.monotonic_ns()
                temporary.write_text(json.dumps(record, separators=(",", ":")))
                os.replace(temporary, directory / "sample.json")
        except OSError as error:
            errors.append(error)

    thread = threading.Thread(target=receive, daemon=True, name="native-report-reader")
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=2)
        if thread.is_alive() or errors:
            raise RuntimeError(
                "The host could not finalize the private observation channel"
            ) from (errors[0] if errors else None)

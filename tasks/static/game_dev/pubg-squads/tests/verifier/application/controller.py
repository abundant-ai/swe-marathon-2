"""Control and corroborate an actual native game session from outside its LAN."""

from __future__ import annotations

import json
import os
import pwd
import selectors
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from verifier.application.room import NativeRuntimeUnavailable


class Room:
    """A supervisor-owned request pipe into one network-isolated room."""

    def __init__(
        self, process: subprocess.Popen[str], root: Path, observes_engine: bool = False
    ) -> None:
        """Associate a trusted worker with the directory holding its evidence.

        Args:
            process: A running child with private stdin and stdout pipes.
            root: Directory which no native client can read or write.
            observes_engine: Whether the room was launched with a separate measurement build.
        """
        self.process = process
        self.root = root
        self.observes_engine = observes_engine
        self.names: dict[int, str] = {}
        self.last: dict[int, dict[str, Any]] = {}

    def refused_socket(self, slot: int) -> str:
        """Find the native endpoint held while the overflow client clicked Join or pressed Enter.

        Args:
            slot: Independent additional client for this full-room attempt.

        Returns:
            Its observed transport identity, or an empty string without evidence.
        """
        records = (self.root / "events.jsonl").read_text().splitlines()
        for line in reversed(records):
            event = json.loads(line)
            if (
                event.get("slot") == slot
                and event.get("op") in {"click", "key"}
                and event.get("joining_sockets")
            ):
                return "|".join(
                    sorted(
                        f"{s['namespace']}/{s['port']}/{s['inode']}"
                        for s in event["joining_sockets"]
                    )
                )
        return ""

    def reply(self, timeout: int = 90) -> dict[str, Any]:
        """Read one bounded worker reply, propagating infrastructure failures.

        Args:
            timeout: Maximum time a single local operation may take.

        Returns:
            The worker's decoded JSON object.
        """
        assert self.process.stdout is not None
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            if not selector.select(timeout):
                raise RuntimeError(
                    "Native room worker timed out; inspect room-worker.log"
                )
        line = self.process.stdout.readline(1_048_576)
        if not line:
            raise RuntimeError("Native room worker exited; inspect room-worker.log")
        message = json.loads(line)
        if "native_runtime_unavailable" in message:
            raise NativeRuntimeUnavailable(message["native_runtime_unavailable"])
        return message

    def send(self, slot: int, op: str, **parameters: object) -> dict[str, Any]:
        """Send one ordinary input or collect one private observation for a seat.

        Args:
            slot: An independently launched player index.
            op: The worker's closed operation vocabulary.
            parameters: Literal coordinates, key name, or other bounded input.

        Returns:
            Host evidence including unique sequence and player identity.
        """
        assert self.process.stdin is not None
        self.process.stdin.write(
            json.dumps(dict(slot=slot, op=op, **parameters)) + "\n"
        )
        self.process.stdin.flush()
        record = self.reply()
        if record.get("op") != op or record.get("slot") != slot:
            raise RuntimeError("Native worker reply did not match its request")
        if op == "launch":
            self.names[slot] = record["name"]
        if op == "frame":
            self.last[slot] = record
        if op == "close":
            self.names.pop(slot, None)
            self.last.pop(slot, None)
        return record


@contextmanager
def private_room(
    project: Path,
    evidence: Path,
    *,
    observe_engine: bool = False,
    ordinary_guests: Path | None = None,
) -> Iterator[Room]:
    """Start the trusted worker with a private loopback and no inherited secrets.

    Args:
        project: Source and packaged output from the isolated clean build.
        evidence: Newly allocated and private host-side directory for this room.
        observe_engine: Enable the engine probe for a measurement in the separately built package.
        ordinary_guests: Optional clean package used for every remote seat in a measured room.

    Yields:
        A ready controller. The worker terminates the native clients on exit.
    """
    evidence.mkdir(mode=0o700)
    script = Path(__file__).resolve().parents[2] / "room_worker.py"
    capabilities = next(
        line.split()[1]
        for line in Path("/proc/self/status").read_text().splitlines()
        if line.startswith("CapEff:")
    )
    # On restricted Linux workers the room owns its namespace through a user
    # namespace. Map only the supervisor and the dedicated in-game account.
    namespace = ["unshare"]
    # Creating the network namespace takes CAP_SYS_ADMIN. Bringing its loopback
    # interface up also takes CAP_NET_ADMIN in the namespace that owns it.
    required_caps = (1 << 21) | (1 << 12)
    if int(capabilities, 16) & required_caps != required_caps:
        player = pwd.getpwnam("pubgplay")
        help_text = subprocess.check_output(
            ["unshare", "--help"],
            text=True,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
        )
        if "--map-users" in help_text:
            namespace.extend(
                (
                    "--user",
                    "--map-root-user",
                    f"--map-users={player.pw_uid},{player.pw_uid},1",
                    f"--map-groups={player.pw_gid},{player.pw_gid},1",
                )
            )
        else:
            namespace = [
                "lxc-usernsexec",
                "-m",
                "b:0:0:1",
                "-m",
                f"u:{player.pw_uid}:{player.pw_uid}:1",
                "-m",
                f"g:{player.pw_gid}:{player.pw_gid}:1",
                "--",
                "unshare",
            ]

    with (
        (evidence / "room-worker.log").open("xb") as log,
        subprocess.Popen(
            [
                *namespace,
                "--net",
                "--fork",
                "--kill-child=SIGKILL",
                sys.executable,
                "-IB",
                str(script),
                str(project),
                str(evidence),
                os.readlink("/proc/self/ns/net"),
                *(("--observe-engine",) if observe_engine else ()),
                *(
                    ("--ordinary-guests", str(ordinary_guests))
                    if ordinary_guests is not None
                    else ()
                ),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            bufsize=1,
            cwd="/",
            start_new_session=True,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
        ) as process,
    ):
        room = Room(process, evidence, observe_engine)
        try:
            if room.reply(15) != {"ready": True}:
                raise RuntimeError("Could not initialize an isolated native room")
            yield room
        finally:
            if process.stdin:
                process.stdin.close()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()

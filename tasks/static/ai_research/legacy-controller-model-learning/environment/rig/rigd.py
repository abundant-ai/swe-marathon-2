"""The service rig's link to its SH-40 controller, served on /run/rig/rig.sock.

One client is served at a time, in arrival order. Every input is charged to the rig ledger, and
the ledger is written and synced before the controller's answer is released. Answers leave on a
fixed cadence. Nothing resets the controller except a homing cycle or a restart of the rig link
after a power loss, and both are charged alike: one homing cycle and RESET_SECONDS (a restart the
budget cannot cover spends the budget). Restarts are counted and shown by STATUS. The ledger
also records the user id of every client that connects.

Requests (one line each):
  SEND <line>   one host command or rig event; answered with the response block
  RESET         power-cycle and homing
  STATUS        the ledger
Every reply ends with a line holding a single dot. A refusal by the rig itself starts with "!".
"""

from __future__ import annotations

import json
import os
import signal
import socket
import struct
import sys
import time

sys.path.insert(0, "/opt/rig")

from machine import Machine, theta_from_json

SOCK_DIR = "/run/rig"
SOCK = "/run/rig/rig.sock"
STATE = "/var/lib/rig"
LEDGER = os.path.join(STATE, "ledger.json")
BUDGET = "/opt/rig/budget.json"
THETA = "/opt/rig/theta.json"
CADENCE = 0.010
LATENCY = 0.020
IDLE = 300.0
MAX_REQUEST = 256
RESET_SECONDS = 45
MOTION_PUMP = {
    "MOVE",
    "PICK",
    "PLACE",
    "PARK",
    "HOME",
    "WASTE",
    "SCAN",
    "DISP",
    "PRIME",
}


def line_cost(line: str) -> int:
    toks = line.split()
    if not toks:
        return 1
    head = toks[0].upper()
    if head == "@TICK":
        if len(toks) == 2 and toks[1].isdigit() and 1 <= int(toks[1]) <= 900:
            return int(toks[1])
        return 1
    if head.startswith("@"):
        return 2
    if head in MOTION_PUMP:
        return 3
    return 1


def acceptable(line: str) -> bool:
    return len(line) <= 80 and all(32 <= ord(c) <= 126 for c in line)


class Ledger:
    def __init__(self, budget: dict):
        self.cycles_total = int(budget["homing_cycles"])
        self.seconds_total = int(budget["rig_seconds"])
        self.data = {
            "cycles_used": 0,
            "seconds_used": 0,
            "inputs": 0,
            "resets": 0,
            "starts": 0,
            "crash_resets": 0,
            "clients": [],
            "running": False,
            "first_start": None,
        }
        crashed = False
        try:
            with open(LEDGER) as f:
                self.data.update(json.load(f))
            crashed = bool(self.data.get("running"))
        except (OSError, ValueError):
            self.data["first_start"] = time.time()
        self.data["starts"] += 1
        if crashed:
            # the unit lost power and comes back in its power-on state, which costs what a homing
            # cycle costs; a restart the budget cannot cover spends the budget
            d = self.data
            d["crash_resets"] += 1
            if (
                d["cycles_used"] + 1 <= self.cycles_total
                and d["seconds_used"] + RESET_SECONDS <= self.seconds_total
            ):
                d["cycles_used"] += 1
                d["seconds_used"] += RESET_SECONDS
            else:
                d["cycles_used"] = max(d["cycles_used"], self.cycles_total)
                d["seconds_used"] = max(d["seconds_used"], self.seconds_total)
        self.data["running"] = True
        self.save()

    def save(self):
        tmp = LEDGER + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, LEDGER)
        dfd = os.open(STATE, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)

    def charge(self, seconds: int, cycles: int = 0) -> bool:
        d = self.data
        if d["seconds_used"] + seconds > self.seconds_total:
            return False
        if d["cycles_used"] + cycles > self.cycles_total:
            return False
        d["seconds_used"] += seconds
        d["cycles_used"] += cycles
        self.save()
        return True

    def status(self) -> str:
        d = self.data
        return (
            f"homing cycles used {d['cycles_used']} of {self.cycles_total}; "
            f"rig-seconds used {d['seconds_used']} of {self.seconds_total}; "
            f"restarts after a power loss {d['crash_resets']}"
        )

    def client(self, uid: int):
        if uid not in self.data["clients"]:
            self.data["clients"] = sorted(self.data["clients"] + [uid])
            self.save()


def peer_uid(conn: socket.socket) -> int:
    """The connecting process's user id (-1 when the kernel does not say)."""
    try:
        raw = conn.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
        )
        return struct.unpack("3i", raw)[1]
    except (AttributeError, OSError, struct.error):
        return -1


def release_at(t_recv: float):
    target = t_recv + LATENCY
    slot = (
        int(target / CADENCE) + (0 if (target / CADENCE).is_integer() else 1)
    ) * CADENCE
    while True:
        wait = slot - time.monotonic()
        if wait <= 0:
            return
        time.sleep(wait)


def serve():
    with open(BUDGET) as f:
        budget = json.load(f)
    with open(THETA) as f:
        theta = theta_from_json(json.load(f))
    ledger = Ledger(budget)
    unit = Machine(theta)

    def stop(*_):
        ledger.data["running"] = False
        ledger.save()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    try:
        os.unlink(SOCK)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o666)
    srv.listen(64)
    while True:
        conn, _ = srv.accept()
        ledger.client(peer_uid(conn))
        conn.settimeout(IDLE)
        try:
            f = conn.makefile("rwb", buffering=0)
            while True:
                raw = f.readline(MAX_REQUEST + 2)
                if not raw:
                    break
                t_recv = time.monotonic()
                if not raw.endswith(b"\n"):
                    reply = ["!request too long"]
                else:
                    reply = handle(raw[:-1], ledger, unit)
                    if reply is None:
                        unit = Machine(theta)
                        reply = ["OK"]
                release_at(t_recv)
                f.write(("\n".join(reply) + "\n.\n").encode("ascii"))
        except (TimeoutError, OSError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


def handle(raw: bytes, ledger: Ledger, unit: Machine):
    try:
        req = raw.decode("ascii")
    except UnicodeDecodeError:
        return ["!line refused: not printable ASCII"]
    if req == "STATUS":
        return [ledger.status()]
    if req == "RESET":
        if not ledger.charge(RESET_SECONDS, 1):
            return ["!rig time used up"]
        ledger.data["resets"] += 1
        ledger.save()
        return None
    if req.startswith("SEND "):
        line = req[5:]
        if not acceptable(line):
            return ["!line refused: not printable ASCII or longer than 80 characters"]
        if not ledger.charge(line_cost(line)):
            return ["!rig time used up"]
        ledger.data["inputs"] += 1
        try:
            return unit.step(line)
        except Exception:  # noqa: BLE001 - a controller fault must not take the rig down
            return ["!rig fault: the controller did not answer"]
    return ["!unknown request"]


if __name__ == "__main__":
    serve()

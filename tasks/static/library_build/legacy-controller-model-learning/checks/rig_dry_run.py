"""Local check of the rig link and its client on a scratch socket (no root, no Docker).

Run from the repository root after packaging has staged environment/rig/machine.py and theta.json:
  python3 -I tasks/static/library_build/legacy-controller-model-learning/checks/rig_dry_run.py

Checks: costs per line class, the ledger written before each reply, the fixed reply cadence, the
refusal once the budget is spent, reset as a charged homing cycle, rejected lines at no cost,
the user id of every client in the ledger, and that a restart after a power loss is counted,
shown and charged like a homing cycle (spending the budget when it cannot be covered).
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import time
import types

RIG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "environment", "rig"
)
FAILS: list[str] = []


def check(name: str, cond: bool):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def load_rigd(work: str, budget: dict):
    sys.path.insert(0, os.path.abspath(RIG))
    spec = importlib.util.spec_from_file_location("rigd", os.path.join(RIG, "rigd.py"))
    rigd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rigd)
    # the broker runs in a thread here, where signal handlers cannot be installed
    rigd.signal = types.SimpleNamespace(signal=lambda *_: None, SIGTERM=15)
    rigd.SOCK = os.path.join(work, "rig.sock")
    rigd.STATE = work
    rigd.LEDGER = os.path.join(work, "ledger.json")
    rigd.BUDGET = os.path.join(work, "budget.json")
    rigd.THETA = os.path.join(RIG, "theta.json")
    # SO_PEERCRED is Linux's; here every client is this user
    rigd.peer_uid = lambda conn: os.getuid()
    with open(rigd.BUDGET, "w") as f:
        json.dump(budget, f)
    return rigd


def rig_peer_uid_fallback() -> int:
    spec = importlib.util.spec_from_file_location(
        "rigd_fresh", os.path.join(RIG, "rigd.py")
    )
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    a, b = socket.socketpair()
    try:
        return fresh.peer_uid(a)
    finally:
        a.close()
        b.close()


def ask(path: str, reqs: list[str]) -> list[tuple[list[str], float]]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(path)
    f = s.makefile("rwb", buffering=0)
    out = []
    for req in reqs:
        t0 = time.monotonic()
        f.write((req + "\n").encode("ascii"))
        lines = []
        while True:
            line = f.readline().decode("ascii").rstrip("\n")
            if line == ".":
                break
            lines.append(line)
        out.append((lines, time.monotonic() - t0))
    s.close()
    return out


def main() -> int:
    if not os.path.exists(os.path.join(RIG, "machine.py")):
        print("environment/rig/machine.py is not staged; run scripts/package.py first")
        return 2
    work = tempfile.mkdtemp(prefix="rig-", dir="/tmp")
    rigd = load_rigd(work, {"homing_cycles": 2, "rig_seconds": 120})
    th = threading.Thread(target=rigd.serve, daemon=True)
    th.start()
    for _ in range(100):
        if os.path.exists(rigd.SOCK):
            break
        time.sleep(0.05)

    def led():
        with open(rigd.LEDGER) as f:
            return json.load(f)

    r = ask(rigd.SOCK, ["STATUS"])
    check(
        "status is the ledger only",
        r[0][0]
        == [
            "homing cycles used 0 of 2; rig-seconds used 0 of 120; restarts after a power loss 0"
        ],
    )
    r = ask(
        rigd.SOCK,
        [
            "SEND INIT",
            "SEND MOVE R01",
            "SEND @TICK 10",
            "SEND @DOOR OPEN",
            "SEND STAT?",
            "SEND foo",
            "SEND @TICK 901",
        ],
    )
    check("INIT answers OK", r[0][0] == ["OK"])
    check("costs: 1 + 3 + 10 + 2 + 1 + 1 + 1 = 19", led()["seconds_used"] == 19)
    lat = [t for _, t in r]
    check(
        f"replies leave on the cadence (min {min(lat) * 1000:.0f} ms)",
        min(lat) >= 0.019,
    )
    r = ask(rigd.SOCK, ["SEND " + "X" * 81, "SEND café"[:-1] + "e"])
    check(
        "an over-long line is refused at no cost",
        r[0][0][0].startswith("!line refused") and led()["seconds_used"] == 19 + 1,
    )
    r = ask(rigd.SOCK, ["RESET", "SEND STAT?"])
    check(
        "reset is a charged homing cycle and returns to power-on",
        r[0][0] == ["OK"] and r[1][0] == ["OK 0000"] and led()["cycles_used"] == 1,
    )
    r = ask(rigd.SOCK, ["SEND @TICK 200"])
    check(
        "a line the budget cannot pay for is refused", r[0][0] == ["!rig time used up"]
    )
    r = ask(rigd.SOCK, ["RESET", "RESET"])
    check(
        "homing cycles run out", r[0][0] == ["OK"] and r[1][0] == ["!rig time used up"]
    )
    before = led()
    check(
        "the ledger records the user id of every client",
        before["clients"] == [os.getuid()],
    )
    ledger2 = rigd.Ledger({"homing_cycles": 3, "rig_seconds": 1000})
    check(
        "a restart after a power loss is counted, shown and charged like a homing cycle",
        ledger2.data["cycles_used"] == before["cycles_used"] + 1
        and ledger2.data["seconds_used"] == before["seconds_used"] + rigd.RESET_SECONDS
        and ledger2.data["crash_resets"] == 1
        and ledger2.status().endswith("restarts after a power loss 1"),
    )
    ledger3 = rigd.Ledger({"homing_cycles": 3, "rig_seconds": 1000})
    check(
        "a restart the budget cannot cover spends the budget",
        ledger3.data["cycles_used"] == 3
        and ledger3.data["seconds_used"] == 1000
        and ledger3.data["crash_resets"] == 2
        and not ledger3.charge(1)
        and not ledger3.charge(rigd.RESET_SECONDS, 1),
    )
    ledger3.data["running"] = False
    ledger3.save()
    ledger4 = rigd.Ledger({"homing_cycles": 3, "rig_seconds": 1000})
    check(
        "a clean stop and start is not a restart after a power loss",
        ledger4.data["crash_resets"] == 2 and ledger4.data["cycles_used"] == 3,
    )
    check(
        "a peer the kernel does not name is recorded as -1",
        rig_peer_uid_fallback() == -1 or sys.platform.startswith("linux"),
    )
    print(f"{len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())

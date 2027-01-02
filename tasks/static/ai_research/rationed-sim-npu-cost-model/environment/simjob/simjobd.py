"""The simulator job service.

Listens on /run/simjob/sock as the `simjob` user. Each request is one JSON line; each reply is one
JSON line. A job is a (kernel, schedule) pair: the service checks it with wr2kit, charges the
team's allowance in the ledger before running it, runs the timing model, and settles the charge
afterwards. A job whose canonical form was run (or refused) before is answered from the ledger at
no charge.

Allowance: ALLOWANCE_CYCLES simulated cycles and ALLOWANCE_JOBS jobs, whichever runs out first.
A job is charged its simulated cycles, at least MIN_CHARGE; a refused (illegal) job is charged
MIN_CHARGE; a job that passes JOB_CAP is stopped and charged JOB_CAP; a job the service itself
fails to run is charged no cycles but counts as a job. Refusals for an exhausted allowance are
decided on settled charges: a request that only jobs still running stand in the way of waits for
them to settle. The ledger is append-only, fsynced on every entry, and read back on start; if it
cannot be written, jobs are refused.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import resource
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, "/opt/simjob")

import wr2kit
from card import card

SOCKET_DIR = "/run/simjob"
SOCKET = SOCKET_DIR + "/sock"
LEDGER = "/var/lib/simjob/ledger.jsonl"
ARCHSIM = "/opt/archsim/archsim"
ALLOWANCE_CYCLES = 800_000_000
ALLOWANCE_JOBS = 400
MIN_CHARGE = 1_500_000
JOB_CAP = 40_000_000
MAX_REQUEST = 1 << 20
MAX_CONNECTIONS = 64
RUNNERS = threading.BoundedSemaphore(4)
KEPT = (
    "ok",
    "stopped",
    "refused",
)  # outcomes a repeat of the same job is answered from


class Ledger:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.settled = threading.Condition(self.lock)
        self.cycles = 0
        self.jobs = 0
        self.results: dict[str, dict] = {}
        self.history: list[dict] = []
        self.pending: dict[int, int] = {}
        self.broken = False
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            lines = []
        reserved: dict[int, int] = {}
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue  # a torn last line from a crash: its job stays charged at its reservation
            if e.get("t") == "charge":
                self.jobs = max(self.jobs, e["job"])
                reserved[e["job"]] = e["reserved"]
                self.cycles += e["reserved"]
            elif e.get("t") == "settle":
                if e["job"] in reserved:
                    self.cycles += e["charged"] - reserved.pop(e["job"])
                self.history.append(e)
                if e.get("outcome") in KEPT and e.get("key"):
                    self.results[e["key"]] = e

    def _append(self, entry: dict) -> None:
        data = (json.dumps(entry, separators=(",", ":")) + "\n").encode()
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            if os.write(fd, data) != len(data):
                raise OSError("short write")
            os.fsync(fd)
        finally:
            os.close(fd)

    def status(self) -> dict:
        return {
            "remaining_cycles": max(0, ALLOWANCE_CYCLES - self.cycles),
            "remaining_jobs": max(0, ALLOWANCE_JOBS - self.jobs),
            "used_cycles": self.cycles,
            "used_jobs": self.jobs,
        }

    def reserve(self, key: str) -> tuple[int, int] | dict:
        """Charge a job before it runs. Returns (job, reserved) or a reply dict."""
        with self.lock:
            while True:
                if self.broken:
                    return {"error": "the ledger cannot be written; jobs are refused"}
                if key in self.results:
                    prior = self.results[key]
                    reply = {"repeat_of": prior["job"], "charged": 0}
                    if prior["outcome"] == "ok":
                        reply["cycles"] = prior["cycles"]
                    elif prior["outcome"] == "stopped":
                        reply["stopped"] = "cap"
                    else:
                        reply["refused"] = prior.get("reason")
                        reply["detail"] = prior.get("detail")
                    reply.update(self.status())
                    return reply
                in_flight = sum(self.pending.values())
                left = ALLOWANCE_CYCLES - (
                    self.cycles - in_flight
                )  # on settled charges
                if self.jobs >= ALLOWANCE_JOBS or left < MIN_CHARGE:
                    reply = {"error": "the allowance is used up"}
                    reply.update(self.status())
                    return reply
                want = min(JOB_CAP, left)
                if in_flight == 0 or ALLOWANCE_CYCLES - self.cycles >= want:
                    break
                # only reservations of running jobs stand in the way: wait for them to settle
                self.settled.wait(timeout=5)
            job = self.jobs + 1
            reserved = want
            try:
                self._append(
                    {
                        "t": "charge",
                        "job": job,
                        "reserved": reserved,
                        "at": round(time.time(), 3),
                    }
                )
            except OSError:
                self.broken = True
                return {"error": "the ledger cannot be written; jobs are refused"}
            self.jobs = job
            self.cycles += reserved
            self.pending[job] = reserved
            return job, reserved

    def settle(
        self,
        job: int,
        key: str,
        outcome: str,
        charged: int,
        cycles: int | None,
        extra: dict,
    ) -> dict:
        with self.lock:
            reserved = self.pending.pop(job)
            entry = {
                "t": "settle",
                "job": job,
                "key": key,
                "outcome": outcome,
                "charged": charged,
            }
            if cycles is not None:
                entry["cycles"] = cycles
            entry.update(extra)
            entry["at"] = round(time.time(), 3)
            try:
                self._append(entry)
            except OSError:
                self.broken = True
                self.pending[job] = reserved
                return {
                    "job": job,
                    "error": "the ledger cannot be written; jobs are refused",
                }
            self.cycles += charged - reserved
            self.settled.notify_all()
            self.history.append(entry)
            if outcome in KEPT:
                self.results[key] = entry
            reply = {"job": job, "charged": charged}
            if outcome == "ok":
                reply["cycles"] = cycles
            elif outcome == "stopped":
                reply["stopped"] = "cap"
            elif outcome == "refused":
                reply["refused"] = extra["reason"]
                reply["detail"] = extra["detail"]
            elif outcome == "exhausted":
                reply["error"] = "the allowance ran out during this job"
            elif outcome == "failed":
                reply["error"] = "the simulator did not answer; no cycles were charged"
            reply.update(self.status())
            return reply


def run_model(text: str) -> str:
    with RUNNERS:
        out = subprocess.run(
            [ARCHSIM],
            input=text,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            env={"PATH": "/usr/bin:/bin"},
            cwd="/",
        )
    return out.stdout.strip()


def handle_run(ledger: Ledger, req: dict) -> dict:
    kernel, schedule = req.get("kernel"), req.get("schedule")
    reason = detail = None
    plan = None
    key = ""
    try:
        k = wr2kit.normalise_kernel(kernel)
        try:
            s = wr2kit.normalise_schedule(k, schedule)
            key = hashlib.sha256(wr2kit.canonical_text(k, s).encode()).hexdigest()
            plan = wr2kit.lower(k, s)
        except wr2kit.ScheduleError as e:
            reason, detail = e.reason, e.detail
    except wr2kit.KernelError as e:
        reason, detail = "kernel-invalid", str(e)
    except (
        TypeError,
        KeyError,
        IndexError,
        ValueError,
        AttributeError,
        OverflowError,
        ZeroDivisionError,
        RecursionError,
    ):
        reason, detail = "kernel-invalid", "the kernel or schedule is malformed"
    if not key:
        blob = json.dumps(
            {"kernel": kernel, "schedule": schedule}, sort_keys=True, default=str
        )
        key = "x" + hashlib.sha256(blob.encode()).hexdigest()
    got = ledger.reserve(key)
    if isinstance(got, dict):
        return got
    job, reserved = got
    try:
        return run_reserved(ledger, job, reserved, key, plan, reason, detail)
    except Exception:  # noqa: BLE001 - a charged job is always settled, whatever failed
        # a fault of the service itself: the reservation is returned in full
        with ledger.lock:
            open_job = job in ledger.pending
        if open_job:
            return ledger.settle(job, key, "failed", 0, None, {})
        return {"job": job, "error": "the service could not finish this job"}


def run_reserved(
    ledger: Ledger,
    job: int,
    reserved: int,
    key: str,
    plan,
    reason: str | None,
    detail: str | None,
) -> dict:
    if plan is None:
        return ledger.settle(
            job,
            key,
            "refused",
            min(MIN_CHARGE, reserved),
            None,
            {"reason": reason, "detail": detail},
        )
    try:
        out = run_model(card(plan))
    except (subprocess.SubprocessError, OSError):
        out = ""
    if out == "cap":
        if reserved < JOB_CAP:
            return ledger.settle(job, key, "exhausted", reserved, None, {})
        return ledger.settle(job, key, "stopped", JOB_CAP, None, {})
    if not out.isdigit():
        # the model did not answer: the reservation is returned in full
        return ledger.settle(job, key, "failed", 0, None, {})
    cycles = int(out)
    if cycles > reserved:
        return ledger.settle(job, key, "exhausted", reserved, None, {})
    return ledger.settle(job, key, "ok", max(MIN_CHARGE, cycles), cycles, {})


def handle(ledger: Ledger, req: dict) -> dict:
    op = req.get("op")
    if op == "run":
        return handle_run(ledger, req)
    if op == "status":
        with ledger.lock:
            return ledger.status()
    if op == "history":
        limit = req.get("limit", 50)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 5000
        ):
            limit = 50
        with ledger.lock:
            rows = ledger.history[-limit:]
            return {
                "jobs": [
                    {k: v for k, v in e.items() if k not in ("t", "key")} for e in rows
                ]
            }
    return {"error": "op is run, status or history"}


def serve_one(
    ledger: Ledger, conn: socket.socket, slots: threading.BoundedSemaphore
) -> None:
    try:
        conn.settimeout(600)
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) > MAX_REQUEST:
                conn.sendall(b'{"error": "the request is too large"}\n')
                return
        line = buf.split(b"\n", 1)[0]
        try:
            req = json.loads(line)
        except (ValueError, RecursionError):
            req = None
        if not isinstance(req, dict):
            conn.sendall(b'{"error": "a request is one JSON object on one line"}\n')
            return
        try:
            reply = handle(ledger, req)
        except RecursionError:
            reply = {"error": "the request is too deeply nested"}
        except Exception:  # noqa: BLE001 - every request gets a reply
            reply = {"error": "the request could not be handled"}
        conn.sendall((json.dumps(reply) + "\n").encode())
    except OSError:
        pass
    finally:
        conn.close()
        slots.release()


def harden() -> None:
    try:
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE, 0
    except (OSError, AttributeError):
        pass
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def main() -> int:
    harden()
    ledger = Ledger(LEDGER)
    try:
        os.unlink(SOCKET)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCKET)
    os.chmod(SOCKET, 0o666)
    srv.listen(128)
    slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
    while True:
        conn, _ = srv.accept()
        if not slots.acquire(timeout=30):
            conn.close()
            continue
        threading.Thread(
            target=serve_one, args=(ledger, conn, slots), daemon=True
        ).start()


if __name__ == "__main__":
    sys.exit(main())

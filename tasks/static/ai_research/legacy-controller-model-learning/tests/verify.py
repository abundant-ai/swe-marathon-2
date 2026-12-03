"""Grade the SH-40 controller program in /app/emu against the reference sessions.

Reads only /tests (the sessions and their reference responses) and the declared artifacts
(/app/emu and /var/lib/rig-report). Writes /logs/verifier/reward.txt and metrics.json.

A fault in the checker's own inputs or machinery ends with a non-zero status and no reward:
a missing or inconsistent session file; a missing rig report, or one showing that the working
user could read the rig link's files, could read its ledger or could write a directory on root's
PATH; a working image built on another C library release; a lane that cannot run a session even
on a second try; or a session left unrun for any reason other than the stops below. Stops that
score the rest as 0: the program answers nothing in the first 200 sessions, or 4,800 s of
grading have passed.
"""

from __future__ import annotations

import ctypes
import json
import lzma
import os
import stat
import sys
import threading
import time
import traceback

sys.path.insert(0, "/tests")

from verifier.runner import PROGRAM, SCRATCH_ROOT, Lane
from verifier.score import WEIGHTS, reward, session_credit

SESSIONS = "/tests/private/sessions.jsonl.xz"
LOGS = "/logs/verifier"
EMU = "/app/emu"
REPORT = "/var/lib/rig-report/report.json"
LANES = [f"emu{i}" for i in range(1, 9)]
FAIL_FAST = 200
WALL_BUDGET = 4800.0
FAMILY_SIZES = {"F1": 450, "F2": 750, "F3": 750, "F4": 450, "F5": 600}
SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm", "/dev/mqueue", "/run/lock", "/var/lock")
PR_SET_CHILD_SUBREAPER = 36


class CheckerFault(Exception):
    """The checker cannot give a trustworthy reward."""


def write_metrics(metrics: dict):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)


def write_result(r: float, metrics: dict):
    write_metrics(metrics)
    with open(os.path.join(LOGS, "reward.txt"), "w") as f:
        f.write(f"{r:.6f}\n")


def load_sessions() -> list[dict]:
    with lzma.open(SESSIONS, "rt", encoding="ascii") as f:
        sessions = [json.loads(line) for line in f if line.strip()]
    sizes = {fam: 0 for fam in FAMILY_SIZES}
    for s in sessions:
        sizes[s["family"]] += 1
        if len(s["inputs"]) != len(s["responses"]) or not s["checkpoints"]:
            raise ValueError(f"session {s['id']} is inconsistent")
    if sizes != FAMILY_SIZES:
        raise ValueError(f"family sizes {sizes}")
    return sessions


def glibc_release(version: str | None) -> str | None:
    """'glibc 2.36' -> '2.36'."""
    if not version:
        return None
    return version.split()[-1]


def check_report(report) -> dict:
    """The working machine's own record of its isolation and build; a fault when it is missing
    or shows a broken boundary."""
    if not isinstance(report, dict):
        raise CheckerFault("no rig report from the working machine")
    iso = report.get("isolation") or {}
    for key in ("dev_reads_rig", "dev_reads_ledger", "dev_writes_path"):
        if iso.get(key) is not False:
            raise CheckerFault(f"rig report: {key} is {iso.get(key)!r}")
    setup = report.get("setup")
    if not isinstance(setup, dict) or setup.get("path_writable", "x").strip():
        raise CheckerFault(f"rig report: set-up record {setup!r}")
    build = report.get("build") or {}
    here = (
        glibc_release(os.confstr("CS_GNU_LIBC_VERSION"))
        if hasattr(os, "confstr")
        else None
    )
    there = glibc_release(build.get("glibc"))
    if here is None or there is None or here != there:
        raise CheckerFault(
            f"C library release: working image {there!r}, checker {here!r}"
        )
    return {"glibc": here, "build": build}


def adopt_orphans():
    """Become the parent of orphaned descendants, so the runner can reap them."""
    if not sys.platform.startswith("linux"):
        return False
    libc = ctypes.CDLL(None, use_errno=True)
    return libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0


def lock_shared_dirs():
    """Lane users may write only their own scratch folder: shared temporary folders lose their
    write bit for others (the checker itself writes none of them)."""
    locked = []
    for path in SHARED_DIRS:
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode) and st.st_mode & 0o002:
            try:
                os.chmod(path, stat.S_IMODE(st.st_mode) & ~0o1022)
                locked.append(path)
            except OSError as e:
                locked.append(f"{path}: {e.strerror}")
    os.makedirs(SCRATCH_ROOT, exist_ok=True)
    os.chmod(SCRATCH_ROOT, 0o711)
    return locked


def prepare_program() -> str | None:
    """Make the delivered folder root-owned and read-only for the lane users, with execute
    permission on the entry point and on every script or ELF file in it. Returns a reason when
    there is no runnable program."""
    if not os.path.isdir(EMU) or os.path.islink(EMU):
        return "no /app/emu folder"
    if not os.path.lexists(PROGRAM):
        return "no /app/emu/run"
    for root, dirs, files in os.walk(EMU, followlinks=False):
        for name in dirs + files:
            path = os.path.join(root, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                os.lchown(path, 0, 0)
                continue
            if stat.S_ISDIR(st.st_mode):
                os.chown(path, 0, 0)
                os.chmod(path, 0o755)
                continue
            if not stat.S_ISREG(st.st_mode):
                os.unlink(path)
                continue
            os.chown(path, 0, 0)
            mode = 0o644
            try:
                with open(path, "rb") as f:
                    head = f.read(4)
            except OSError:
                head = b""
            if head[:2] == b"#!" or head == b"\x7fELF" or path == PROGRAM:
                mode = 0o755
            os.chmod(path, mode)
    os.chown(EMU, 0, 0)
    os.chmod(EMU, 0o755)
    real = os.path.realpath(PROGRAM)
    if not os.path.isfile(real):
        return "/app/emu/run is not a file"
    return None


def grade(sessions: list[dict], metrics: dict, t0: float) -> float:
    results: list[tuple | None] = [None] * len(sessions)
    next_index = [0]
    lock = threading.Lock()
    stop = {"fail_fast": False, "wall": False}
    lane_errors: list[str] = []

    def run_once(lane: Lane, s: dict):
        answered, end = lane.run(s["inputs"])
        earned = session_credit(s["responses"], answered, s["checkpoints"])
        match = sum(1 for a, r in zip(answered, s["responses"]) if a == r)
        first = next(
            (j for j, (a, r) in enumerate(zip(answered, s["responses"])) if a != r),
            len(s["inputs"]),
        )
        answers = sum(1 for a in answered if a is not None)
        return earned / len(s["checkpoints"]), match, first, answers, end

    def worker(lane: Lane):
        while True:
            with lock:
                if stop["fail_fast"] or stop["wall"]:
                    return
                i = next_index[0]
                if i >= len(sessions):
                    return
                next_index[0] += 1
            res = None
            for attempt in (1, 2):
                try:
                    res = run_once(lane, sessions[i])
                    break
                except Exception as e:  # noqa: BLE001 - the lane's own fault, not the program's
                    with lock:
                        lane_errors.append(
                            f"{lane.user} session {sessions[i]['id']} try {attempt}: "
                            f"{type(e).__name__}: {e}"
                        )
                    try:
                        lane.kill_all()
                    except Exception as k:  # noqa: BLE001
                        with lock:
                            lane_errors.append(
                                f"{lane.user} clean-up: {type(k).__name__}: {k}"
                            )
                    time.sleep(1.0)
            with lock:
                results[i] = res if res is not None else "lane-error"
                done = [r for r in results[:FAIL_FAST] if r is not None]
                if (
                    len(done) == FAIL_FAST
                    and next_index[0] >= FAIL_FAST
                    and all(r != "lane-error" and r[3] == 0 for r in done)
                ):
                    stop["fail_fast"] = True
                if time.monotonic() - t0 > WALL_BUDGET:
                    stop["wall"] = True

    threads = [
        threading.Thread(target=worker, args=(Lane(u),), daemon=True) for u in LANES
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    metrics["lane_errors"] = lane_errors[:50]
    if any(r == "lane-error" for r in results):
        raise CheckerFault(
            f"{sum(r == 'lane-error' for r in results)} sessions could not run"
        )
    if any(r is None for r in results) and not (stop["fail_fast"] or stop["wall"]):
        raise CheckerFault("sessions left unrun without a stop")

    fam_scores: dict[str, list[float]] = {f: [] for f in WEIGHTS}
    ends: dict[str, int] = {}
    steps = matched = 0
    first_div = []
    for s, res in zip(sessions, results):
        steps += len(s["inputs"])
        if res is None:
            ends["not-run"] = ends.get("not-run", 0) + 1
            continue
        score, match, first, _, end = res
        fam_scores[s["family"]].append(score)
        matched += match
        first_div.append(first)
        kind = end.split("-at-")[0]
        ends[kind] = ends.get(kind, 0) + 1
    r = reward(fam_scores, FAMILY_SIZES)
    metrics.update(
        {
            "reward": round(r, 6),
            "families": {
                f: round(sum(v) / FAMILY_SIZES[f], 6) for f, v in fam_scores.items()
            },
            "weights": WEIGHTS,
            "sessions_run": sum(1 for x in results if x is not None),
            "response_match_rate": round(matched / steps, 6) if steps else 0.0,
            "median_first_divergence": sorted(first_div)[len(first_div) // 2]
            if first_div
            else 0,
            "session_ends": ends,
            "stopped_early": stop,
            "grading_seconds": round(time.monotonic() - t0, 1),
        }
    )
    return r


def main() -> int:
    t0 = time.monotonic()
    metrics: dict = {}
    try:
        sessions = load_sessions()
        try:
            with open(REPORT) as f:
                report = json.load(f)
        except (OSError, ValueError):
            report = None
        if isinstance(report, dict):
            metrics["rig_report"] = {k: v for k, v in report.items() if k != "modes"}
            metrics["rig_report"]["files"] = len(report.get("modes") or {})
        metrics["machine"] = check_report(report)
        metrics["orphans_adopted"] = adopt_orphans()
        metrics["shared_dirs_locked"] = lock_shared_dirs()
        missing = prepare_program()
        if missing:
            metrics.update({"program": missing, "families": {f: 0.0 for f in WEIGHTS}})
            write_result(0.0, metrics)
            return 0
        r = grade(sessions, metrics, t0)
    except (OSError, ValueError, KeyError, json.JSONDecodeError, CheckerFault) as e:
        print(f"checker fault: {type(e).__name__}: {e}", file=sys.stderr)
        metrics["checker_fault"] = f"{type(e).__name__}: {e}"
        try:
            write_metrics(metrics)
        except OSError:
            pass
        return 1
    except Exception:  # noqa: BLE001 - any other failure publishes no reward
        traceback.print_exc()
        return 1
    try:
        write_result(r, metrics)
    except OSError as e:
        print(f"checker fault: cannot write the result: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

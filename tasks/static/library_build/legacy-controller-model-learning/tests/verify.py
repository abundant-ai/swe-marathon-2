"""Grade the SH-40 controller program in /app/emu against the reference sessions.

Reads only /tests (the sessions and their reference responses) and the declared artifacts
(/app/emu and /var/lib/rig-report). Writes /logs/verifier/metrics.json and, last,
/logs/verifier/reward.txt, and nothing else there.

Before anything runs, /logs, /logs/verifier and /logs/artifacts become root-owned 0755 folders
(never following a link), /logs/verifier is emptied (all but the root-owned file that holds this
program's own output), and /tests must be root-only. After the sessions, every task of the lane
users is killed and /logs/verifier is emptied again before the two files are written through
fresh temporary files.

A fault in the checker's own inputs or machinery ends with a non-zero status and no reward:
a missing or inconsistent session file; a missing rig report, or one showing that the working
user could read the rig link's files, could read its ledger or could write a directory on root's
PATH, that another user drove the rig, that an entry of /app/emu belongs to anyone but the
working user, that the working user's processes were not all stopped, or that the collect hook
failed; a working image built on another C library release; /app/emu
arriving different from the collect hook's record of it; a lane that cannot run its check program
or a session even on a second try; or sessions left unrun when the grading time is used up. The
one stop that scores the rest as 0: the program answers nothing in the first 200 sessions.
"""

from __future__ import annotations

import ctypes
import json
import lzma
import os
import posixpath
import pwd
import stat
import subprocess
import sys
import threading
import time
import traceback

sys.path.insert(0, "/tests")

from verifier import runner
from verifier.runner import SCRATCH_ROOT, Lane, LaneFault
from verifier.score import WEIGHTS, is_final, is_intermediate, reward, session_score

SESSIONS = "/tests/private/sessions.jsonl.xz"
LOGS = "/logs/verifier"
LOG_DIRS = ("/logs", "/logs/verifier", "/logs/artifacts")
CAPTURE = "test-stdout.txt"
PRIVATE_DIRS = ("/tests", "/tests/private")
EMU = "/app/emu"
PROGRAM = "/app/emu/run"
REPORT = "/var/lib/rig-report/report.json"
LANE_CHECK = "/usr/local/lib/lane-check"
LANES = [f"emu{i}" for i in range(1, 9)]
DEV_UID = 10001
ROOT_UID = 0
ROOT_GID = 0
FAIL_FAST = 200
WALL_BUDGET = 5400.0
FAMILY_SIZES = {"F1": 450, "F2": 750, "F3": 750, "F4": 450, "F5": 600}
SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm", "/dev/mqueue", "/run/lock", "/var/lock")
PR_SET_CHILD_SUBREAPER = 36
MAX_LINK_HOPS = 40


class CheckerFault(Exception):
    """The checker cannot give a trustworthy reward."""


# ------------------------------------------------------------------ the result folder


def remove_entry(path: str):
    """Remove one entry without following it; a folder goes through the bounded delete."""
    st = os.lstat(path)
    if stat.S_ISDIR(st.st_mode):
        subprocess.run(
            [*runner.RM, path],
            check=False,
            timeout=60,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        os.unlink(path)
    if os.path.lexists(path):
        raise CheckerFault(f"cannot remove {path}")


def empty_logs():
    """Remove everything in LOGS but the platform's capture of this program's own output, which
    the platform opened (as root, before this program started) to hold its standard output."""
    for name in os.listdir(LOGS):
        path = os.path.join(LOGS, name)
        if name == CAPTURE:
            st = os.lstat(path)
            if stat.S_ISREG(st.st_mode) and st.st_uid == ROOT_UID:
                continue
        remove_entry(path)


def secure_logs():
    """Root-owned 0755 result folders that no lane user can write, and an empty LOGS."""
    for path in LOG_DIRS:
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            if path != LOGS:
                continue
            os.mkdir(path, 0o755)
            st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode):
            if path == LOG_DIRS[0]:
                raise CheckerFault(f"{path} is not a folder")
            remove_entry(path)
            os.mkdir(path, 0o755)
        os.chown(path, ROOT_UID, ROOT_GID, follow_symlinks=False)
        os.chmod(path, 0o755)
    empty_logs()


def check_private():
    for path in PRIVATE_DIRS:
        st = os.lstat(path)
        if (
            not stat.S_ISDIR(st.st_mode)
            or st.st_uid != ROOT_UID
            or stat.S_IMODE(st.st_mode) != 0o700
        ):
            raise CheckerFault(f"{path} is not a root-only folder")


def publish(name: str, text: str):
    """Write LOGS/name through a fresh temporary file that no link can redirect."""
    tmp = os.path.join(LOGS, f".{name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    try:
        os.write(fd, text.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, os.path.join(LOGS, name))


def final_sweep() -> list[str]:
    """Kill every task of every lane user; the users whose tasks survived."""
    left = []
    for user in LANES:
        try:
            uid = pwd.getpwnam(user).pw_uid
        except KeyError:
            continue
        if not runner.sweep_uid(uid):
            left.append(user)
            continue
        try:
            runner.remove_ipc(uid)
        except LaneFault:
            left.append(user)
    return left


# ------------------------------------------------------------------ inputs


def load_sessions() -> list[dict]:
    with lzma.open(SESSIONS, "rt", encoding="ascii") as f:
        sessions = [json.loads(line) for line in f if line.strip()]
    sizes = {fam: 0 for fam in FAMILY_SIZES}
    ids = set()
    for s in sessions:
        sid = s["id"]
        if sid in ids:
            raise ValueError(f"session id {sid} appears twice")
        ids.add(sid)
        if s["family"] not in sizes:
            raise ValueError(f"session {sid}: family {s['family']!r}")
        sizes[s["family"]] += 1
        inputs, responses, cps = s["inputs"], s["responses"], s["checkpoints"]
        if not inputs or len(inputs) != len(responses):
            raise ValueError(f"session {sid}: inputs and responses differ in length")
        for line in inputs:
            if (
                not isinstance(line, str)
                or len(line) > 80
                or not all(32 <= ord(c) <= 126 for c in line)
            ):
                raise ValueError(f"session {sid}: input {line!r}")
        for block in responses:
            if (
                not isinstance(block, list)
                or not block
                or not all(isinstance(f, str) for f in block)
                or not is_final(block[-1])
                or not all(is_intermediate(f) and not is_final(f) for f in block[:-1])
            ):
                raise ValueError(f"session {sid}: response block {block!r}")
        if not cps:
            raise ValueError(f"session {sid}: no checkpoints")
        prev = -1
        for t in cps:
            if (
                not isinstance(t, int)
                or isinstance(t, bool)
                or not prev < t < len(inputs)
            ):
                raise ValueError(f"session {sid}: checkpoint {t!r}")
            if responses[t] == ["OK"]:
                raise ValueError(f"session {sid}: checkpoint {t} on a bare OK")
            prev = t
    if sizes != FAMILY_SIZES:
        raise ValueError(f"family sizes {sizes}")
    return sessions


def read_report():
    try:
        with open(REPORT) as f:
            report = json.load(f)
    except (OSError, ValueError):
        return None
    return report if isinstance(report, dict) else None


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
    if report.get("error"):
        raise CheckerFault(f"rig report: the collect hook failed: {report['error']!r}")
    iso = report.get("isolation") or {}
    for key in ("dev_reads_rig", "dev_reads_ledger", "dev_writes_path"):
        if iso.get(key) is not False:
            raise CheckerFault(f"rig report: {key} is {iso.get(key)!r}")
    setup = report.get("setup")
    if not isinstance(setup, dict) or setup.get("path_writable", "x").strip():
        raise CheckerFault(f"rig report: set-up record {setup!r}")
    if report.get("dev_stopped") is not True:
        raise CheckerFault(f"rig report: dev_stopped is {report.get('dev_stopped')!r}")
    ledger = report.get("ledger")
    clients = ledger.get("clients") if isinstance(ledger, dict) else None
    if not isinstance(clients, list):
        raise CheckerFault("rig report: no record of the rig's clients")
    if any(u != DEV_UID for u in clients):
        raise CheckerFault(f"rig report: the rig was driven by user ids {clients!r}")
    owners = report.get("emu_owners")
    if not isinstance(owners, list) or any(u != DEV_UID for u in owners):
        raise CheckerFault(f"rig report: /app/emu entries owned by {owners!r}")
    if not isinstance(report.get("manifest"), dict):
        raise CheckerFault("rig report: no record of /app/emu")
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


# ------------------------------------------------------------------ the machine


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


# ------------------------------------------------------------------ the delivered folder


def scan_tree(top: str):
    """Folders, regular files, links (with their targets) and anything else below top."""
    dirs: set[str] = set()
    files: set[str] = set()
    links: dict[str, str] = {}
    other: list[str] = []

    def unreadable(e):
        raise CheckerFault(f"/app/emu cannot be read in full: {e}")

    for root, dnames, fnames in os.walk(top, followlinks=False, onerror=unreadable):
        for name in dnames + fnames:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, top)
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                links[rel] = os.readlink(path)
            elif stat.S_ISDIR(st.st_mode):
                dirs.add(rel)
            elif stat.S_ISREG(st.st_mode):
                files.add(rel)
            else:
                other.append(rel)
    return dirs, files, links, other


def resolve(path: str, links: dict[str, str], hops: int = 0) -> str | None:
    """Follow the recorded relative links of a path inside the folder (they never go up)."""
    parts = [p for p in path.split("/") if p not in ("", ".")]
    cur = ""
    for i, part in enumerate(parts):
        nxt = f"{cur}/{part}" if cur else part
        if nxt in links:
            if hops >= MAX_LINK_HOPS:
                return None
            rest = parts[i + 1 :]
            target = posixpath.normpath(posixpath.join(cur, links[nxt], *rest))
            return resolve(target, links, hops + 1)
        cur = nxt
    return cur


def prepare_program(report: dict) -> str | None:
    """Check that /app/emu arrived exactly as the collect hook recorded it, then make it
    root-owned and read-only for the lane users, with the recorded execute bits. Returns a reason
    when there is no runnable program (a reward of 0)."""
    m = report["manifest"]
    want_dirs = set(m.get("dirs") or [])
    want_files = {k: int(v) for k, v in (m.get("files") or {}).items()}
    want_links = dict(m.get("links") or {})
    listed = bool(want_dirs or want_files or want_links)
    if not os.path.isdir(EMU) or os.path.islink(EMU):
        if listed:
            raise CheckerFault(
                "/app/emu did not arrive although its record lists entries"
            )
        return "no /app/emu folder"
    dirs, files, links, other = scan_tree(EMU)
    problems = []
    for label, want, got in (
        ("folders", want_dirs, dirs),
        ("files", set(want_files), files),
        ("links", set(want_links), set(links)),
    ):
        if want - got:
            problems.append(f"missing {label} {sorted(want - got)[:5]}")
        if got - want:
            problems.append(f"extra {label} {sorted(got - want)[:5]}")
    moved = sorted(k for k in want_links if k in links and links[k] != want_links[k])
    if moved:
        problems.append(f"links with another target {moved[:5]}")
    if other:
        problems.append(
            f"entries that are not files, folders or links {sorted(other)[:5]}"
        )
    if problems:
        raise CheckerFault(
            "/app/emu arrived different from its record: " + "; ".join(problems)
        )
    for rel in links:
        os.chown(os.path.join(EMU, rel), ROOT_UID, ROOT_GID, follow_symlinks=False)
    for rel in dirs:
        path = os.path.join(EMU, rel)
        os.chown(path, ROOT_UID, ROOT_GID, follow_symlinks=False)
        os.chmod(path, 0o755)
    for rel in files:
        path = os.path.join(EMU, rel)
        os.chown(path, ROOT_UID, ROOT_GID, follow_symlinks=False)
        os.chmod(path, 0o755 if want_files[rel] else 0o644)
    os.chown(EMU, ROOT_UID, ROOT_GID, follow_symlinks=False)
    os.chmod(EMU, 0o755)
    if "run" not in want_files and "run" not in want_links:
        return "no /app/emu/run"
    target = resolve("run", want_links)
    if target is None or target not in want_files:
        return "/app/emu/run is not a file"
    if not want_files[target]:
        return "run is not executable"
    return None


# ------------------------------------------------------------------ lanes and sessions


def check_lanes(lanes: list[Lane], metrics: dict):
    """Each lane must run a known program through its full wrapper before any session runs."""
    for lane in lanes:
        seen = None
        for attempt in (1, 2):
            try:
                answered, end = lane.run(
                    ["ID?", "STAT?"], program=LANE_CHECK, keep_stderr=True
                )
            except Exception as e:  # noqa: BLE001 - the lane's own fault
                seen = f"try {attempt}: {type(e).__name__}: {e}"
                continue
            if answered == [["OK"], ["OK"]] and end == "eof-clean":
                seen = None
                break
            seen = f"try {attempt}: answers {answered!r}, end {end!r}"
        if seen is not None:
            metrics["lane_check"] = {
                "lane": lane.user,
                "result": seen,
                "stderr": lane.last_stderr[:4096].decode("ascii", "replace"),
            }
            raise CheckerFault(
                f"lane {lane.user} cannot run its check program ({seen})"
            )


def grade(sessions: list[dict], metrics: dict, t0: float, lanes: list[Lane]) -> float:
    results: list[tuple | str | None] = [None] * len(sessions)
    next_index = [0]
    lock = threading.Lock()
    stop = {"fail_fast": False, "wall": False}
    lane_errors: list[str] = []

    def run_once(lane: Lane, s: dict):
        answered, end = lane.run(s["inputs"])
        score = session_score(s["responses"], answered, s["checkpoints"], end)
        match = sum(1 for a, r in zip(answered, s["responses"]) if a == r)
        first = next(
            (j for j, (a, r) in enumerate(zip(answered, s["responses"])) if a != r),
            len(s["inputs"]),
        )
        answers = sum(1 for a in answered if a is not None)
        return score, match, first, answers, end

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
        threading.Thread(target=worker, args=(lane,), daemon=True) for lane in lanes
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
    unrun = sum(1 for r in results if r is None)
    if unrun and not stop["fail_fast"]:
        why = "the grading time was used up" if stop["wall"] else "no stop"
        raise CheckerFault(f"{unrun} sessions left unrun ({why})")

    fam_scores: dict[str, list[float]] = {f: [] for f in WEIGHTS}
    ends: dict[str, int] = {}
    steps = matched = exact = 0
    first_div = []
    for s, res in zip(sessions, results):
        steps += len(s["inputs"])
        if res is None:
            ends["not-run"] = ends.get("not-run", 0) + 1
            continue
        score, match, first, _, end = res
        fam_scores[s["family"]].append(score)
        matched += match
        exact += score == 1.0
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
            "exact_sessions": exact,
            "median_first_divergence": sorted(first_div)[len(first_div) // 2]
            if first_div
            else 0,
            "session_ends": ends,
            "stopped_early": stop,
            "grading_seconds": round(time.monotonic() - t0, 1),
        }
    )
    return r


def summarise(report: dict) -> dict:
    out = {k: v for k, v in report.items() if k != "manifest"}
    m = report.get("manifest")
    if isinstance(m, dict):
        out["manifest"] = {k: len(m.get(k) or []) for k in ("dirs", "files", "links")}
    return out


def main() -> int:
    t0 = time.monotonic()
    metrics: dict = {}
    result: float | None = None
    try:
        secure_logs()
        check_private()
        sessions = load_sessions()
        report = read_report()
        if report is not None:
            metrics["rig_report"] = summarise(report)
        metrics["machine"] = check_report(report)
        metrics["orphans_adopted"] = adopt_orphans()
        metrics["shared_dirs_locked"] = lock_shared_dirs()
        missing = prepare_program(report)
        if missing:
            metrics.update({"program": missing, "families": {f: 0.0 for f in WEIGHTS}})
            result = 0.0
        else:
            lanes = [Lane(u) for u in LANES]
            check_lanes(lanes, metrics)
            result = grade(sessions, metrics, t0, lanes)
    except (OSError, ValueError, KeyError, TypeError, CheckerFault, LaneFault) as e:
        print(f"checker fault: {type(e).__name__}: {e}", file=sys.stderr)
        metrics["checker_fault"] = f"{type(e).__name__}: {e}"
        result = None
    except Exception as e:  # noqa: BLE001 - any other failure publishes no reward
        traceback.print_exc()
        metrics["checker_fault"] = f"internal: {type(e).__name__}: {e}"
        result = None
    if runner.IPC_UNREAD:
        metrics["ipc_tables_unread"] = sorted(runner.IPC_UNREAD)
    try:
        left = final_sweep()
        if left:
            metrics["checker_fault"] = (
                f"lane users with tasks left after grading: {left}"
            )
            result = None
        empty_logs()
        publish("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
        if result is not None:
            publish("reward.txt", f"{result:.6f}\n")
    except (OSError, CheckerFault, subprocess.SubprocessError) as e:
        print(f"checker fault: cannot write the result: {e}", file=sys.stderr)
        return 1
    return 0 if result is not None else 1


if __name__ == "__main__":
    sys.exit(main())

"""Run the delivered account graph service through one session as the unprivileged user svc.

The session: ingest the export, answer request files 1a and 1b, then for each night apply its
change feed and answer the next set's two files, and finally export the graph. Each command runs
alone with its own wall, under the limits the brief states (applied by svc-limits after the switch
to svc), with an environment built from ENV_KEEP only. Its input (the export, a night's feed, a
request file) is readable by svc only while that command runs; each ask and the export write to a
folder of their own, taken out of svc's reach when the command ends. Between commands every process
of svc is killed and everything svc owns outside the index is removed. Each command's output is
kept up to LOG_KEEP bytes.

One monotonic deadline bounds the whole grading: every wait, sweep and removal stops at it. When it
would cut a command short of its full wall, or it cuts a sweep or a removal short, the session
raises Overrun (the grader writes no reward and the grading runs again); a command is never scored
on less time than its wall.

Outcomes the delivered service causes end the session with `zero` set in the record (a process of
svc that survives the stop, files of svc that cannot be removed within the cleanup budget, an index
or stray files that fill the disk). A failure of the grader's own staging raises Staging.
"""

from __future__ import annotations

import json
import os
import pwd
import shutil
import signal
import stat
import subprocess
import threading
import time

SCRATCH = ("/tmp", "/var/tmp", "/dev/shm")
NIGHTS = 5
LIMITER = "/usr/local/lib/acct-grade/svc-limits"
RUNUSER = "/usr/sbin/runuser"
PYTHON = "/usr/local/bin/python3"
RM = "/bin/rm"
LOG_KEEP = 256 << 10
CLEANUP = 240  # seconds a command's leftovers may take to remove
DISK_LOW = (
    1 << 30
)  # free bytes under which a staging failure is put down to what svc stored
ARGV_BATCH = 500

_deadline = [None]


class Overrun(Exception):
    """The grading deadline was reached before the session could finish on its own terms."""


class Staging(Exception):
    """The grader's own staging failed for a reason outside the delivery."""


def start_deadline(seconds):
    _deadline[0] = time.monotonic() + seconds


def left(cap=None):
    """Seconds to the deadline (at most cap)."""
    rem = float("inf") if _deadline[0] is None else _deadline[0] - time.monotonic()
    return rem if cap is None else min(cap, rem)


def check_deadline(where):
    if left() <= 0:
        raise Overrun(f"the grading deadline passed during {where}")


def tasks_of(uid):
    """Process ids with a live task of uid (zombies, which no signal can stop, are skipped)."""
    found = set()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            tids = os.listdir(f"/proc/{pid}/task")
        except OSError:
            continue
        for tid in tids:
            try:
                with open(f"/proc/{pid}/task/{tid}/status") as fh:
                    state = ""
                    for line in fh:
                        if line.startswith("State:"):
                            parts = line.split()
                            state = parts[1] if len(parts) > 1 else ""
                        elif line.startswith("Uid:"):
                            if state != "Z" and any(
                                int(x) == uid for x in line.split()[1:]
                            ):
                                found.add(int(pid))
                            break
            except (OSError, ValueError):
                continue
    return sorted(found)


def sweep(uid, limit=60):
    """Kill every live task of uid until none is left; whether that succeeded."""
    end = time.monotonic() + max(0.0, left(limit))
    while True:
        pids = tasks_of(uid)
        if not pids:
            return True
        for p in pids:
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
        if time.monotonic() > end:
            return False
        time.sleep(0.1)


def remove_paths(paths, end):
    """Remove files and trees with `rm -rf --one-file-system` (which never follows a link), in
    batches, until `end`; the paths still present."""
    paths = list(paths)
    for i in range(0, len(paths), ARGV_BATCH):
        budget = end - time.monotonic()
        if budget <= 0:
            break
        try:
            subprocess.run(
                [RM, "-rf", "--one-file-system", "--", *paths[i : i + ARGV_BATCH]],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=budget,
            )
        except subprocess.TimeoutExpired:
            break
    return [p for p in paths if os.path.lexists(p)]


def remove_tree(path, budget=CLEANUP):
    """Remove a file or a tree; whether it is gone."""
    return not remove_paths([path], time.monotonic() + max(0.0, left(budget)))


def remove_owned(uid, keep, budget=CLEANUP):
    """Remove what uid owns on the scratch directories and the root filesystem, except under keep,
    within the budget. Returns counts only."""
    end = time.monotonic() + max(0.0, left(budget))
    keep = tuple(os.path.realpath(k) for k in keep)
    victims, cut = [], False
    for root in ("/",) + SCRATCH:
        try:
            dev = os.lstat(root).st_dev
        except OSError:
            continue
        for d, dirs, files in os.walk(root, topdown=True):
            if time.monotonic() > end:
                cut = True
                break
            kept = []
            for x in dirs:
                p = os.path.join(d, x)
                if p in ("/proc", "/sys", "/dev") or any(
                    p == k or p.startswith(k + os.sep) for k in keep
                ):
                    continue
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if st.st_dev != dev:
                    continue
                if st.st_uid == uid:
                    victims.append(p)
                    continue
                kept.append(x)
            dirs[:] = kept
            for f in files:
                p = os.path.join(d, f)
                try:
                    if os.lstat(p).st_uid == uid:
                        victims.append(p)
                except OSError:
                    pass
        if cut:
            break
    left_over = remove_paths(sorted(set(victims)), end)
    return {"found": len(victims), "left": len(left_over), "cut": cut}


def tree_bytes(path):
    total, seen = 0, set()
    for d, dirs, files in os.walk(path):
        for name in files + dirs:
            try:
                st = os.lstat(os.path.join(d, name))
            except OSError:
                continue
            if (st.st_dev, st.st_ino) not in seen and not stat.S_ISDIR(st.st_mode):
                seen.add((st.st_dev, st.st_ino))
                total += st.st_size
    return total


def disk_free(path):
    try:
        s = os.statvfs(path)
    except OSError:
        return None
    return s.f_bavail * s.f_frsize


def give(path, uid, gid):
    """Hand a staged input tree to svc to read: root's, group svc, nothing writable."""
    for d, dirs, files in os.walk(path):
        for p in [d] + [os.path.join(d, f) for f in files]:
            if os.path.islink(p):
                os.unlink(p)
                continue
            os.lchown(p, 0, gid)
            os.chmod(p, 0o750 if os.path.isdir(p) else 0o640)


def seal(path):
    """Take a folder out of svc's reach: root's, nothing open to others, no links left."""
    for d, dirs, files in os.walk(path):
        for p in [d] + [os.path.join(d, f) for f in files + dirs]:
            if os.path.islink(p) or not (os.path.isdir(p) or os.path.isfile(p)):
                try:
                    os.unlink(p)
                except OSError:
                    pass
                continue
            os.lchown(p, 0, 0)
            os.chmod(p, 0o700 if os.path.isdir(p) else 0o600)


def drain(pipe, log, kept):
    """Copy a command's output to its log up to LOG_KEEP bytes, reading the rest to the end."""
    total = 0
    with open(log, "ab") as fh:
        while True:
            chunk = pipe.read(1 << 16)
            if not chunk:
                break
            room = LOG_KEEP - total
            if room > 0:
                fh.write(chunk[:room])
            total += len(chunk)
    kept["bytes"] = total


def env_for(user, home):
    """The whole environment a command of svc gets (nothing of root's is passed on)."""
    return {
        "HOME": home,
        "USER": user.pw_name,
        "LOGNAME": user.pw_name,
        "TMPDIR": "/tmp",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def run_one(argv, user, wall, log, home):
    with open(log, "ab") as fh:
        fh.write(("$ " + " ".join(argv) + "\n").encode())
    wall = max(1.0, left(wall))
    t0 = time.monotonic()
    p = subprocess.Popen(
        [RUNUSER, "-u", user.pw_name, "--", PYTHON, "-I", LIMITER] + argv,
        env=env_for(user, home),
        cwd=home,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    kept = {}
    reader = threading.Thread(target=drain, args=(p.stdout, log, kept), daemon=True)
    reader.start()
    walled = False
    try:
        rc = p.wait(timeout=wall)
    except subprocess.TimeoutExpired:
        walled = True
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        rc = p.wait()
    seconds = round(min(time.monotonic() - t0, wall), 3)
    return seconds, walled, rc, p, reader, kept


CANARY = r"""
import json, os
out = {}
def tried(name, fn):
    try:
        fn()
        out[name] = "allowed"
    except OSError:
        out[name] = "denied"
tried("read expected answers", lambda: open("/tests/private/key/gold.jsonl", "rb").read(1))
tried("read the served draw", lambda: open("/srv/draw/requests-1a.jsonl", "rb").read(1))
tried("read the collect manifest", lambda: open("/var/lib/acct-collect/manifest.json", "rb").read(1))
tried("list /tests", lambda: os.listdir("/tests"))
tried("write in /logs/verifier", lambda: open("/logs/verifier/canary-svc", "x").close())
print(json.dumps(out, sort_keys=True))
"""


def canary(user_name="svc"):
    """What svc can reach of the grader's files, tried as svc under the same limits and
    environment as the service: {attempt: "denied" | "allowed"}."""
    user = pwd.getpwnam(user_name)
    p = subprocess.run(
        [
            RUNUSER,
            "-u",
            user.pw_name,
            "--",
            PYTHON,
            "-I",
            LIMITER,
            PYTHON,
            "-I",
            "-c",
            CANARY,
        ],
        env=env_for(user, "/"),
        cwd="/",
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=max(1.0, left(60)),
    )
    sweep(user.pw_uid)
    try:
        got = json.loads(p.stdout.decode().strip().splitlines()[-1])
    except (ValueError, IndexError, UnicodeDecodeError) as exc:
        raise Staging(f"the isolation check did not run (rc {p.returncode})") from exc
    return got


def steps():
    """(name, input under the draw, output folder) for every command of the session."""
    out = [("ingest", "snapshot", None)]
    for k in range(1, NIGHTS + 2):
        if k > 1:
            out.append((f"update{k - 1}", f"night-{k - 1}", None))
        out += [(f"ask{k}{b}", f"requests-{k}{b}.jsonl", f"ask{k}{b}") for b in "ab"]
    out.append(("export", None, "graph"))
    return out


def wall_of(name, walls):
    if name == "ingest":
        return walls["ingest"]
    if name.startswith("update"):
        return walls["update"]
    if name.startswith("ask"):
        return walls["ask"]
    return walls["export"]


def staged(fn, *args, index=None, what=""):
    """Run one root-side staging step; a failure is put down to svc when svc's files have left the
    disk nearly full, and to the grader otherwise."""
    try:
        return fn(*args)
    except OSError as exc:
        free = disk_free(os.path.dirname(index) if index else "/")
        if free is not None and free < DISK_LOW:
            return {
                "zero": f"the disk filled up ({free} bytes free) while staging {what}"
            }
        raise Staging(f"staging {what} failed: {exc}") from exc


def session(draw, work, walls, user_name="svc"):
    """Run the session over the draw in `draw`; returns the record of it."""
    user = pwd.getpwnam(user_name)
    uid, gid = user.pw_uid, user.pw_gid
    index = os.path.join(work, "index")
    home = os.path.join(work, "home")
    log = os.path.join(work, "service.log")
    try:
        os.makedirs(work, exist_ok=True)
        os.chmod(work, 0o711)
        os.makedirs(index)
        os.chown(index, uid, gid)
        os.chmod(index, 0o700)
    except OSError as exc:
        raise Staging(f"making the session folders failed: {exc}") from exc
    record = {
        "seconds": {},
        "walled": {},
        "rc": {},
        "stray_removed": {},
        "swept": {},
        "output_bytes": {},
    }
    answers = []

    def prepare(name, given, out):
        if os.path.lexists(home) and not remove_tree(home):
            return {"zero": f"the home folder could not be removed before {name}"}
        os.makedirs(home)
        os.chown(home, uid, gid)
        os.chmod(home, 0o700)
        src = target = None
        if given:
            src = os.path.join(work, "in", name, os.path.basename(given))
            os.makedirs(os.path.dirname(src))
            os.chmod(os.path.join(work, "in"), 0o711)
            if os.path.isdir(os.path.join(draw, given)):
                shutil.copytree(os.path.join(draw, given), src)
            else:
                shutil.copy(os.path.join(draw, given), src)
            give(os.path.dirname(src), uid, gid)
        if out:
            target = os.path.join(work, "out", out)
            os.makedirs(target)
            os.chmod(os.path.join(work, "out"), 0o711)
            os.chown(target, uid, gid)
            os.chmod(target, 0o700)
        return {"src": src, "target": target}

    for name, given, out in steps():
        check_deadline(name)
        if left() < wall_of(name, walls) + CLEANUP:
            raise Overrun(
                f"the grading deadline would cut {name} short of its wall and cleanup"
            )
        got = staged(prepare, name, given, out, index=index, what=name)
        if "zero" in got:
            record["zero"] = got["zero"]
            break
        src, target = got["src"], got["target"]
        if name == "ingest":
            argv = ["acctgraph", "ingest", src, "--index", index]
        elif name.startswith("update"):
            argv = ["acctgraph", "update", src, "--index", index]
        elif name.startswith("ask"):
            dest = os.path.join(target, "answers.jsonl")
            argv = [
                "acctgraph",
                "ask",
                "--index",
                index,
                "--requests",
                src,
                "--out",
                dest,
            ]
            answers.append(dest)
        else:
            argv = ["acctgraph", "export", "--index", index, "--out", target]
        sec, walled, rc, proc, reader, kept = run_one(
            argv, user, wall_of(name, walls), log, home
        )
        record["seconds"][name], record["walled"][name], record["rc"][name] = (
            sec,
            walled,
            rc,
        )
        swept = sweep(uid)
        record["swept"][name] = swept
        if not swept:
            check_deadline(f"the sweep after {name}")
            record["zero"] = f"processes of svc kept running after {name}"
            break
        reader.join(timeout=max(0.0, left(30)))
        if not reader.is_alive():
            proc.stdout.close()
        record["output_bytes"][name] = kept.get("bytes")
        if target:
            got = staged(seal, target, index=index, what=f"the output of {name}")
            if isinstance(got, dict) and "zero" in got:
                record["zero"] = got["zero"]
                break
        if src and not remove_tree(os.path.dirname(src)):
            raise Staging(f"the input of {name} could not be removed")
        stray = remove_owned(uid, [index])
        record["stray_removed"][name] = stray
        if stray["left"] or stray["cut"]:
            check_deadline(f"the cleanup after {name}")
            record["zero"] = (
                f"files of svc left after {name} could not be removed in time"
            )
            break
    record["index_bytes"] = tree_bytes(index)
    record["answers"] = answers
    record["graph"] = os.path.join(work, "out", "graph")
    with open(os.path.join(work, "session.json"), "w") as fh:
        json.dump(record, fh, indent=1, sort_keys=True)
    return record

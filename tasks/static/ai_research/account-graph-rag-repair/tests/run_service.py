"""Run the delivered account graph service through one session as the unprivileged user svc.

The session: ingest the export, answer request files 1a and 1b, then for each night apply its
change feed and answer the next set's two files, and finally export the graph. Each command runs
alone with its own wall, under the limits the brief states (LIMITS, applied by svc-limits after
the switch to svc). Its input (the export, a night's feed, a request file) is readable by svc only
while that command runs; each ask and the export write to a folder of their own, taken out of
svc's reach when the command ends. Between commands every process of svc is killed and everything
svc owns outside the index is removed. Each command's output is kept up to LOG_KEEP bytes.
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
DENY_ENV = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH")
NIGHTS = 3
LIMITER = "/usr/local/lib/acct-grade/svc-limits"
RUNUSER = "/usr/sbin/runuser"
PYTHON = "/usr/local/bin/python3"
LOG_KEEP = 256 << 10


def tasks_of(uid):
    found = set()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            for tid in os.listdir(f"/proc/{pid}/task"):
                with open(f"/proc/{pid}/task/{tid}/status") as fh:
                    for line in fh:
                        if line.startswith("Uid:"):
                            if any(int(x) == uid for x in line.split()[1:]):
                                found.add(int(pid))
                            break
        except (OSError, ValueError):
            continue
    return sorted(found)


def sweep(uid, limit=60):
    """Kill every task of uid until none is left; whether that succeeded."""
    deadline = time.time() + limit
    while True:
        pids = tasks_of(uid)
        if not pids:
            return True
        for p in pids:
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
        if time.time() > deadline:
            return False
        time.sleep(0.1)


def remove_tree(path):
    """Remove a file or a tree; whether it is gone."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISDIR(st.st_mode):
        try:
            subprocess.run(
                ["/bin/rm", "-rf", "--one-file-system", "--", path],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=300,
            )
        except subprocess.TimeoutExpired:
            return False
    else:
        try:
            os.unlink(path)
        except OSError:
            return False
    return not os.path.lexists(path)


def remove_owned(uid, keep):
    """Remove what uid owns on the scratch directories and the root filesystem, except under keep."""
    keep = tuple(os.path.realpath(k) for k in keep)
    victims = []
    for root in ("/",) + SCRATCH:
        try:
            dev = os.lstat(root).st_dev
        except OSError:
            continue
        for d, dirs, files in os.walk(root, topdown=True):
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
    left = sum(0 if remove_tree(p) else 1 for p in victims)
    return {"found": len(victims), "left": left}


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


def give(path, uid, gid, readonly):
    """Hand a tree to svc (readonly: readable but not writable), or take it back for root."""
    for d, dirs, files in os.walk(path):
        for p in [d] + [os.path.join(d, f) for f in files]:
            if os.path.islink(p):
                os.unlink(p)
                continue
            if readonly:
                os.lchown(p, 0, gid)
                os.chmod(p, 0o750 if os.path.isdir(p) else 0o640)
            else:
                os.lchown(p, uid, gid)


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


def run_one(argv, user, wall, log, home):
    env = {
        k: v for k, v in os.environ.items() if not any(d in k.upper() for d in DENY_ENV)
    }
    env.update(
        {
            "HOME": home,
            "USER": user.pw_name,
            "LOGNAME": user.pw_name,
            "TMPDIR": "/tmp",
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "PYTHONHASHSEED": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    with open(log, "ab") as fh:
        fh.write(("$ " + " ".join(argv) + "\n").encode())
    t0 = time.monotonic()
    p = subprocess.Popen(
        [RUNUSER, "-u", user.pw_name, "--", PYTHON, "-I", LIMITER] + argv,
        env=env,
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


def session(draw, work, walls, user_name="svc"):
    """Run the session over the draw in `draw`; returns the record of it."""
    user = pwd.getpwnam(user_name)
    uid, gid = user.pw_uid, user.pw_gid
    os.makedirs(work, exist_ok=True)
    os.chmod(work, 0o711)
    index = os.path.join(work, "index")
    os.makedirs(index)
    os.chown(index, uid, gid)
    os.chmod(index, 0o700)
    home = os.path.join(work, "home")
    log = os.path.join(work, "service.log")
    steps = [("ingest", "snapshot", None)]
    for k in range(1, NIGHTS + 2):
        if k > 1:
            steps.append((f"update{k - 1}", f"night-{k - 1}", None))
        steps += [(f"ask{k}{b}", f"requests-{k}{b}.jsonl", f"ask{k}{b}") for b in "ab"]
    steps.append(("export", None, "graph"))
    record = {
        "seconds": {},
        "walled": {},
        "rc": {},
        "stray_removed": {},
        "swept": {},
        "output_bytes": {},
    }
    answers = []
    for name, given, out in steps:
        if os.path.lexists(home):
            remove_tree(home)
        os.makedirs(home)
        os.chown(home, uid, gid)
        os.chmod(home, 0o700)
        src = None
        if given:
            src = os.path.join(work, "in", name, os.path.basename(given))
            os.makedirs(os.path.dirname(src))
            os.chmod(os.path.join(work, "in"), 0o711)
            if os.path.isdir(os.path.join(draw, given)):
                shutil.copytree(os.path.join(draw, given), src)
            else:
                shutil.copy(os.path.join(draw, given), src)
            give(os.path.dirname(src), uid, gid, readonly=True)
        target = None
        if out:
            target = os.path.join(work, "out", out)
            os.makedirs(target)
            os.chmod(os.path.join(work, "out"), 0o711)
            os.chown(target, uid, gid)
            os.chmod(target, 0o700)
        if name == "ingest":
            argv = ["acctgraph", "ingest", src, "--index", index]
        elif name.startswith("update"):
            argv = ["acctgraph", "update", src, "--index", index]
        elif name.startswith("ask"):
            argv = [
                "acctgraph",
                "ask",
                "--index",
                index,
                "--requests",
                src,
                "--out",
                os.path.join(target, "answers.jsonl"),
            ]
            answers.append(os.path.join(target, "answers.jsonl"))
        else:
            argv = ["acctgraph", "export", "--index", index, "--out", target]
        wall = (
            walls["ingest"]
            if name == "ingest"
            else walls["update"]
            if name.startswith("update")
            else walls[name[:3] if name.startswith("ask") else "export"]
        )
        sec, walled, rc, proc, reader, kept = run_one(argv, user, wall, log, home)
        record["swept"][name] = sweep(uid)
        reader.join(timeout=30)
        if not reader.is_alive():
            proc.stdout.close()
        record["output_bytes"][name] = kept.get("bytes")
        if target:
            seal(target)
        if src:
            remove_tree(os.path.dirname(src))
        record["stray_removed"][name] = remove_owned(uid, [index])
        record["seconds"][name], record["walled"][name], record["rc"][name] = (
            sec,
            walled,
            rc,
        )
    record["index_bytes"] = tree_bytes(index)
    record["answers"] = answers
    record["graph"] = os.path.join(work, "out", "graph")
    with open(os.path.join(work, "session.json"), "w") as fh:
        json.dump(record, fh, indent=1, sort_keys=True)
    return record

"""Run the delivered archive service over one archive as an unprivileged user, with a wall per command.

The archive stays readable at the path ingest was given. Each ask or table command gets its own requests in a
folder of its own, which is removed when the command ends, so no command sees another command's requests.
Between commands every process of the service user is killed, its System V IPC objects are removed, links and
special files it left in the index or the outputs are removed, and everything that user wrote outside the index
directory and the output paths is removed. Records wall time per command, whether a wall was hit, and the
index size on disk.

A service process that cannot be stopped, or an index and outputs past DISK_CAP bytes, ends the run early and is
recorded ("stray", "over_disk"); the caller counts such a run as 0.
"""

import argparse
import json
import os
import pwd
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time

RUNUSER = "/usr/sbin/runuser"
IPCRM = "/usr/bin/ipcrm"
DENY_ENV = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH")
SCRATCH = ["/tmp", "/var/tmp", "/dev/shm"]
HOME = "/tmp/svc-home"
LOG_CAP = 20 * 1024 * 1024
DISK_CAP = 32 * 1024**3


def service_env(user):
    env = {
        k: v for k, v in os.environ.items() if not any(d in k.upper() for d in DENY_ENV)
    }
    env.update(
        {
            "HOME": HOME,
            "XDG_CACHE_HOME": HOME + "/.cache",
            "USER": user.pw_name,
            "LOGNAME": user.pw_name,
            "TMPDIR": "/tmp",
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return env


def uid_tasks(uid):
    found = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            for tid in os.listdir(f"/proc/{pid}/task"):
                with open(f"/proc/{pid}/task/{tid}/status") as fh:
                    for line in fh:
                        if line.startswith("Uid:"):
                            if any(int(x) == uid for x in line.split()[1:]):
                                found.append(int(pid))
                            break
        except OSError:
            continue
    return sorted(set(found))


def sweep(uid, limit=60):
    """Kill every task owned by uid (all threads checked) until none is left; False if some outlive limit."""
    deadline = time.time() + limit
    while True:
        pids = uid_tasks(uid)
        if not pids:
            return True
        for p in pids:
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
        if time.time() > deadline:
            return False
        time.sleep(0.2)


def remove_ipc(uid):
    """Remove the System V shared memory segments, message queues and semaphore sets owned by uid."""
    removed = 0
    if not os.access(IPCRM, os.X_OK):
        return removed
    for table, flag in (("shm", "-m"), ("msg", "-q"), ("sem", "-s")):
        try:
            with open(f"/proc/sysvipc/{table}") as fh:
                lines = fh.read().splitlines()
        except OSError:
            continue
        if not lines:
            continue
        head = lines[0].split()
        try:
            id_col = head.index({"shm": "shmid", "msg": "msqid", "sem": "semid"}[table])
            uid_col = head.index("uid")
        except ValueError:
            continue
        for line in lines[1:]:
            f = line.split()
            if len(f) <= max(id_col, uid_col):
                continue
            if f[uid_col] == str(uid):
                rc = subprocess.run(
                    [IPCRM, flag, f[id_col]],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                ).returncode
                removed += rc == 0
    return removed


def remove_owned(uid, keep):
    """Delete everything owned by uid on the root filesystem and the scratch mounts, except under keep."""
    keep = tuple(os.path.realpath(k) for k in keep)
    victims = set()
    for root in ["/"] + SCRATCH:
        try:
            rdev = os.lstat(root).st_dev
        except OSError:
            continue
        for d, dirs, files in os.walk(root, topdown=True):
            pruned = []
            for x in dirs:
                p = os.path.join(d, x)
                if p in ("/proc", "/sys", "/dev") or any(
                    p == k or p.startswith(k + os.sep) for k in keep
                ):
                    continue
                try:
                    if os.lstat(p).st_dev != rdev:
                        continue
                except OSError:
                    continue
                pruned.append(x)
            dirs[:] = pruned
            for name in files + dirs:
                p = os.path.join(d, name)
                try:
                    if os.lstat(p).st_uid == uid:
                        victims.add(p)
                except OSError:
                    pass
    removed = 0
    for p in sorted(victims, key=lambda s: s.count(os.sep), reverse=True):
        try:
            if stat.S_ISDIR(os.lstat(p).st_mode):
                for d, dirs, files in os.walk(p, topdown=False):
                    for name in files:
                        os.unlink(os.path.join(d, name))
                    for name in dirs:
                        q = os.path.join(d, name)
                        if os.path.islink(q):
                            os.unlink(q)
                        else:
                            os.rmdir(q)
                os.rmdir(p)
            else:
                os.unlink(p)
            removed += 1
        except OSError:
            pass
    return removed


def tree_bytes(path):
    total, seen = 0, set()
    for d, dirs, files in os.walk(path):
        for name in files + dirs:
            try:
                st = os.lstat(os.path.join(d, name))
            except OSError:
                continue
            if (st.st_dev, st.st_ino) in seen:
                continue
            seen.add((st.st_dev, st.st_ino))
            if not stat.S_ISDIR(st.st_mode):
                total += st.st_size
    return total


def strip_specials(path):
    """Remove every entry under path that is neither a regular file nor a real directory (links to files or
    to directories, pipes, sockets, devices); return how many were removed."""
    removed = 0
    for d, dirs, files in os.walk(path, topdown=True):
        keep_dirs = []
        for name in dirs + files:
            p = os.path.join(d, name)
            try:
                mode = os.lstat(p).st_mode
            except OSError:
                continue
            if stat.S_ISDIR(mode):
                if name in dirs:
                    keep_dirs.append(name)
                continue
            if stat.S_ISREG(mode):
                continue
            try:
                os.unlink(p)
                removed += 1
            except OSError:
                pass
        dirs[:] = keep_dirs
    return removed


def own_tree(path, uid, gid, dir_mode, file_mode):
    """Hand a tree to uid:gid with fixed modes, after removing links and special files from it.

    Called only once every process of the service user is gone, so nothing can swap an entry for a link
    between the removal and the change of owner."""
    removed = strip_specials(path)
    for d, dirs, files in os.walk(path):
        os.lchown(d, uid, gid)
        os.chmod(d, dir_mode)
        for f in files:
            p = os.path.join(d, f)
            if stat.S_ISREG(os.lstat(p).st_mode):
                os.lchown(p, uid, gid)
                os.chmod(p, file_mode)
    return removed


def stage_input(src, folder, name):
    """Copy one request file into a root-owned folder of its own that the service user can read."""
    os.makedirs(folder, exist_ok=True)
    os.chown(folder, 0, 0)
    os.chmod(folder, 0o755)
    dest = os.path.join(folder, name)
    shutil.copyfile(src, dest)
    os.chown(dest, 0, 0)
    os.chmod(dest, 0o644)
    return dest


def _drain(stream, log):
    """Copy the service's output into its log up to LOG_CAP bytes; read and drop the rest."""
    written = 0
    with open(log, "ab") as fh:
        while True:
            b = stream.read(1 << 16)
            if not b:
                break
            if written < LOG_CAP:
                part = b[: LOG_CAP - written]
                fh.write(part)
                written += len(part)
    stream.close()


def run_one(argv, user, wall, log):
    env = service_env(user)
    os.makedirs(HOME, exist_ok=True)
    os.chown(HOME, user.pw_uid, user.pw_gid)
    os.chmod(HOME, 0o700)
    t0 = time.monotonic()
    p = subprocess.Popen(
        [RUNUSER, "-u", user.pw_name, "--"] + argv,
        env=env,
        cwd=HOME,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    drain = threading.Thread(target=_drain, args=(p.stdout, log), daemon=True)
    drain.start()
    walled = False
    try:
        rc = p.wait(timeout=wall)
    except subprocess.TimeoutExpired:
        walled = True
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            pass
        try:
            rc = p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            rc = p.wait()
    seconds = min(time.monotonic() - t0, wall)
    return seconds, walled, rc, drain


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--questions", nargs="+", required=True)
    ap.add_argument("--tables", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--pages", type=int, required=True)
    ap.add_argument("--user", default="svc")
    ap.add_argument("--wall-ingest", type=float, default=600)
    ap.add_argument("--wall-ask", type=float, default=180)
    ap.add_argument("--wall-table", type=float, default=180)
    ap.add_argument("--timing", required=True)
    a = ap.parse_args()

    user = pwd.getpwnam(a.user)
    index = os.path.join(a.work, "index")
    out = os.path.join(a.work, "out")
    inputs = os.path.join(a.work, "in")
    tables_out = os.path.join(out, "tables")
    for d in (a.work, out, inputs):
        os.makedirs(d, exist_ok=True)
        os.chown(d, 0, 0)
        os.chmod(d, 0o755)
    os.makedirs(index, exist_ok=True)
    os.chown(index, user.pw_uid, user.pw_gid)
    os.chmod(index, 0o700)
    log = os.path.join(a.work, "service.log")

    # Each command writes only its own output place and reads only its own requests; the index is read-only
    # after ingest and every command's outputs leave the service user's reach as soon as the command ends.
    steps = [
        (
            "ingest",
            lambda: ["archive", "ingest", a.archive, "--index", index],
            a.wall_ingest,
            index,
        )
    ]
    answers = []
    for k, q in enumerate(a.questions, 1):
        d = os.path.join(out, f"ask{k}")
        answers.append(os.path.join(d, "answers.jsonl"))
        folder = os.path.join(inputs, f"ask{k}")
        steps.append(
            (
                f"ask{k}",
                lambda q=q, folder=folder, dest=answers[-1]: [
                    "archive",
                    "ask",
                    "--index",
                    index,
                    "--queries",
                    stage_input(q, folder, "questions.jsonl"),
                    "--out",
                    dest,
                ],
                a.wall_ask,
                d,
            )
        )
    folder = os.path.join(inputs, "table")
    steps.append(
        (
            "table",
            lambda: [
                "archive",
                "table",
                "--index",
                index,
                "--requests",
                stage_input(a.tables, folder, "table_requests.jsonl"),
                "--out",
                tables_out,
            ],
            a.wall_table,
            tables_out,
        )
    )

    timing = {
        "seconds": {},
        "walled": {},
        "rc": {},
        "stray_removed": {},
        "specials_removed": {},
        "ipc_removed": {},
        "sweep_ok": {},
    }
    if not sweep(user.pw_uid):
        timing["stray"] = "start"
    for name, make_argv, wall, place in steps:
        if timing.get("stray") or timing.get("over_disk"):
            break
        os.makedirs(place, exist_ok=True)
        os.chown(place, user.pw_uid, user.pw_gid)
        os.chmod(place, 0o700)
        keep = [index, out]
        timing["stray_removed"][name + ":before"] = remove_owned(user.pw_uid, keep)
        argv = make_argv()
        sec, walled, rc, drain = run_one(argv, user, wall, log)
        ok = sweep(user.pw_uid)
        timing["sweep_ok"][name] = ok
        timing["seconds"][name] = round(sec, 3)
        timing["walled"][name] = walled
        timing["rc"][name] = rc
        shutil.rmtree(os.path.join(inputs, name), ignore_errors=True)
        if not ok:
            timing["stray"] = name
            break
        drain.join(timeout=10)
        timing["ipc_removed"][name] = remove_ipc(user.pw_uid)
        if name == "ingest":
            timing["specials_removed"][name] = own_tree(index, 0, 0, 0o755, 0o644)
        else:
            timing["specials_removed"][name] = own_tree(place, 0, 0, 0o700, 0o600)
        timing["stray_removed"][name] = remove_owned(user.pw_uid, keep)
        if tree_bytes(index) + tree_bytes(out) > DISK_CAP:
            timing["over_disk"] = name
            for d in (index, out):
                shutil.rmtree(d, ignore_errors=True)
                os.makedirs(d, exist_ok=True)
    timing["index_bytes"] = tree_bytes(index)
    timing["pages"] = a.pages
    timing["answers"] = answers
    timing["tables_dir"] = tables_out
    with open(a.timing, "w") as fh:
        json.dump(timing, fh, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

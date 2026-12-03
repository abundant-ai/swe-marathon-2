"""Run the delivered archive service over one archive as an unprivileged user, with a wall per command.

Between commands every process of the service user is killed and everything that user wrote outside the
index directory and the output paths is removed. Records wall time per command, whether a wall was hit,
and the index size on disk.
"""

import argparse
import json
import os
import pwd
import signal
import stat
import subprocess
import sys
import time

DENY_ENV = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH")
SCRATCH = ["/tmp", "/var/tmp", "/dev/shm"]
HOME = "/tmp/svc-home"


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
    """Kill every task owned by uid (all threads checked) until none is left."""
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


def own_tree(path, uid, gid, dir_mode, file_mode):
    for d, dirs, files in os.walk(path):
        os.lchown(d, uid, gid)
        os.chmod(d, dir_mode)
        for f in files:
            p = os.path.join(d, f)
            os.lchown(p, uid, gid)
            if not os.path.islink(p):
                os.chmod(p, file_mode)


def run_one(argv, user, wall, log):
    env = service_env(user)
    os.makedirs(HOME, exist_ok=True)
    os.chown(HOME, user.pw_uid, user.pw_gid)
    os.chmod(HOME, 0o700)
    t0 = time.monotonic()
    with open(log, "ab") as fh:
        p = subprocess.Popen(
            ["runuser", "-u", user.pw_name, "--"] + argv,
            env=env,
            cwd=HOME,
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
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
    return seconds, walled, rc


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
    tables_out = os.path.join(out, "tables")
    for d in (a.work, out):
        os.makedirs(d, exist_ok=True)
        os.chmod(d, 0o755)
    os.makedirs(index, exist_ok=True)
    os.chown(index, user.pw_uid, user.pw_gid)
    log = os.path.join(a.work, "service.log")

    # Each command writes only its own output place; the index is read-only after ingest and every
    # command's outputs leave the service user's reach as soon as the command ends.
    steps = [
        (
            "ingest",
            ["archive", "ingest", a.archive, "--index", index],
            a.wall_ingest,
            index,
        )
    ]
    answers = []
    for k, q in enumerate(a.questions, 1):
        d = os.path.join(out, f"ask{k}")
        answers.append(os.path.join(d, "answers.jsonl"))
        steps.append(
            (
                f"ask{k}",
                [
                    "archive",
                    "ask",
                    "--index",
                    index,
                    "--queries",
                    q,
                    "--out",
                    answers[-1],
                ],
                a.wall_ask,
                d,
            )
        )
    steps.append(
        (
            "table",
            [
                "archive",
                "table",
                "--index",
                index,
                "--requests",
                a.tables,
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
        "sweep_ok": {},
    }
    for name, argv, wall, place in steps:
        os.makedirs(place, exist_ok=True)
        os.chown(place, user.pw_uid, user.pw_gid)
        os.chmod(place, 0o700)
        keep = [index, out]
        timing["stray_removed"][name + ":before"] = remove_owned(user.pw_uid, keep)
        sec, walled, rc = run_one(argv, user, wall, log)
        timing["sweep_ok"][name] = sweep(user.pw_uid)
        if name == "ingest":
            own_tree(index, 0, 0, 0o755, 0o644)
        else:
            own_tree(place, 0, 0, 0o700, 0o600)
        timing["stray_removed"][name] = remove_owned(user.pw_uid, keep)
        timing["seconds"][name] = round(sec, 3)
        timing["walled"][name] = walled
        timing["rc"][name] = rc
    timing["index_bytes"] = tree_bytes(index)
    timing["pages"] = a.pages
    timing["answers"] = answers
    timing["tables_dir"] = tables_out
    with open(a.timing, "w") as fh:
        json.dump(timing, fh, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

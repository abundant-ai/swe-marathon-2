"""Run the delivered archive service over one archive as an unprivileged user, with a wall per command.

The archive stays readable at the path ingest was given. Each ask or table command gets its own requests in a
folder of its own, which is removed when the command ends, so no command sees another command's requests; the
requests themselves wait in a folder only root can enter. Between commands every process of the service user is
killed, its System V IPC objects and its keyrings are cleared, links, special files and files with more than one
name it left in the index or the outputs are removed, and everything that user owns on any writable filesystem
(POSIX message queues and shared memory included) outside the index directory and the output paths is removed.
The service runs with a fixed list of environment variables. Records wall time per command, whether a wall was
hit, and the index size on disk.

While a command runs, its disk use (index, outputs and the service user's files in the scratch folders) is
watched; past DISK_CAP bytes, or when one look at it takes longer than LOOK_LIMIT seconds, every process of the
service user is killed. A service process that cannot be stopped, or disk use past the cap, ends the run early and is recorded
("stray", "over_disk"); the caller counts such a run as 0.
"""

import argparse
import json
import os
import platform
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
SCRATCH = ["/tmp", "/var/tmp", "/dev/shm", "/dev/mqueue"]
HOME = "/tmp/svc-home"
LOG_CAP = 20 * 1024 * 1024
DISK_CAP = 32 * 1024**3
POLL_SEC = 2.0
LOOK_LIMIT = 30.0
# Variables passed through from the checking machine's environment; everything else is left out.
KEEP_ENV = (
    "CUBLAS_WORKSPACE_CONFIG",
    "TOKENIZERS_PARALLELISM",
    "HF_HUB_DISABLE_TELEMETRY",
    "LD_LIBRARY_PATH",
    "LC_ALL",
)
KEEP_ENV_PREFIXES = ("CUDA_", "NVIDIA_")
# Kernel filesystems no user can leave files in.
VIRTUAL_FS = {
    "proc",
    "sysfs",
    "cgroup",
    "cgroup2",
    "devpts",
    "securityfs",
    "debugfs",
    "tracefs",
    "bpf",
    "pstore",
    "configfs",
    "fusectl",
    "binfmt_misc",
    "autofs",
    "nsfs",
    "efivarfs",
    "rpc_pipefs",
    "selinuxfs",
    "hugetlbfs",
}
# keyctl(2): the syscall number by machine, and the operations used.
KEYCTL_NR = {"x86_64": 250, "aarch64": 219}
KEYCTL_GET_KEYRING_ID, KEYCTL_CLEAR = 0, 7
KEY_SPEC_USER_KEYRING, KEY_SPEC_USER_SESSION_KEYRING = -4, -5


def service_env(user):
    env = {
        k: v
        for k, v in os.environ.items()
        if k in KEEP_ENV or k.startswith(KEEP_ENV_PREFIXES)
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


def _unescape_mount(path):
    for code, ch in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
        path = path.replace(code, ch)
    return path


def mount_points(text=None):
    """Mount points of the filesystems a user could leave files in (kernel and read-only filesystems left out), from
    the mount table; the root and the scratch folders always included."""
    if text is None:
        try:
            with open("/proc/self/mounts") as fh:
                text = fh.read()
        except OSError:
            text = ""
    out = ["/"] + SCRATCH
    for line in text.splitlines():
        f = line.split()
        if len(f) < 4 or f[2] in VIRTUAL_FS or "ro" in f[3].split(","):
            continue
        mnt = _unescape_mount(f[1])
        if mnt.startswith("/") and mnt not in out:
            out.append(mnt)
    return out


def remove_owned(uid, keep, roots=None):
    """Delete everything owned by uid on every filesystem it could write to, except under keep. Each root is walked
    within its own filesystem; the others are walked as roots of their own."""
    keep = tuple(os.path.realpath(k) for k in keep)
    victims = set()
    for root in mount_points() if roots is None else roots:
        root = os.path.realpath(root)
        if any(root == k or root.startswith(k + os.sep) for k in keep):
            continue
        try:
            rdev = os.lstat(root).st_dev
        except OSError:
            continue
        for d, dirs, files in os.walk(root, topdown=True):
            pruned = []
            for x in dirs:
                p = os.path.join(d, x)
                if p in ("/proc", "/sys") or any(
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


def clear_keyrings(user):
    """Clear the service user's user and user-session keyrings, which outlive its processes; a child running as
    that user does it. Returns the child's report, or why it could not run."""
    nr = KEYCTL_NR.get(platform.machine())
    if nr is None:
        return "no keyctl number for this machine"
    code = (
        "import ctypes\n"
        "libc = ctypes.CDLL(None, use_errno=True)\n"
        "out = []\n"
        f"for spec in ({KEY_SPEC_USER_KEYRING}, {KEY_SPEC_USER_SESSION_KEYRING}):\n"
        f"    kid = libc.syscall({nr}, {KEYCTL_GET_KEYRING_ID}, spec, 0)\n"
        f"    rc = libc.syscall({nr}, {KEYCTL_CLEAR}, kid, 0) if kid > 0 else -1\n"
        "    out.append(f'{spec}:{kid}:{rc}:{ctypes.get_errno()}')\n"
        "print(' '.join(out))\n"
    )
    try:
        p = subprocess.run(
            [RUNUSER, "-u", user.pw_name, "--", sys.executable, "-I", "-c", code],
            capture_output=True,
            text=True,
            timeout=30,
            cwd="/",
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"},
            check=False,
        )
        return (p.stdout.strip() or p.stderr.strip()[-200:]) or f"exit {p.returncode}"
    except (OSError, subprocess.TimeoutExpired) as e:
        return repr(e)


def owned_bytes(root, uid):
    """Bytes of the files uid owns under root, within root's own filesystem."""
    try:
        rdev = os.lstat(root).st_dev
    except OSError:
        return 0
    total = 0
    for d, dirs, files in os.walk(root):
        keep = []
        for x in dirs:
            try:
                if os.lstat(os.path.join(d, x)).st_dev == rdev:
                    keep.append(x)
            except OSError:
                pass
        dirs[:] = keep
        for f in files:
            try:
                st = os.lstat(os.path.join(d, f))
            except OSError:
                continue
            if st.st_uid == uid and not stat.S_ISDIR(st.st_mode):
                total += st.st_size
    return total


def disk_over(paths, uid):
    """Why the service's disk use (the given folders and its own files in the scratch folders) is past the cap,
    or None."""
    use = sum(tree_bytes(p) for p in paths) + sum(owned_bytes(r, uid) for r in SCRATCH)
    return f"{use} bytes on disk" if use > DISK_CAP else None


def strip_specials(path):
    """Remove every entry under path that is not a real directory or a regular file with a single name (links to
    files or to directories, pipes, sockets, devices, and hard links to files elsewhere); return how many were
    removed."""
    removed = 0
    for d, dirs, files in os.walk(path, topdown=True):
        keep_dirs = []
        for name in dirs + files:
            p = os.path.join(d, name)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            mode = st.st_mode
            if stat.S_ISDIR(mode):
                if name in dirs:
                    keep_dirs.append(name)
                continue
            if stat.S_ISREG(mode) and st.st_nlink == 1:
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


def run_one(argv, user, wall, log, watch=None):
    """Run one command as user until it ends or its wall; every POLL_SEC (or twice as long as the last look took)
    call watch(), and stop the command at once when it gives a reason. Returns (seconds, walled, exit code, the
    log-draining thread, the reason watch gave or None)."""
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
    walled, stopped, rc = False, None, None
    next_look = t0 + POLL_SEC
    while rc is None:
        now = time.monotonic()
        left = t0 + wall - now
        if left <= 0:
            walled = True
            break
        try:
            rc = p.wait(timeout=max(0.05, min(left, next_look - now)))
        except subprocess.TimeoutExpired:
            pass
        if rc is None and watch is not None and time.monotonic() >= next_look:
            t1 = time.monotonic()
            stopped = watch()
            took = time.monotonic() - t1
            if took > LOOK_LIMIT and not stopped:
                # a tree so large that its size cannot be read in time is a flood, not an index
                stopped = f"disk use could not be read within {LOOK_LIMIT} s"
            next_look = time.monotonic() + max(POLL_SEC, 2 * took)
            if stopped:
                break
    if rc is None:
        # At the wall, or past the disk cap, every process of the service user is killed at once, so nothing is
        # written after it.
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        sweep(user.pw_uid)
        rc = p.wait()
    seconds = min(time.monotonic() - t0, wall)
    return seconds, walled, rc, drain, stopped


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
        "keyrings": {},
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
        sec, walled, rc, drain, stopped = run_one(
            argv,
            user,
            wall,
            log,
            watch=lambda: disk_over([index, out], user.pw_uid),
        )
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
        timing["keyrings"][name] = clear_keyrings(user)
        if name == "ingest":
            timing["specials_removed"][name] = own_tree(index, 0, 0, 0o755, 0o644)
        else:
            timing["specials_removed"][name] = own_tree(place, 0, 0, 0o700, 0o600)
        timing["stray_removed"][name] = remove_owned(user.pw_uid, keep)
        if stopped or tree_bytes(index) + tree_bytes(out) > DISK_CAP:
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

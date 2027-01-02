"""Build the submitted validator in a fresh copy, run it once per private asset as an unprivileged user, and
compare each report with the expected one."""

import concurrent.futures
import errno
import json
import os
import pwd
import shutil
import signal
import stat
import subprocess
import sys
import time

sys.path.insert(0, "/tests")

from verifier import score

SUBMITTED = "/app/validator"
COLLECT_DIR = "/var/lib/c2pa-collect"
LISTING = "/var/lib/c2pa-collect/listing.json"
TESTS = "/tests"
PRIVATE = "/tests/private"
PACKAGES = "/usr/local/share/c2pa-packages.txt"
WORK = "/work"
APP = "/work/app"
RUNS = "/work/runs"
RESERVE = "/work/reserve"
RESERVE_BYTES = 256 * 1024**2
LOGS = "/logs/verifier"
BUILD_USER = "c2pav"
LANE_USERS = ("c2pav0", "c2pav1", "c2pav2")
SHARED_TMP = ("/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/var/lock", "/dev/mqueue")
NOW = "2027-01-15T00:00:00Z"
BUILD_SECONDS = 600
RUN_SECONDS = 45
RUN_MEMORY = 2 * 1024**3
BUILD_MEMORY = 8 * 1024**3
MAX_PROCESSES = 128
TOTAL_SECONDS = 5000
MAX_STDOUT = 32 * 1024 * 1024
MAX_SUBMISSION_FILES = 20000
MAX_SUBMISSION_BYTES = 1024**3
MAX_APP_BYTES = 4 * 1024**3
MAX_DEPTH = 32
MAX_PATH = 1024
MAX_METRICS = 1024**2


class SetupError(RuntimeError):
    """A fault of the checking machine or of the transfer: no reward may be written."""


class Unscored(Exception):
    """The submission cannot be graded for a reason of its own making: the reward is 0."""


def write_reward(value, metrics):
    text = json.dumps(metrics, indent=1, sort_keys=True)
    if len(text) > MAX_METRICS:
        metrics = dict(
            metrics, worst_cases="left out: the results were too large", build=None
        )
        text = json.dumps(metrics, indent=1, sort_keys=True)[:MAX_METRICS]
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        f.write(text)
    with open(os.path.join(LOGS, "reward.txt"), "w") as f:
        f.write(f"{value:.6f}\n")


def lock_down_logs():
    os.makedirs(LOGS, exist_ok=True)
    os.chown("/logs", 0, 0)
    os.chmod("/logs", 0o755)
    os.chown(LOGS, 0, 0)
    os.chmod(LOGS, 0o700)


def lock_down_inputs():
    """The private cases and the checking program: root's only, whatever the image or the transfer left. The collect
    record likewise."""
    for dirpath, dirnames, filenames in os.walk(TESTS, followlinks=False):
        for p in [dirpath] + [os.path.join(dirpath, n) for n in dirnames + filenames]:
            st = os.lstat(p)
            os.lchown(p, 0, 0)
            if not stat.S_ISLNK(st.st_mode):
                os.chmod(p, stat.S_IMODE(st.st_mode) & 0o700)
    os.chmod(TESTS, 0o700)
    if os.path.isdir(COLLECT_DIR) and not os.path.islink(COLLECT_DIR):
        os.chown(COLLECT_DIR, 0, 0)
        os.chmod(COLLECT_DIR, 0o700)


PROBE = (
    "import json, os, sys\n"
    "r = {}\n"
    "a = sys.argv[1:]\n"
    "for k, kind, p in zip(a[0::3], a[1::3], a[2::3]):\n"
    "    try:\n"
    "        os.listdir(p) if kind == 'dir' else open(p, 'rb').close()\n"
    "        r[k] = 'open'\n"
    "    except PermissionError:\n"
    "        r[k] = 'denied'\n"
    "    except OSError as e:\n"
    "        r[k] = type(e).__name__\n"
    "print(json.dumps(r))\n"
)


def probe_isolation(metrics):
    """Each unprivileged user tries to read the private cases, list the checking program and the results folder, and
    read the collect record; any success stops the check before submitted code runs."""
    targets = [
        ("private_index", "file", os.path.join(PRIVATE, "index.json")),
        ("tests_listing", "dir", TESTS),
        ("results_listing", "dir", LOGS),
        ("collect_record", "file", LISTING),
    ]
    argv = ["/usr/local/bin/python3", "-I", "-c", PROBE] + [
        x for t in targets for x in t
    ]
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HOME": "/",
    }
    out = {}
    for user in (BUILD_USER,) + LANE_USERS:
        o, e = (
            os.path.join(WORK, f"probe-{user}.out"),
            os.path.join(WORK, f"probe-{user}.err"),
        )
        rc, timed_out, _ = run_as(user, argv, "/", env, 30, RUN_MEMORY, o, e)
        try:
            with open(o) as f:
                res = json.loads(f.read())
        except (OSError, ValueError):
            res = None
        for p in (o, e):
            os.unlink(p)
        if (
            rc != 0
            or timed_out
            or not isinstance(res, dict)
            or set(res) != {t[0] for t in targets}
        ):
            raise SetupError(f"the isolation probe did not run as {user}")
        out[user] = res
        opened = sorted(k for k, v in res.items() if v == "open")
        if opened:
            metrics["isolation"] = out
            raise SetupError(f"{user} could open {opened}")
    metrics["isolation"] = out


def read_listing():
    """The record written by the collect step when the session ended. Its absence is a transfer fault."""
    try:
        with open(LISTING) as f:
            note = json.load(f)
    except FileNotFoundError:
        raise SetupError("the collect record did not arrive") from None
    except (OSError, ValueError) as e:
        raise SetupError(f"the collect record is unreadable: {e}") from None
    if not isinstance(note, dict) or not isinstance(note.get("files"), list):
        raise SetupError("the collect record has no file list")
    if note.get("state") == "started":
        raise Unscored("the collect step started but did not finish")
    if note.get("state") == "refused" or note.get("complete") is not True:
        raise Unscored(f"the collect step refused the folder: {note.get('reason')}")
    return note


def check_arrival(note):
    """Every listed file must have arrived as a regular file with its size and SHA-256."""
    import hashlib

    bad = []
    for e in note["files"]:
        p = os.path.join(SUBMITTED, e["path"])
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            bad.append(e["path"])
            continue
        try:
            st = os.fstat(fd)
            ok = stat.S_ISREG(st.st_mode) and st.st_size == e["size"]
            if ok:
                h = hashlib.sha256()
                while True:
                    block = os.read(fd, 1 << 20)
                    if not block:
                        break
                    h.update(block)
                ok = h.hexdigest() == e["sha256"]
        finally:
            os.close(fd)
        if not ok:
            bad.append(e["path"])
    if bad:
        raise SetupError(f"{len(bad)} files did not arrive intact, e.g. {bad[:5]}")


def copy_listed(note, dst):
    """Copy exactly the listed files into `dst`, with the listed permission bits (no special bits)."""
    files = note["files"]
    if len(files) > MAX_SUBMISSION_FILES:
        raise Unscored(f"more than {MAX_SUBMISSION_FILES} files")
    if sum(e["size"] for e in files) > MAX_SUBMISSION_BYTES:
        raise Unscored(f"more than {MAX_SUBMISSION_BYTES} bytes")
    os.makedirs(dst)
    for e in files:
        rel = os.path.normpath(e["path"])
        if rel == ".." or rel.startswith("../") or os.path.isabs(rel):
            raise SetupError(f"listed path outside the folder: {rel[:200]}")
        target = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        src = os.open(os.path.join(SUBMITTED, rel), os.O_RDONLY | os.O_NOFOLLOW)
        out = os.open(
            target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
        )
        try:
            while True:
                block = os.read(src, 1 << 20)
                if not block:
                    break
                view = memoryview(block)
                while view:
                    view = view[os.write(out, view) :]
            os.fchmod(out, (e["mode"] & 0o755) | 0o644)
        finally:
            os.close(src)
            os.close(out)


def chown_tree(root, uid, gid):
    for dirpath, dirnames, filenames in os.walk(root):
        os.lchown(dirpath, uid, gid)
        for n in filenames + dirnames:
            os.lchown(os.path.join(dirpath, n), uid, gid)


def scan_tree(root):
    """(entries, bytes, problem) of the built folder, walked without following links and without recursion, once no
    process of the build user is left. `problem` names the first stated limit the folder exceeds, or is None."""
    entries, total = 0, 0
    stack = [("", 1)]
    while stack:
        rel_dir, depth = stack.pop()
        fd = os.open(
            os.path.join(root, rel_dir), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        try:
            with os.scandir(fd) as it:
                items = [(e.name, e.stat(follow_symlinks=False)) for e in it]
        finally:
            os.close(fd)
        for name, st in items:
            entries += 1
            rel = os.path.join(rel_dir, name) if rel_dir else name
            if entries > MAX_SUBMISSION_FILES:
                return (
                    entries,
                    total,
                    f"more than {MAX_SUBMISSION_FILES} entries after the build",
                )
            if len(rel.encode("utf-8", "surrogateescape")) > MAX_PATH:
                return (
                    entries,
                    total,
                    f"a path longer than {MAX_PATH} bytes after the build",
                )
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
            elif stat.S_ISDIR(st.st_mode):
                if depth >= MAX_DEPTH:
                    return (
                        entries,
                        total,
                        f"directories nested more than {MAX_DEPTH} levels deep after the build",
                    )
                stack.append((rel, depth + 1))
    if total > MAX_APP_BYTES:
        return entries, total, f"more than {MAX_APP_BYTES} bytes after the build"
    return entries, total, None


def private_copy(dirpath, name):
    """Replace the file `name` in `dirpath` by a copy of its own (same permission bits)."""
    import secrets

    p = os.path.join(dirpath, name)
    tmp = os.path.join(dirpath, f".seal-{secrets.token_hex(12)}")
    src = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        mode = stat.S_IMODE(os.fstat(src).st_mode) & 0o777
        dst = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            while True:
                block = os.read(src, 1 << 20)
                if not block:
                    break
                view = memoryview(block)
                while view:
                    view = view[os.write(dst, view) :]
            os.fchmod(dst, mode)
        finally:
            os.close(dst)
    finally:
        os.close(src)
    os.rename(tmp, p)


def seal_tree(root):
    """Root-owned, readable by all, writable by nobody else; programs in bin/ executable. Entries that are neither
    regular files nor directories (links, FIFOs, sockets, devices) made by the build are removed first, so that no
    mode change can reach outside the folder, and every regular file with more than one link is replaced by a private
    copy (created under a fresh name with O_CREAT | O_EXCL | O_NOFOLLOW, then renamed over it), so that no change of
    owner or mode reaches a file outside the folder. Runs only once no process of the build user is left."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for n in list(dirnames) + list(filenames):
            p = os.path.join(dirpath, n)
            s = os.lstat(p)
            if not (stat.S_ISDIR(s.st_mode) or stat.S_ISREG(s.st_mode)):
                os.unlink(p)
                if n in dirnames:
                    dirnames.remove(n)
            elif stat.S_ISREG(s.st_mode) and s.st_nlink > 1:
                private_copy(dirpath, n)
    chown_tree(root, 0, 0)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        os.chmod(dirpath, 0o755)
        for n in filenames:
            p = os.path.join(dirpath, n)
            s = os.lstat(p)
            if stat.S_ISREG(s.st_mode):
                os.chmod(p, ((s.st_mode & 0o777) & 0o755) | 0o644)
    bindir = os.path.join(root, "bin")
    if os.path.isdir(bindir) and not os.path.islink(bindir):
        for n in os.listdir(bindir):
            p = os.path.join(bindir, n)
            if stat.S_ISREG(os.lstat(p).st_mode):
                os.chmod(p, 0o755)


def processes_of(uid):
    """Live processes with `uid` as any of their uids; zombies (which no signal can end) are left out."""
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/status") as f:
                text = f.read()
        except OSError:
            continue
        uids, state = (), ""
        for line in text.splitlines():
            if line.startswith("Uid:"):
                uids = [int(x) for x in line.split()[1:]]
            elif line.startswith("State:"):
                state = line.split()[1]
        if uid in uids and state not in ("Z", "X"):
            out.append(int(name))
    return out


KILLER = "import os, signal; os.kill(-1, signal.SIGKILL)"


def kill_user_processes(user):
    """End every process of `user`: kill(-1) sent as that user reaches all of them at once, repeated until /proc
    shows none."""
    pw = pwd.getpwnam(user)
    for _ in range(50):
        if not processes_of(pw.pw_uid):
            return
        subprocess.run(
            ["/usr/local/bin/python3", "-I", "-c", KILLER],
            user=pw.pw_uid,
            group=pw.pw_gid,
            extra_groups=[],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            check=False,
        )
        for pid in processes_of(pw.pw_uid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.05)
    if processes_of(pw.pw_uid):
        raise SetupError(f"processes of {user} could not be ended")


def clear_shared_tmp(user):
    """Remove what `user` left in the world-writable directories."""
    uid = pwd.getpwnam(user).pw_uid
    for d in SHARED_TMP:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            p = os.path.join(d, n)
            try:
                st = os.lstat(p)
            except FileNotFoundError:
                continue
            if st.st_uid != uid:
                continue
            if stat.S_ISDIR(st.st_mode):
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    os.unlink(p)
                except FileNotFoundError:
                    pass


LIMITER = (
    "import os, resource, sys; m = int(sys.argv[1]); n = int(sys.argv[2]); "
    "resource.setrlimit(resource.RLIMIT_AS, (m, m)); "
    "resource.setrlimit(resource.RLIMIT_NPROC, (n, n)); "
    "resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 29, 1 << 29)); "
    "resource.setrlimit(resource.RLIMIT_CORE, (0, 0)); "
    "os.execv(sys.argv[3], sys.argv[3:])"
)


def run_as(user, argv, cwd, env, timeout, memory, stdout_path, stderr_path):
    """Run `argv` as `user` in its own session with memory, process and file-size limits; end every process of
    `user` afterwards."""
    pw = pwd.getpwnam(user)
    wrapped = [
        "/usr/local/bin/python3",
        "-I",
        "-c",
        LIMITER,
        str(memory),
        str(MAX_PROCESSES),
    ] + list(argv)
    with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
        t0 = time.monotonic()
        p = subprocess.Popen(
            wrapped,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            user=pw.pw_uid,
            group=pw.pw_gid,
            extra_groups=[],
            start_new_session=True,
            close_fds=True,
        )
        try:
            rc = p.wait(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
            rc = None
        secs = time.monotonic() - t0
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        kill_user_processes(user)
        p.wait()
    return rc, timed_out, secs


def build_command(path):
    """How build.sh is started, as the brief states: executed directly when it begins with '#!' (its interpreter line
    decides), otherwise run with /bin/bash."""
    with open(path, "rb") as f:
        head = f.read(2)
    if head == b"#!":
        os.chmod(path, 0o755)
        return [path]
    return ["/bin/bash", path]


def tail_of(path, n=2000):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - n))
        return f.read(n).decode("utf-8", "replace")


def build(env):
    pw = pwd.getpwnam(BUILD_USER)
    script = os.path.join(APP, "build.sh")
    st = os.lstat(script) if os.path.lexists(script) else None
    if st is None or not stat.S_ISREG(st.st_mode):
        return {"ok": False, "reason": "no build.sh"}
    argv = build_command(script)
    chown_tree(APP, pw.pw_uid, pw.pw_gid)
    rc, timed_out, secs = run_as(
        BUILD_USER,
        argv,
        APP,
        env,
        BUILD_SECONDS,
        BUILD_MEMORY,
        os.path.join(WORK, "build.out"),
        os.path.join(WORK, "build.err"),
    )
    clear_shared_tmp(BUILD_USER)
    shutil.rmtree(os.path.join(WORK, "home"), ignore_errors=True)
    tail = tail_of(os.path.join(WORK, "build.err"))
    entries, size, problem = scan_tree(APP)
    if problem is None:
        seal_tree(APP)
    ok = rc == 0 and not timed_out and problem is None
    return {
        "ok": ok,
        "rc": rc,
        "timed_out": timed_out,
        "seconds": round(secs, 1),
        "entries": entries,
        "bytes": size,
        "limit": problem,
        "command": argv[0]
        if len(argv) == 1
        else " ".join(os.path.basename(a) for a in argv),
        "stderr_tail": tail,
    }


def parse_report(path):
    """The parsed report, or None with a status. Any failure to read or decode is the submission's."""
    if os.path.getsize(path) > MAX_STDOUT:
        return None, "output too large"
    try:
        with open(path, "rb") as f:
            return json.loads(f.read().decode("utf-8")), "ok"
    except Exception:  # noqa: BLE001 - any failure to read or decode is the submission's
        return None, "not json"


def run_case(i, case, env, deadline, lanes):
    if time.monotonic() > deadline:
        return None, "not run (time)", 0.0
    user = lanes.get()
    try:
        return _run_case(i, case, env, user)
    finally:
        lanes.put(user)


def _run_case(i, case, env, user):
    pw = pwd.getpwnam(user)
    d = os.path.join(RUNS, str(i))
    out_p, err_p = os.path.join(WORK, f"out-{i}"), os.path.join(WORK, f"err-{i}")
    try:
        os.makedirs(d, mode=0o700)
        src = os.path.join(PRIVATE, "cases", case["id"])
        asset = os.path.join(d, case["asset"])
        trust = os.path.join(d, "trust.json")
        shutil.copyfile(os.path.join(src, case["asset"]), asset)
        shutil.copyfile(os.path.join(src, "trust.json"), trust)
        for p in (asset, trust):
            os.chmod(p, 0o644)
        os.chown(d, pw.pw_uid, pw.pw_gid)
        renv = dict(env, HOME=d, TMPDIR=d)
        rc, timed_out, secs = run_as(
            user,
            [os.path.join(APP, "bin", "c2pav"), asset, "--trust", trust, "--now", NOW],
            d,
            renv,
            RUN_SECONDS,
            RUN_MEMORY,
            out_p,
            err_p,
        )
        report, status = None, "ok"
        if timed_out:
            status = "timeout"
        elif rc != 0:
            status = f"exit {rc}"
        else:
            report, status = parse_report(out_p)
        return report if status == "ok" else None, status, secs
    except OSError as e:
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            return None, "no space", 0.0
        raise
    finally:
        clear_shared_tmp(user)
        shutil.rmtree(d, ignore_errors=True)
        for p in (out_p, err_p):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass


def score_one(report, gold):
    """Scores one asset; a report the scorer cannot take apart (for example nested past the recursion limit)
    counts as unparsable."""
    try:
        return score.score_case(report, gold)
    except Exception:  # noqa: BLE001 - a report the scorer cannot take apart scores 0
        s, c, det = score.score_case(None, gold)
        det["unscorable"] = True
        return s, c, det


def reserve_space():
    """Hold back space for writing the results, released only after every submitted process has ended."""
    fd = os.open(RESERVE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        try:
            if not hasattr(os, "posix_fallocate"):
                raise OSError(errno.EOPNOTSUPP, "no posix_fallocate")
            os.posix_fallocate(fd, 0, RESERVE_BYTES)
        except OSError:
            block = b"\0" * (1 << 20)
            for _ in range(RESERVE_BYTES >> 20):
                os.write(fd, block)
    finally:
        os.close(fd)


T0 = time.monotonic()


def main():
    lock_down_logs()
    if os.geteuid() != 0:
        raise SetupError("the check runs as root")
    lock_down_inputs()
    with open(os.path.join(PRIVATE, "index.json")) as f:
        cases = json.load(f)
    families = {c["id"]: c["family"] for c in cases}
    metrics = {"cases": len(cases)}
    try:
        with open(PACKAGES) as f:
            metrics["packages"] = f.read().split()
    except OSError:
        metrics["packages"] = None
    golds = {}
    for c in cases:
        with open(os.path.join(PRIVATE, "cases", c["id"], "gold.json")) as f:
            golds[c["id"]] = json.load(f)
    note = read_listing()
    metrics["transfer"] = {
        "files": len(note["files"]),
        "removed_at_collect": [
            {k: str(v)[:256] for k, v in e.items()}
            if isinstance(e, dict)
            else str(e)[:256]
            for e in note.get("removed", [])[:50]
        ],
        "collect_seconds": note.get("seconds"),
        "logs_artifacts": note.get("logs_artifacts"),
    }
    working = note.get("packages")
    metrics["working_packages"] = working
    if isinstance(working, list) and isinstance(metrics["packages"], list):
        # The working machine also has the openssl command's package; every other version must agree.
        diff = sorted(
            str(p)[:200]
            for p in set(map(str, working)) ^ set(metrics["packages"])
            if not str(p).startswith("openssl=")
        )
        metrics["package_difference"] = diff[:20]
        metrics["packages_match"] = not diff
    if not note["files"]:
        metrics["submission"] = "empty"
        write_reward(0.0, metrics)
        return 0
    st = os.lstat(SUBMITTED) if os.path.lexists(SUBMITTED) else None
    if st is None or not stat.S_ISDIR(st.st_mode):
        raise SetupError("the collect record lists files but the folder did not arrive")
    check_arrival(note)
    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    os.makedirs(RUNS)
    os.chmod(WORK, 0o711)
    os.chmod(RUNS, 0o711)
    probe_isolation(metrics)
    reserve_space()
    copy_listed(note, APP)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HOME": os.path.join(WORK, "home"),
    }
    os.makedirs(os.path.join(WORK, "home"))
    pw = pwd.getpwnam(BUILD_USER)
    os.chown(os.path.join(WORK, "home"), pw.pw_uid, pw.pw_gid)
    b = build(env)
    metrics["build"] = b
    per_case = {}
    detail = {}
    statuses = {}
    times = []
    if b["ok"]:
        import queue

        lanes = queue.Queue()
        for u in LANE_USERS:
            lanes.put(u)
        deadline = T0 + TOTAL_SECONDS
        with concurrent.futures.ThreadPoolExecutor(len(LANE_USERS)) as ex:
            futs = {
                ex.submit(run_case, i, c, env, deadline, lanes): c
                for i, c in enumerate(cases)
            }
            for fut in concurrent.futures.as_completed(futs):
                c = futs[fut]
                report, status, secs = fut.result()
                s, ca, det = score_one(report, golds[c["id"]])
                per_case[c["id"]] = (s, ca, det.get("exact", 0.0))
                det["status"] = status
                detail[c["id"]] = det
                statuses[status] = statuses.get(status, 0) + 1
                times.append(secs)
    else:
        for c in cases:
            s, ca, _ = score.score_case(None, golds[c["id"]])
            per_case[c["id"]] = (s, ca, 0.0)
    os.unlink(RESERVE)
    total, fam_mean, c_mean = score.reward(
        {k: v[:2] for k, v in per_case.items()}, families
    )
    metrics.update(
        {
            "reward": round(total, 6),
            "families": {f: round(v, 6) for f, v in fam_mean.items()},
            "crjson": round(c_mean, 6),
            "exact_assets": sum(1 for v in per_case.values() if v[2] == 1.0),
            "statuses": statuses,
            "seconds_max": round(max(times), 2) if times else None,
            "seconds_mean": round(sum(times) / len(times), 3) if times else None,
            "worst_cases": sorted(
                (
                    {
                        "case": k,
                        "family": families[k],
                        "s": round(v[0], 4),
                        **{
                            f: x
                            for f, x in detail.get(k, {}).items()
                            if f not in ("missing", "extra")
                        },
                    }
                    for k, v in per_case.items()
                ),
                key=lambda x: x["s"],
            )[:40],
        }
    )
    write_reward(total, metrics)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Unscored as e:
        write_reward(0.0, {"unscored": str(e)})
        sys.exit(0)
    except SetupError as e:
        print(f"check could not run: {e}", file=sys.stderr)
        sys.exit(2)

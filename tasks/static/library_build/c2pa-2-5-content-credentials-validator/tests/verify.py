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

from verifier import score  # noqa: E402

SUBMITTED = "/app/validator"
LISTING = "/var/lib/c2pa-collect/listing.json"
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
SHARED_TMP = ("/tmp", "/var/tmp", "/dev/shm")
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


class SetupError(RuntimeError):
    """A fault of the checking machine or of the transfer: no reward may be written."""


class Unscored(Exception):
    """The submission cannot be graded for a reason of its own making: the reward is 0."""


def write_reward(value, metrics):
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)
    with open(os.path.join(LOGS, "reward.txt"), "w") as f:
        f.write(f"{value:.6f}\n")


def lock_down_logs():
    os.makedirs(LOGS, exist_ok=True)
    os.chown("/logs", 0, 0)
    os.chmod("/logs", 0o755)
    os.chown(LOGS, 0, 0)
    os.chmod(LOGS, 0o700)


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
        if rel.startswith(("/", "..")):
            raise SetupError(f"listed path outside the folder: {rel}")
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


def tree_bytes(root):
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        for n in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, n)).st_size
            except FileNotFoundError:
                pass
    return total


def seal_tree(root):
    """Root-owned, readable by all, writable by nobody else; programs in bin/ executable. Entries that are neither
    regular files nor directories (links, FIFOs, sockets, devices) made by the build are removed first, so that no
    mode change can reach outside the folder."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for n in list(dirnames) + list(filenames):
            p = os.path.join(dirpath, n)
            s = os.lstat(p)
            if not (stat.S_ISDIR(s.st_mode) or stat.S_ISREG(s.st_mode)):
                os.unlink(p)
                if n in dirnames:
                    dirnames.remove(n)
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


def build(env):
    pw = pwd.getpwnam(BUILD_USER)
    chown_tree(APP, pw.pw_uid, pw.pw_gid)
    if not os.path.isfile(os.path.join(APP, "build.sh")):
        return {"ok": False, "reason": "no build.sh"}
    rc, timed_out, secs = run_as(
        BUILD_USER,
        ["/bin/sh", "build.sh"],
        APP,
        env,
        BUILD_SECONDS,
        BUILD_MEMORY,
        os.path.join(WORK, "build.out"),
        os.path.join(WORK, "build.err"),
    )
    clear_shared_tmp(BUILD_USER)
    shutil.rmtree(os.path.join(WORK, "home"), ignore_errors=True)
    seal_tree(APP)
    with open(os.path.join(WORK, "build.err"), "rb") as f:
        tail = f.read()[-2000:].decode("utf-8", "replace")
    size = tree_bytes(APP)
    ok = rc == 0 and not timed_out and size <= MAX_APP_BYTES
    return {
        "ok": ok,
        "rc": rc,
        "timed_out": timed_out,
        "seconds": round(secs, 1),
        "bytes": size,
        "stderr_tail": tail,
    }


def parse_report(path):
    """The parsed report, or None with a status. Any failure to read or decode is the submission's."""
    if os.path.getsize(path) > MAX_STDOUT:
        return None, "output too large"
    try:
        with open(path, "rb") as f:
            return json.loads(f.read().decode("utf-8")), "ok"
    except Exception:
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
    except Exception:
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
        "removed_at_collect": note.get("removed", [])[:50],
        "collect_seconds": note.get("seconds"),
    }
    st = os.lstat(SUBMITTED) if os.path.lexists(SUBMITTED) else None
    if not note["files"] or st is None or not stat.S_ISDIR(st.st_mode):
        metrics["submission"] = "missing or empty"
        write_reward(0.0, metrics)
        return 0
    check_arrival(note)
    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    os.makedirs(RUNS)
    os.chmod(WORK, 0o711)
    os.chmod(RUNS, 0o711)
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
                        **detail.get(k, {}),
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

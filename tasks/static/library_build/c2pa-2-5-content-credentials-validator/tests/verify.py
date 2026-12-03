"""Build the submitted validator in a fresh copy, run it once per private asset as an unprivileged user, and
compare each report with the expected one."""

import concurrent.futures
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
WORK = "/work"
APP = "/work/app"
RUNS = "/work/runs"
LOGS = "/logs/verifier"
RUN_USER = "c2pav"
NOW = "2027-01-15T00:00:00Z"
BUILD_SECONDS = 600
RUN_SECONDS = 45
RUN_MEMORY = 2 * 1024**3
TOTAL_SECONDS = 5000
MAX_STDOUT = 32 * 1024 * 1024
LANES = 3


class SetupError(RuntimeError):
    """A fault of the checking machine itself: no reward may be written."""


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


def check_listing():
    """Compare the arrived folder with the listing written when the session ended (when there is one)."""
    if not os.path.exists(LISTING):
        return {"listing": "absent"}
    with open(LISTING) as f:
        note = json.load(f)
    missing = []
    for e in note.get("files", []):
        p = os.path.join(SUBMITTED, e["path"])
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            missing.append(e["path"])
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_size != e["size"]:
            missing.append(e["path"])
    if missing:
        raise SetupError(
            f"{len(missing)} files did not arrive intact, e.g. {missing[:5]}"
        )
    return {
        "listing": "ok",
        "files": len(note.get("files", [])),
        "removed_at_collect": note.get("removed", [])[:50],
        "listing_complete": note.get("complete"),
    }


def copy_tree(src, dst, modes):
    os.makedirs(dst)
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        rel = os.path.relpath(dirpath, src)
        target = dst if rel == "." else os.path.join(dst, rel)
        for d in list(dirnames):
            s = os.lstat(os.path.join(dirpath, d))
            if stat.S_ISDIR(s.st_mode):
                os.makedirs(os.path.join(target, d), exist_ok=True)
            else:
                dirnames.remove(d)
        for fn in filenames:
            sp = os.path.join(dirpath, fn)
            s = os.lstat(sp)
            if not stat.S_ISREG(s.st_mode):
                continue
            dp = os.path.join(target, fn)
            shutil.copyfile(sp, dp, follow_symlinks=False)
            mode = modes.get(os.path.relpath(sp, src), s.st_mode & 0o777)
            os.chmod(dp, (mode & 0o755) | 0o644)


def chown_tree(root, uid, gid):
    for dirpath, dirnames, filenames in os.walk(root):
        os.lchown(dirpath, uid, gid)
        for n in filenames + dirnames:
            os.lchown(os.path.join(dirpath, n), uid, gid)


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


def kill_user_processes(uid):
    for _ in range(3):
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    if os.stat(f"/proc/{pid}").st_uid == uid:
                        os.kill(int(pid), signal.SIGKILL)
                except (FileNotFoundError, ProcessLookupError, PermissionError):
                    pass
        time.sleep(0.1)


LIMITER = (
    "import os, resource, sys; m = int(sys.argv[1]); "
    "resource.setrlimit(resource.RLIMIT_AS, (m, m)); "
    "resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 29, 1 << 29)); "
    "resource.setrlimit(resource.RLIMIT_CORE, (0, 0)); "
    "os.execv(sys.argv[2], sys.argv[2:])"
)


def run_as(user, argv, cwd, env, timeout, memory, stdout_path, stderr_path):
    """Run `argv` as `user` in its own session with memory/file-size limits; kill the whole session afterwards."""
    pw = pwd.getpwnam(user)
    wrapped = ["/usr/local/bin/python3", "-I", "-c", LIMITER, str(memory)] + list(argv)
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
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        if timed_out:
            p.wait()
    return rc, timed_out, time.monotonic() - t0


def build(env):
    pw = pwd.getpwnam(RUN_USER)
    chown_tree(APP, pw.pw_uid, pw.pw_gid)
    if not os.path.isfile(os.path.join(APP, "build.sh")):
        return {"ok": False, "reason": "no build.sh"}
    rc, timed_out, secs = run_as(
        RUN_USER,
        ["/bin/sh", "build.sh"],
        APP,
        env,
        BUILD_SECONDS,
        8 * 1024**3,
        os.path.join(WORK, "build.out"),
        os.path.join(WORK, "build.err"),
    )
    kill_user_processes(pw.pw_uid)
    seal_tree(APP)
    with open(os.path.join(WORK, "build.err"), "rb") as f:
        tail = f.read()[-2000:].decode("utf-8", "replace")
    return {
        "ok": rc == 0 and not timed_out,
        "rc": rc,
        "timed_out": timed_out,
        "seconds": round(secs, 1),
        "stderr_tail": tail,
    }


def run_case(i, case, env, deadline):
    if time.monotonic() > deadline:
        return None, "not run (time)", 0.0
    pw = pwd.getpwnam(RUN_USER)
    d = os.path.join(RUNS, str(i))
    os.makedirs(d, mode=0o700)
    src = os.path.join(PRIVATE, "cases", case["id"])
    asset = os.path.join(d, case["asset"])
    trust = os.path.join(d, "trust.json")
    shutil.copyfile(os.path.join(src, case["asset"]), asset)
    shutil.copyfile(os.path.join(src, "trust.json"), trust)
    for p in (asset, trust):
        os.chmod(p, 0o644)
    os.chown(d, pw.pw_uid, pw.pw_gid)
    out_p, err_p = os.path.join(WORK, f"out-{i}"), os.path.join(WORK, f"err-{i}")
    renv = dict(env, HOME=d, TMPDIR=d)
    rc, timed_out, secs = run_as(
        RUN_USER,
        [os.path.join(APP, "bin", "c2pav"), asset, "--trust", trust, "--now", NOW],
        d,
        renv,
        RUN_SECONDS,
        RUN_MEMORY,
        out_p,
        err_p,
    )
    report = None
    status = "ok"
    if timed_out:
        status = "timeout"
    elif rc != 0:
        status = f"exit {rc}"
    elif os.path.getsize(out_p) > MAX_STDOUT:
        status = "output too large"
    else:
        try:
            with open(out_p, "rb") as f:
                report = json.loads(f.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            status = "not json"
    shutil.rmtree(d, ignore_errors=True)
    for p in (out_p, err_p):
        os.unlink(p)
    return report if status == "ok" else None, status, secs


T0 = time.monotonic()


def main():
    lock_down_logs()
    if os.geteuid() != 0:
        raise SetupError("the check runs as root")
    with open(os.path.join(PRIVATE, "index.json")) as f:
        cases = json.load(f)
    families = {c["id"]: c["family"] for c in cases}
    metrics = {"cases": len(cases)}
    st = os.lstat(SUBMITTED) if os.path.lexists(SUBMITTED) else None
    if st is None or not stat.S_ISDIR(st.st_mode):
        metrics["submission"] = "missing"
        write_reward(0.0, metrics)
        return 0
    metrics["transfer"] = check_listing()
    modes = {}
    if os.path.exists(LISTING):
        with open(LISTING) as f:
            modes = {e["path"]: e["mode"] for e in json.load(f).get("files", [])}
    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    os.makedirs(RUNS)
    os.chmod(WORK, 0o711)
    os.chmod(RUNS, 0o711)
    copy_tree(SUBMITTED, APP, modes)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HOME": os.path.join(WORK, "home"),
    }
    os.makedirs(os.path.join(WORK, "home"), exist_ok=True)
    pw = pwd.getpwnam(RUN_USER)
    os.chown(os.path.join(WORK, "home"), pw.pw_uid, pw.pw_gid)
    b = build(env)
    metrics["build"] = b
    per_case = {}
    detail = {}
    statuses = {}
    times = []
    if b["ok"]:
        golds = {}
        for c in cases:
            with open(os.path.join(PRIVATE, "cases", c["id"], "gold.json")) as f:
                golds[c["id"]] = json.load(f)
        with concurrent.futures.ThreadPoolExecutor(LANES) as ex:
            deadline = T0 + TOTAL_SECONDS
            futs = {
                ex.submit(run_case, i, c, env, deadline): c for i, c in enumerate(cases)
            }
            for fut in concurrent.futures.as_completed(futs):
                c = futs[fut]
                report, status, secs = fut.result()
                s, ca, det = score.score_case(report, golds[c["id"]])
                per_case[c["id"]] = (s, ca)
                det["status"] = status
                detail[c["id"]] = det
                statuses[status] = statuses.get(status, 0) + 1
                times.append(secs)
        kill_user_processes(pw.pw_uid)
    else:
        for c in cases:
            with open(os.path.join(PRIVATE, "cases", c["id"], "gold.json")) as f:
                g = json.load(f)
            per_case[c["id"]] = score.score_case(None, g)[:2]
    total, fam_mean, c_mean = score.reward(per_case, families)
    metrics.update(
        {
            "reward": round(total, 6),
            "families": {f: round(v, 6) for f, v in fam_mean.items()},
            "crjson": round(c_mean, 6),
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
    except SetupError as e:
        print(f"check could not run: {e}", file=sys.stderr)
        sys.exit(2)

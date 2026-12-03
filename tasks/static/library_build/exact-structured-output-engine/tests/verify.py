#!/usr/bin/python3 -I
"""Build the submitted engine from source and score it on the recorded sessions.

1. The hand-off manifest (written by the root hook when the session ended) must be there: it lists every
   file of /app/engine with its size, SHA-256 and execute bit. A tree the hook did not hand over (no
   folder, over the size limits, processes it could not stop) scores 0 with the hook's reason. Every
   listed file must have arrived intact. The listed files, and only those, are copied into a build folder
   owned by the unprivileged user `engine`, with the execute bits the manifest records, and `build.sh`
   runs there as that user, offline, for at most 15 minutes. The tree is then made root-owned and
   read-only.
2. A calibration loop runs on every serving core at once, as the sessions will, and gives this machine's
   speed factor c (1 on the reference machine, clamped to [1, 5]); every time limit below is multiplied
   by c.
3. Sessions run on half the machine's cores (one session per physical core where the topology says so),
   each serving core with its own unprivileged user (`engine1`, `engine2`, ...). Every recorded session
   runs in a fresh engine process pinned to its core, with 3 GB of address space, its own empty working
   folder, and SESSION_S * c seconds for everything: start, `vocab`, `compile` and the whole session.
   After a session its user's leftover processes and System V objects are removed. The session's
   checkpoints are the compile answer, then every mask (with the `accepting` answer); before the masks
   the schema is freed, compiled again and the response reset, and every `advance` and `rollback` of the
   session must answer `ok`, except the advances of tokens the mask refuses, which must answer `no`. The
   first wrong answer ends the session.
4. Credit. For a schema with documents, the compile answer alone earns nothing: with k the checkpoints
   right in a row, n the session's checkpoints and k0 = max(1, the checkpoints engine-current gets right),
   credit = 1/2 (k - k0) / (n - k0) + 1/2 [k = n]. For a schema that must be refused (unsat,
   unsupported) the session is the compile answer alone; it earns its credit only for an engine that
   gives at least one exact mask in some session.
5. E = sum of family weight * mean session credit, over 100. For the pairs on the in-house vocabulary,
   s = mean credit of the pair * (1/2 min(1, COMPILE_MS * c / median compile time) + 1/2 min(1, MASK_MS * c /
   median mask time)), over the pair's sessions; T = sum of family weight * mean s, over 100.
   Reward = E * (0.4 + 0.6 T).

An evaluation fault (no hand-off manifest, an artifact lost or changed in transfer, a missing recorded
file, a fault of this program) ends this program with an error and no reward; anything the submission
does wrong scores.
"""

import hashlib
import json
import os
import pwd
import selectors
import shutil
import signal
import stat
import statistics
import subprocess
import sys
import threading
import time

ENGINE_SRC = "/app/engine"
MANIFEST = "/var/lib/ssm-handoff/out/manifest.json"
TRUTH = "/tests/private"
PUBLIC_VOCAB = "/opt/ssm-vocab"
WORK = "/var/lib/ssm-grade"
LOGS = "/logs/verifier"
BUILD_USER = "engine"
SESSION_USER = "engine{}"
MAX_WORKERS = 8

WEIGHTS = {
    "F1": 2,
    "F2": 8,
    "F3": 7,
    "F4": 7,
    "F5": 12,
    "F6": 9,
    "F7": 16,
    "F8": 8,
    "F9": 12,
    "F10": 8,
    "F11": 11,
}
BUILD_S = 900
SESSION_S = 40.0
COMPILE_MS = 2000.0
MASK_MS = 600.0
GRADE_BUDGET_S = 12000.0
ADDRESS_SPACE = 3 << 30
PRLIMIT = "/usr/bin/prlimit"
TASKSET = "/usr/bin/taskset"
IPCRM = "/usr/bin/ipcrm"
PKILL = "/usr/bin/pkill"
CAL_REF_S = 0.115
CAL_CLAMP = (1.0, 5.0)
# The same work as /app/bin/calibrate: a fixed loop of dictionary, tuple and string work, best of seven.
CAL_SOURCE = """
import time
def loop():
    d = {}
    acc = 0
    for i in range(120000):
        k = (i * 2654435761) & 0xFFFF
        t = (k, i & 7, "x%d" % (k & 255))
        d[t] = d.get(t, 0) + 1
        acc ^= hash(t[2]) & 0xFF
    s = sorted(d.items())[:1000]
    return acc + len(s)
best = None
for _ in range(7):
    t0 = time.perf_counter()
    loop()
    dt = time.perf_counter() - t0
    best = dt if best is None else min(best, dt)
print(best)
"""


class EvaluationFault(Exception):
    pass


# ----------------------------------------------------------------------------------- hand-off and build
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_manifest():
    """The hook's manifest; without it nothing tells a complete copy from a damaged one."""
    if not os.path.isfile(MANIFEST):
        raise EvaluationFault("no hand-off manifest")
    try:
        with open(MANIFEST) as f:
            man = json.load(f)
        files = man["files"]
        record = man["record"]
        if not isinstance(files, dict) or not isinstance(record, dict):
            raise TypeError("files and record must be objects")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise EvaluationFault(f"unreadable hand-off manifest: {e}") from None
    return man


def check_arrival(files):
    """Every file the manifest lists must have arrived with its size and digest."""
    for rel, entry in files.items():
        size, digest = entry[0], entry[1]
        p = os.path.join(ENGINE_SRC, rel)
        st = os.lstat(p) if os.path.lexists(p) else None
        if (
            st is None
            or not stat.S_ISREG(st.st_mode)
            or st.st_size != size
            or sha256_file(p) != digest
        ):
            raise EvaluationFault("the engine tree arrived incomplete: " + rel)


def stage(dst, files, dirs, uid, gid):
    """Copy the listed files (regular files only) with the execute bits the manifest records."""
    os.makedirs(dst)
    for rel in dirs:
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
    for rel, entry in files.items():
        out = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copyfile(os.path.join(ENGINE_SRC, rel), out, follow_symlinks=False)
        executable = entry[2] if len(entry) > 2 else 0
        os.chmod(out, 0o755 if executable else 0o644)
    if os.geteuid() == 0:
        for root, ds, fs in os.walk(dst):
            os.chown(root, uid, gid)
            for x in fs:
                os.chown(os.path.join(root, x), uid, gid)
    return len(files)


def lock_tree(path):
    root_owned = os.geteuid() == 0
    for root, dirs, files in os.walk(path):
        if root_owned:
            os.chown(root, 0, 0)
        os.chmod(root, 0o755)
        for x in files:
            p = os.path.join(root, x)
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):
                os.unlink(p)
                continue
            if root_owned:
                os.chown(p, 0, 0)
            os.chmod(p, 0o755 if st.st_mode & 0o111 else 0o644)


def user_env(home):
    return {
        "PATH": "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": home,
        "TMPDIR": home,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "CARGO_HOME": os.path.join(home, ".cargo"),
        "CARGO_NET_OFFLINE": "true",
        "RUSTUP_HOME": "/usr/local/rustup",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def user_entry(name):
    return pwd.getpwnam(name)


def as_user(pw):
    """Popen arguments that run a child as an unprivileged user (only root can switch)."""
    if os.geteuid() != 0:
        return {}
    return {"user": pw.pw_uid, "group": pw.pw_gid, "extra_groups": []}


def kill_user(uid):
    """Remove every process and System V object of one unprivileged user. It is called only when no
    session of that user runs: after the build, after each session for that session's own user, and
    once all sessions have ended."""
    if uid == os.getuid():
        return
    for _ in range(3):
        out = subprocess.run(
            [PKILL, "-KILL", "-U", str(uid)], capture_output=True, check=False
        )
        if out.returncode == 1:
            break
        time.sleep(0.2)
    # /proc/sysvipc rows: key, id, perms, ...; the owner's uid is field 7 for shm and msg, 4 for sem.
    for kind, flag, uid_field in (("shm", "-m", 7), ("msg", "-q", 7), ("sem", "-s", 4)):
        try:
            with open("/proc/sysvipc/" + kind) as f:
                rows = f.read().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            col = row.split()
            if len(col) > uid_field and col[uid_field] == str(uid):
                subprocess.run([IPCRM, flag, col[1]], capture_output=True, check=False)


def build(tree, pw):
    home = os.path.join(WORK, "build-home")
    os.makedirs(home)
    if os.geteuid() == 0:
        os.chown(home, pw.pw_uid, pw.pw_gid)
    os.chmod(home, 0o700)
    if not os.path.isfile(os.path.join(tree, "build.sh")):
        return "no build.sh"
    t0 = time.monotonic()
    try:
        with open(os.path.join(LOGS, "build.log"), "wb") as log:
            p = subprocess.Popen(
                ["/bin/bash", "./build.sh"],
                cwd=tree,
                env=user_env(home),
                **as_user(pw),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                rc = p.wait(timeout=BUILD_S)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                rc = "timeout"
    finally:
        kill_user(pw.pw_uid)
    trim_log(os.path.join(LOGS, "build.log"))
    shutil.rmtree(home, ignore_errors=True)
    exe = os.path.join(tree, "bin", "ssm")
    status = "ok" if rc == 0 else f"build.sh ended with {rc}"
    if rc == 0 and not os.path.isfile(exe):
        status = "no bin/ssm after the build"
    return status if status != "ok" else ("ok", time.monotonic() - t0)


def trim_log(path, limit=1 << 20):
    try:
        if os.path.getsize(path) > limit:
            with open(path, "rb") as f:
                head = f.read(limit // 2)
                f.seek(-limit // 2, 2)
                tail = f.read()
            with open(path, "wb") as f:
                f.write(head + b"\n...\n" + tail)
    except OSError:
        pass


# ----------------------------------------------------------------------------------- cores and speed
def allowed_cpus():
    cpus = (
        sorted(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else list(range(os.cpu_count() or 1))
    )
    quota = None
    for path, scale in (
        ("/sys/fs/cgroup/cpu.max", None),
        ("/sys/fs/cgroup/cpu/cpu.cfs_quota_us", 1),
    ):
        try:
            with open(path) as f:
                words = f.read().split()
            if scale is None:
                if words[0] != "max":
                    quota = -(-int(words[0]) // int(words[1]))
            else:
                q = int(words[0])
                with open("/sys/fs/cgroup/cpu/cpu.cfs_period_us") as f:
                    period = int(f.read().split()[0])
                if q > 0:
                    quota = -(-q // period)
            break
        except (OSError, ValueError, IndexError):
            continue
    return cpus, (min(len(cpus), quota) if quota else len(cpus))


def serving_cores(cpus, usable):
    """Half the usable cores, one per physical core where the topology is readable."""
    n = max(1, min(MAX_WORKERS, usable // 2))
    if len(cpus) <= 1:
        return [None]
    seen, first, rest = set(), [], []
    for c in cpus:
        try:
            with open(
                f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list"
            ) as f:
                key = f.read().strip()
        except OSError:
            key = None
        if key is None:
            (first if c % 2 == 0 else rest).append(c)
        elif key in seen:
            rest.append(c)
        else:
            seen.add(key)
            first.append(c)
    return (first + rest)[:n]


def calibrate(cores):
    """The calibration loop on every serving core at once; the slowest core sets c."""
    procs = []
    for cpu in cores:
        cmd = [sys.executable, "-I", "-c", CAL_SOURCE]
        if cpu is not None and os.path.exists(TASKSET):
            cmd = [TASKSET, "-c", str(cpu), *cmd]
        procs.append(subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True))
    bests = []
    for p in procs:
        out, _ = p.communicate(timeout=600)
        if p.returncode != 0:
            raise EvaluationFault("the calibration loop failed")
        bests.append(float(out.strip()))
    worst = max(bests)
    return max(CAL_CLAMP[0], min(CAL_CLAMP[1], worst / CAL_REF_S)), bests


# ----------------------------------------------------------------------------------- sessions
class Proc:
    def __init__(self, exe, cwd, pw, cpu, deadline):
        self.deadline = deadline
        self.buf = b""

        # The limits and the core are set by util-linux's prlimit and taskset, so that nothing but exec
        # runs between fork and exec in this threaded program.
        cmd = [exe, "serve"]
        if os.path.exists(PRLIMIT):
            cmd = [PRLIMIT, f"--as={ADDRESS_SPACE}", "--core=0", "--", *cmd]
        if cpu is not None and os.path.exists(TASKSET):
            cmd = [TASKSET, "-c", str(cpu), *cmd]
        self.p = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=user_env(cwd),
            **as_user(pw),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.p.stdout, selectors.EVENT_READ)

    def request(self, line, limit):
        """Send one request; return (answer, seconds) or (None, seconds) on a timeout, an exit or junk."""
        t0 = time.perf_counter()
        try:
            self.p.stdin.write(line.encode() + b"\n")
            self.p.stdin.flush()
        except (BrokenPipeError, OSError):
            return None, 0.0
        while b"\n" not in self.buf:
            left = self.deadline - time.monotonic()
            if left <= 0 or len(self.buf) > limit:
                return None, time.perf_counter() - t0
            if not self.sel.select(timeout=left):
                return None, time.perf_counter() - t0
            chunk = os.read(self.p.stdout.fileno(), 1 << 20)
            if not chunk:
                return None, time.perf_counter() - t0
            self.buf += chunk
        dt = time.perf_counter() - t0
        line, self.buf = self.buf.split(b"\n", 1)
        try:
            return line.decode("ascii").rstrip("\r"), dt
        except UnicodeDecodeError:
            return None, dt

    def close(self):
        try:
            os.killpg(self.p.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        self.sel.close()


def run_session(exe, pw, cpu, pair, unit, vocab_path, nbytes, size, factor, budget_end):
    """Returns (k, n, compile_s or None, mask times, first-mismatch note). `pw` is this serving core's
    own user: no other session runs as it while this one does."""
    ops = unit["ops"] if unit is not None else []
    n = 1 + sum(1 for op in ops if op[0] == "m")
    if time.monotonic() > budget_end:
        return 0, n, None, [], "not reached"
    d = os.path.join(
        WORK, "run", "{}-{}".format(pair["id"], unit["kind"] if unit else "compile")
    )
    os.makedirs(d)
    os.chmod(d, 0o700)
    shutil.copyfile(
        os.path.join(TRUTH, "schemas", pair["schema"]), os.path.join(d, "schema.json")
    )
    if os.geteuid() == 0:
        os.chown(d, pw.pw_uid, pw.pw_gid)
        os.chown(os.path.join(d, "schema.json"), pw.pw_uid, pw.pw_gid)
    deadline = min(
        time.monotonic() + SESSION_S * factor, budget_end + SESSION_S * factor
    )
    proc = None
    k, ctime, times, note = 0, None, [], ""
    try:
        try:
            proc = Proc(exe, d, pw, cpu, deadline)
        except OSError as e:
            return 0, n, None, [], f"could not start: {e.strerror}"
        ans, _ = proc.request("vocab " + vocab_path, 256)
        if ans is None or ans.split(" ")[:2] != ["ok", str(size)]:
            return (
                0,
                n,
                None,
                [],
                "vocab answer %r" % (ans if ans is None else ans[:40]),
            )
        ans, ctime = proc.request(
            "compile {} {}".format(pair["mode"], os.path.join(d, "schema.json")), 256
        )
        if ans is None:
            return 0, n, None, [], "no compile answer"
        word = ans.split(" ")[0]
        if word != pair["compile"]:
            return (
                0,
                n,
                ctime,
                [],
                "compile {}, want {}".format(word[:12], pair["compile"]),
            )
        k = 1
        if ops:
            # The schema is dropped and compiled again, and the response reset, before the session.
            ans, _ = proc.request("free", 64)
            if ans != "ok":
                return (
                    k,
                    n,
                    ctime,
                    [],
                    "free answered %r" % (ans if ans is None else ans[:16]),
                )
            ans, _ = proc.request(
                "compile {} {}".format(pair["mode"], os.path.join(d, "schema.json")),
                256,
            )
            if ans is None or ans.split(" ")[0] != "ok":
                note = "second compile answered %r" % (ans if ans is None else ans[:16])
                return k, n, ctime, [], note
            ans, _ = proc.request("reset", 64)
            if ans != "ok":
                return (
                    k,
                    n,
                    ctime,
                    [],
                    "reset answered %r" % (ans if ans is None else ans[:16]),
                )
        mlen = 5 + 2 * nbytes
        for op in ops:
            if op[0] == "m":
                ans, dt = proc.request("mask", mlen + 16)
                if ans is None or len(ans) != mlen or not ans.startswith("mask "):
                    note = "mask answer missing or malformed"
                    break
                try:
                    raw = bytes.fromhex(ans[5:])
                except ValueError:
                    note = "mask is not hex"
                    break
                times.append(dt)
                got = hashlib.sha256(raw).hexdigest()
                if got != op[1]:
                    pc = int.from_bytes(raw, "little").bit_count()
                    side = "over" if pc > op[2] else "under"
                    note = f"mask differs: {pc} allowed, {op[2]} expected ({side})"
                    break
                ans, _ = proc.request("accepting", 64)
                if ans not in ("yes", "no") or (ans == "yes") != op[3]:
                    note = "accepting answer %r" % (ans if ans is None else ans[:8])
                    break
                k += 1
            elif op[0] == "a":
                ans, _ = proc.request(f"advance {op[1]}", 64)
                if ans != "ok":
                    note = "advance refused"
                    break
            elif op[0] == "x":
                ans, _ = proc.request(f"advance {op[1]}", 64)
                if ans != "no":
                    note = f"advance of a refused token answered {ans if ans is None else ans[:8]!r}"
                    break
            else:
                ans, _ = proc.request(f"rollback {op[1]}", 64)
                if ans != "ok":
                    note = "rollback refused"
                    break
        return k, n, ctime, times, note
    finally:
        if proc is not None:
            proc.close()
        kill_user(pw.pw_uid)
        shutil.rmtree(d, ignore_errors=True)


def credit(k, n, k0, refusal, served):
    """A session's credit (step 4 of the module docstring)."""
    if refusal:
        return 1.0 if served and k >= n else 0.0
    k0 = max(1, k0)
    if n <= k0:
        return 0.0
    prefix = max(0.0, min(1.0, (k - k0) / (n - k0)))
    return 0.5 * prefix + 0.5 * (1.0 if k >= n else 0.0)


def p95(xs):
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, int(0.95 * (len(s) - 1) + 0.999999))]


# ----------------------------------------------------------------------------------- main
def main():
    t_start = time.monotonic()
    os.makedirs(LOGS, exist_ok=True)
    metrics = {"weights": WEIGHTS}
    for p in (os.path.join(TRUTH, "pairs.jsonl"), os.path.join(TRUTH, "inhouse.vocab")):
        if not os.path.isfile(p):
            raise EvaluationFault("missing " + p)
    build_pw = user_entry(BUILD_USER)
    if os.path.isdir(WORK):
        shutil.rmtree(WORK)
    os.makedirs(WORK)
    os.chmod(WORK, 0o755)
    if os.geteuid() == 0:
        for d in ("/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/dev/mqueue"):
            if os.path.isdir(d):
                os.chmod(d, 0o755)
    reward = 0.0

    man = read_manifest()
    record = man["record"]
    metrics["handoff"] = {
        "state": record.get("state"),
        "removed": record.get("removed", 0),
        "removed_paths": record.get("removed_paths", [])[:20],
    }
    if record.get("state") != "handed over":
        metrics["build"] = "not handed over: {}".format(record.get("state"))
        return finish(metrics, reward)
    files = man["files"]
    if not os.path.isdir(ENGINE_SRC) or os.path.islink(ENGINE_SRC):
        if files:
            raise EvaluationFault("the engine tree did not arrive")
        metrics["build"] = "no /app/engine folder"
        return finish(metrics, reward)
    check_arrival(files)
    metrics["manifest_files"] = len(files)
    tree = os.path.join(WORK, "engine")
    metrics["staged_files"] = stage(
        tree, files, man.get("dirs", []), build_pw.pw_uid, build_pw.pw_gid
    )
    b = build(tree, build_pw)
    if not isinstance(b, tuple):
        metrics["build"] = b
        return finish(metrics, reward)
    metrics["build"] = "ok"
    metrics["build_s"] = round(b[1], 1)
    lock_tree(tree)
    exe = os.path.join(tree, "bin", "ssm")
    os.chmod(exe, 0o755)

    cpus, usable = allowed_cpus()
    cores = serving_cores(cpus, usable)
    workers = len(cores)
    session_pws = [user_entry(SESSION_USER.format(w + 1)) for w in range(workers)]
    factor, cal = calibrate(cores)
    metrics["speed_factor"] = round(factor, 3)
    metrics["calibration_s"] = [round(x, 4) for x in cal]
    metrics["serving_cores"] = cores
    metrics["usable_cpus"] = usable

    vdir = os.path.join(WORK, "vocab")
    os.makedirs(vdir)
    os.chmod(vdir, 0o755)
    vocab_paths = {}
    for name in ("qwen3", "o200k", "tekken"):
        src = os.path.join(PUBLIC_VOCAB, name + ".vocab")
        if not os.path.isfile(src):
            raise EvaluationFault("missing vocabulary " + name)
        vocab_paths[name] = os.path.join(vdir, name + ".vocab")
        shutil.copyfile(src, vocab_paths[name])
    vocab_paths["inhouse"] = os.path.join(vdir, "inhouse.vocab")
    shutil.copyfile(os.path.join(TRUTH, "inhouse.vocab"), vocab_paths["inhouse"])
    sizes = {}
    for name, p in vocab_paths.items():
        os.chmod(p, 0o644)
        with open(p, encoding="ascii") as f:
            f.readline()
            f.readline()
            sizes[name] = int(f.readline().split()[1])
    os.makedirs(os.path.join(WORK, "run"))
    os.chmod(os.path.join(WORK, "run"), 0o711)

    pairs = []
    with open(os.path.join(TRUTH, "pairs.jsonl")) as f:
        for line in f:
            pairs.append(json.loads(line))
    jobs = []
    for pair in pairs:
        if pair["units"]:
            for u in pair["units"]:
                jobs.append((pair, u))
        else:
            jobs.append((pair, None))
    by_fam = {}
    for j in jobs:
        by_fam.setdefault(j[0]["family"], []).append(j)
    order = []
    while any(by_fam.values()):
        for fam in sorted(by_fam):
            if by_fam[fam]:
                order.append(by_fam[fam].pop(0))
    budget_end = t_start + GRADE_BUDGET_S
    results = [None] * len(order)
    lock = threading.Lock()
    nxt = [0]
    faults = []
    walls = [0.0] * len(order)

    def worker(w):
        cpu = cores[w]
        pw = session_pws[w]
        while True:
            with lock:
                i = nxt[0]
                nxt[0] += 1
            if i >= len(order):
                return
            pair, unit = order[i]
            vn = pair["vocab"]
            nb = (sizes[vn] + 7) // 8
            try:
                t_s = time.monotonic()
                results[i] = run_session(
                    exe,
                    pw,
                    cpu,
                    pair,
                    unit,
                    vocab_paths[vn],
                    nb,
                    sizes[vn],
                    factor,
                    budget_end,
                )
                walls[i] = time.monotonic() - t_s
            except Exception as e:  # noqa: BLE001 - any fault here is this program's, not the engine's
                faults.append("{}: {!r}".format(pair["id"], e))
                return

    ts = [threading.Thread(target=worker, args=(w,)) for w in range(workers)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    for pw in session_pws:
        kill_user(pw.pw_uid)
    if faults or any(r is None for r in results):
        raise EvaluationFault("grading stopped: " + "; ".join(faults[:3]))

    # An engine that gives no exact mask anywhere earns nothing for refusing schemas.
    served = any(
        unit is not None and res[0] >= 2 for (pair, unit), res in zip(order, results)
    )
    fam_credit = {f: [] for f in WEIGHTS}
    pair_units = {}
    notes = {}
    over = under = 0
    full = 0
    all_masks = []
    failed = []
    for (pair, unit), res in zip(order, results):
        k, n, ctime, times, note = res
        k0 = unit["ship"] if unit is not None else pair["ship"]
        c = credit(k, n, k0, unit is None, served)
        fam_credit[pair["family"]].append(c)
        if k == n:
            full += 1
        pu = pair_units.setdefault(
            pair["id"], {"pair": pair, "credits": [], "compile": [], "masks": []}
        )
        pu["credits"].append(c)
        if ctime is not None:
            pu["compile"].append(ctime)
        pu["masks"].extend(times)
        all_masks.extend(times)
        if note and len(failed) < 40:
            failed.append(
                f"{pair['id']} {unit['kind'] if unit else 'compile'} k={k}/{n}: {note}"
            )
        if note:
            key = note.split(":")[0].split(" (")[0]
            notes[key] = notes.get(key, 0) + 1
            over += "(over)" in note
            under += "(under)" in note
    p = {f: (sum(v) / len(v) if v else 0.0) for f, v in fam_credit.items()}
    E = sum(WEIGHTS[f] * p[f] for f in WEIGHTS) / sum(WEIGHTS.values())
    fam_speed = {f: [] for f in WEIGHTS}
    slow = []
    for pid, pu in pair_units.items():
        pair = pu["pair"]
        if pair["vocab"] != "inhouse":
            continue
        pc = sum(pu["credits"]) / len(pu["credits"])
        if pu["compile"]:
            ct = statistics.median(pu["compile"])
            cs = min(1.0, COMPILE_MS / 1000.0 * factor / ct) if ct > 0 else 1.0
        else:
            cs = 0.0
        mm = statistics.median(pu["masks"]) if pu["masks"] else 0.0
        ms = min(1.0, MASK_MS / 1000.0 * factor / mm) if mm > 0 else 1.0
        fam_speed[pair["family"]].append(pc * (0.5 * cs + 0.5 * ms))
        if cs < 1 or ms < 1:
            slow.append(
                "{} compile {:.3f} s, median mask {:.3f} s".format(
                    pid, ct if pu["compile"] else -1, mm
                )
            )
    t = {f: (sum(v) / len(v) if v else 0.0) for f, v in fam_speed.items()}
    T = sum(WEIGHTS[f] * t[f] for f in WEIGHTS) / sum(WEIGHTS.values())
    reward = round(E * (0.4 + 0.6 * T), 6)
    metrics.update(
        {
            "E": round(E, 6),
            "T": round(T, 6),
            "reward": reward,
            "family_credit": {f: round(v, 4) for f, v in p.items()},
            "family_speed": {f: round(v, 4) for f, v in t.items()},
            "sessions": len(order),
            "sessions_fully_exact": full,
            "refusals_counted": served,
            "first_wrong": notes,
            "first_wrong_sessions": failed,
            "slow_pairs": slow[:40],
            "first_wrong_over": over,
            "first_wrong_under": under,
            "mask_seconds": {
                "p50": round(statistics.median(all_masks), 5) if all_masks else None,
                "p95": round(p95(all_masks), 5) if all_masks else None,
            },
            "session_seconds": {
                "p50": round(statistics.median(walls), 2) if walls else None,
                "max": round(max(walls), 2) if walls else None,
            },
            "grading_s": round(time.monotonic() - t_start, 1),
        }
    )
    return finish(metrics, reward)


def finish(metrics, reward):
    metrics["reward"] = reward
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)
    with open(os.path.join(LOGS, "reward.txt"), "w") as f:
        f.write(f"{reward:.6f}\n")
    print(
        json.dumps(
            {k: metrics[k] for k in ("reward", "E", "T", "build") if k in metrics}
        )
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EvaluationFault as e:
        print(f"evaluation fault: {e}", file=sys.stderr)
        sys.exit(2)

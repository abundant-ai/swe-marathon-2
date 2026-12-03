#!/usr/bin/python3 -I
"""Build the submitted engine from source and score it on the recorded sessions.

1. /app/engine (as handed over, checked against the hand-off manifest when there is one) is copied, regular
   files and folders only, into a build folder owned by the unprivileged user `engine`, and `build.sh` runs
   there as that user, offline, for at most 15 minutes. The tree is then made root-owned and read-only.
2. A calibration loop measures this machine's speed factor c (1 on the reference machine, clamped to
   [1, 5]); every time limit below is multiplied by c.
3. Every recorded session runs in a fresh engine process, as `engine`, pinned to one core, with 3 GB of
   address space, its own empty working folder, and SESSION_S * c seconds for everything: start, `vocab`,
   `compile` and the whole session. The session's checkpoints are the compile answer, then every mask
   (with the `accepting` answer); before the masks the schema is freed, compiled again and the response
   reset, and every `advance` and `rollback` of the session must answer `ok`, except the advances of
   tokens the mask refuses, which must answer `no`. The first wrong answer ends the session.
4. A session's credit is the share of its checkpoints the engine gets right in a row, counted beyond the
   point where the shipped engine (engine-current) first goes wrong: (k - k0) / (n - k0), clamped to [0, 1].
   For a schema that must be refused (unsat, unsupported) the session is the compile answer alone.
5. E = sum of family weight * mean session credit, over 100. For the pairs on the in-house vocabulary,
   s = mean credit of the pair * (1/2 min(1, COMPILE_MS * c / median compile time) + 1/2 min(1, MASK_MS * c /
   median mask time)), over the pair's sessions; T = sum of family weight * mean s, over 100.
   Reward = E * (0.4 + 0.6 T).

An evaluation fault (an artifact lost in transfer, a missing recorded file) ends this program with an error
and no reward; anything the submission does wrong scores.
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
USER = "engine"

WEIGHTS = {
    "F1": 3,
    "F2": 10,
    "F3": 8,
    "F4": 9,
    "F5": 12,
    "F6": 9,
    "F7": 14,
    "F8": 8,
    "F9": 10,
    "F10": 7,
    "F11": 10,
}
BUILD_S = 900
SESSION_S = 20.0
COMPILE_MS = 2000.0
MASK_MS = 150.0
GRADE_BUDGET_S = 8000.0
WORKERS = 8
ADDRESS_SPACE = 3 << 30
PRLIMIT = "/usr/bin/prlimit"
TASKSET = "/usr/bin/taskset"
CAL_REF_S = 0.115
CAL_CLAMP = (1.0, 5.0)


class EvaluationFault(Exception):
    pass


# ----------------------------------------------------------------------------------- staging and build
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_manifest():
    """When the hand-off wrote a manifest, every file it lists must have arrived intact."""
    if not os.path.isfile(MANIFEST):
        return None
    with open(MANIFEST) as f:
        man = json.load(f)
    for rel, (size, digest) in man.get("files", {}).items():
        p = os.path.join(ENGINE_SRC, rel)
        if (
            not os.path.isfile(p)
            or os.path.getsize(p) != size
            or sha256_file(p) != digest
        ):
            raise EvaluationFault("the engine tree arrived incomplete: " + rel)
    return len(man.get("files", {}))


def stage(dst, uid, gid):
    """Copy regular files and folders only; keep the user's execute bits."""
    os.makedirs(dst)
    n = 0
    for root, dirs, files in os.walk(ENGINE_SRC, followlinks=False):
        rel = os.path.relpath(root, ENGINE_SRC)
        tgt = dst if rel == "." else os.path.join(dst, rel)
        keep = []
        for d in dirs:
            st = os.lstat(os.path.join(root, d))
            if stat.S_ISDIR(st.st_mode):
                os.makedirs(os.path.join(tgt, d), exist_ok=True)
                keep.append(d)
        dirs[:] = keep
        for fn in files:
            src = os.path.join(root, fn)
            st = os.lstat(src)
            if not stat.S_ISREG(st.st_mode):
                continue
            out = os.path.join(tgt, fn)
            shutil.copyfile(src, out, follow_symlinks=False)
            os.chmod(out, 0o755 if st.st_mode & 0o111 else 0o644)
            n += 1
    if os.geteuid() == 0:
        for root, dirs, files in os.walk(dst):
            os.chown(root, uid, gid)
            for x in files:
                os.chown(os.path.join(root, x), uid, gid)
    return n


def lock_tree(path):
    root_owned = os.geteuid() == 0
    for root, dirs, files in os.walk(path):
        if root_owned:
            os.chown(root, 0, 0)
        os.chmod(root, 0o755)
        for x in files:
            p = os.path.join(root, x)
            if os.path.islink(p):
                os.unlink(p)
                continue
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


def as_user(pw):
    """Popen arguments that run a child as the engine user (only root can switch)."""
    if os.geteuid() != 0:
        return {}
    return {"user": pw.pw_uid, "group": pw.pw_gid, "extra_groups": []}


def kill_user(uid):
    if uid == os.getuid():
        return
    for _ in range(3):
        out = subprocess.run(
            ["/usr/bin/pkill", "-KILL", "-U", str(uid)],
            capture_output=True,
            check=False,
        )
        if out.returncode == 1:
            return
        time.sleep(0.2)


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


# ----------------------------------------------------------------------------------- calibration
def calibration_loop():
    d = {}
    acc = 0
    for i in range(120000):
        k = (i * 2654435761) & 0xFFFF
        t = (k, i & 7, "x%d" % (k & 255))  # noqa: UP031 - the same work as /app/bin/calibrate
        d[t] = d.get(t, 0) + 1
        acc ^= hash(t[2]) & 0xFF
    s = sorted(d.items())[:1000]
    return acc + len(s)


def calibrate():
    best = None
    for _ in range(7):
        t0 = time.perf_counter()
        calibration_loop()
        dt = time.perf_counter() - t0
        best = dt if best is None else min(best, dt)
    return max(CAL_CLAMP[0], min(CAL_CLAMP[1], best / CAL_REF_S)), best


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
    """Returns (k, n, compile_s or None, mask times, first-mismatch note)."""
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
                return (
                    k,
                    n,
                    ctime,
                    [],
                    "second compile answered %r" % (ans if ans is None else ans[:16]),
                )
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


def credit(k, n, k0):
    if n <= k0:
        return 0.0
    return max(0.0, min(1.0, (k - k0) / (n - k0)))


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
    pw = pwd.getpwnam(USER)
    if os.path.isdir(WORK):
        shutil.rmtree(WORK)
    os.makedirs(WORK)
    os.chmod(WORK, 0o755)
    if os.geteuid() == 0:
        for d in ("/tmp", "/var/tmp", "/dev/shm", "/run/lock"):
            if os.path.isdir(d):
                os.chmod(d, 0o755)
    reward = 0.0
    if not os.path.isdir(ENGINE_SRC) or os.path.islink(ENGINE_SRC):
        metrics["build"] = "no /app/engine folder"
        return finish(metrics, reward)
    metrics["manifest_files"] = check_manifest()
    tree = os.path.join(WORK, "engine")
    metrics["staged_files"] = stage(tree, pw.pw_uid, pw.pw_gid)
    b = build(tree, pw)
    if not isinstance(b, tuple):
        metrics["build"] = b
        return finish(metrics, reward)
    metrics["build"] = "ok"
    metrics["build_s"] = round(b[1], 1)
    lock_tree(tree)
    exe = os.path.join(tree, "bin", "ssm")
    os.chmod(exe, 0o755)
    factor, cal = calibrate()
    metrics["speed_factor"] = round(factor, 3)
    metrics["calibration_s"] = round(cal, 4)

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
    cpus = (
        sorted(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else list(range(os.cpu_count() or 1))
    )
    workers = max(1, min(WORKERS, len(cpus)))
    lock = threading.Lock()
    nxt = [0]

    def worker(w):
        cpu = cpus[w % len(cpus)] if len(cpus) > 1 else None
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

    faults = []
    walls = [0.0] * len(order)
    ts = [threading.Thread(target=worker, args=(w,)) for w in range(workers)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    if faults or any(r is None for r in results):
        raise EvaluationFault("grading stopped: " + "; ".join(faults[:3]))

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
        c = credit(k, n, k0)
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
            "first_wrong": notes,
            "first_wrong_sessions": failed,
            "slow_pairs": slow,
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

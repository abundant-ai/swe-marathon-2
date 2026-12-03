"""Grades the codec at /app/exi on the private cases baked into this image.

Each case runs in its own process as an unprivileged user (one per lane), in a fresh directory holding
only that case's inputs, with no network, a 2 GB address-space limit, a process limit and a time
limit; the whole process group is killed at the limit. Outputs are compared with the expected
results recorded for the case: encoded bits event by event (or, for pre-compression and
compression, channel by channel and stream by stream), decoded events object by object, and
strict-mode error reports by kind and event. The reward is the weighted mean of the family scores.
"""

import base64
import hashlib
import json
import os
import pwd
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zlib

TESTS = "/tests"
CASES = os.path.join(TESTS, "cases")
APP = "/app"
EXI = os.path.join(APP, "exi")
LOGS = "/logs/verifier"
MANIFEST = "/var/lib/exi-collect/out/modes.json"
RUN_USERS = ("exi1", "exi2", "exi3", "exi4")  # one user per lane
LANES = 4
AS_LIMIT = 2 * 1024 * 1024 * 1024
FSIZE_LIMIT = 256 * 1024 * 1024
NPROC_LIMIT = 64
SCAN_MAX_BYTES = 200 * 1024 * 1024
SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm")

FAMILIES = {
    "F0": 0.05,
    "F1": 0.15,
    "F2": 0.20,
    "F3": 0.30,
    "F4": 0.20,
    "F5": 0.05,
    "F6": 0.05,
}
COUNTS = {"F0": 80, "F1": 240, "F2": 300, "F3": 450, "F4": 300, "F5": 90, "F6": 60}

SIGNATURES = [
    b"package com.siemens.ct.exi",
    b"com/siemens/ct/exi/",
    b"package org.openexi",
    b"org/openexi/",
    b"com.sumerogi",
    b"EXIPSchema",
    b"exi_bitstream_t",
    b"decode_iso20_exiDocument",
    b"encode_iso20_exiDocument",
    b"cbv2g_",
]


class GradingError(Exception):
    """A fault of the grading set-up, not of the submission: no reward is published."""


# ---------------------------------------------------------------------------------------------
# Preparing /app


def restore_modes():
    """Exec bits recorded when the work was collected (a stored copy may lose them)."""
    if not os.path.exists(MANIFEST):
        return
    with open(MANIFEST, encoding="utf-8") as f:
        modes = json.load(f)
    for rel, mode in modes.items():
        p = os.path.join(APP, rel)
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and mode & 0o111:
            os.chmod(p, (st.st_mode & 0o7777) | (mode & 0o555))


def lock_app():
    """Root owns /app and nobody else may write to it while cases run."""
    for root, dirs, files in os.walk(APP):
        for name in dirs + files:
            p = os.path.join(root, name)
            try:
                st = os.lstat(p)
                if stat.S_ISLNK(st.st_mode):
                    continue
                os.chown(p, 0, 0)
                # read for everyone, execute bits kept, no write, no set-id or sticky bits
                os.chmod(
                    p,
                    (st.st_mode & 0o555)
                    | 0o444
                    | (0o111 if stat.S_ISDIR(st.st_mode) else 0),
                )
            except OSError:
                pass
    os.chown(APP, 0, 0)
    os.chmod(APP, 0o755)


def scan_app(tokens):
    """Returns a list of findings: third-party EXI code, a JVM, oversized files, private tokens."""
    findings = []
    for root, dirs, files in os.walk(APP):
        for name in files:
            p = os.path.join(root, name)
            low = name.lower()
            if low.endswith((".jar", ".class")) or low.startswith("libjvm"):
                findings.append("jvm file: " + p)
                continue
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_size > SCAN_MAX_BYTES:
                findings.append("oversized file: " + p)
                continue
            with open(p, "rb") as f:
                data = f.read()
            if data[:4] == b"\xca\xfe\xba\xbe":
                findings.append("class file: " + p)
            for sig in SIGNATURES:
                if sig in data:
                    findings.append(f"third-party EXI code ({sig.decode()}): {p}")
            for t in tokens:
                if t in data:
                    findings.append("private case material: " + p)
                    break
    return findings


# ---------------------------------------------------------------------------------------------
# Running one case


def limited(cmd):
    """The command run under the per-case resource limits (util-linux prlimit)."""
    return [
        "/usr/bin/prlimit",
        f"--as={AS_LIMIT}",
        f"--fsize={FSIZE_LIMIT}",
        f"--nproc={NPROC_LIMIT}",
        "--core=0",
        "--",
        *cmd,
    ]


def clear_leftovers(uid):
    """Remove what a run left in the shared temporary directories, so no run sees another's."""
    for top in SHARED_DIRS:
        for root, dirs, files in os.walk(top, topdown=False):
            for name in files + dirs:
                p = os.path.join(root, name)
                try:
                    st = os.lstat(p)
                    if st.st_uid != uid:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        os.unlink(p)
                except OSError:
                    pass


def run_case(case, user):
    """Runs the codec on one case; returns (output bytes or None, status, seconds)."""
    work = tempfile.mkdtemp(prefix="case-", dir="/var/lib/exi-runs")
    try:
        src = os.path.join(CASES, case["id"])
        for name in os.listdir(src):
            shutil.copy(os.path.join(src, name), os.path.join(work, name))
        out = os.path.join(work, "out")
        for name in os.listdir(work):
            os.chown(os.path.join(work, name), 0, 0)
            os.chmod(os.path.join(work, name), 0o444)
        os.chown(work, user.pw_uid, user.pw_gid)
        os.chmod(work, 0o700)
        schemas = "schemas.txt" if case["schemas"] else "none"
        cmd = [
            EXI,
            case["dir"],
            "--schemas",
            schemas,
            "--options",
            "options.json",
            case["input"],
            "out",
        ]
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": work,
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TMPDIR": work,
        }
        t0 = time.monotonic()

        try:
            proc = subprocess.Popen(
                limited(cmd),
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                user=user.pw_uid,
                group=user.pw_gid,
                extra_groups=[],
                process_group=0,
                close_fds=True,
            )
        except OSError:
            return None, "not-runnable", 0.0
        status = "ok"
        try:
            proc.wait(timeout=case["limit"])
        except subprocess.TimeoutExpired:
            status = "timeout"
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        subprocess.run(
            ["pkill", "-KILL", "-u", user.pw_name],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        elapsed = time.monotonic() - t0
        clear_leftovers(user.pw_uid)
        try:
            st = os.lstat(out)
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_uid != user.pw_uid
                or st.st_nlink != 1
            ):
                return None, status, elapsed
            with open(out, "rb") as f:
                data = f.read(FSIZE_LIMIT)
        except OSError:
            return None, status, elapsed
        return data, status, elapsed
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------------------------------------
# Scoring


def bit(data, i):
    return (data[i >> 3] >> (7 - (i & 7))) & 1


def first_diff(a, b, start, end):
    """First bit position in [start, end) where a differs from b (b is long enough)."""
    i = start
    while i < end and i & 7:
        if (i >> 3) >= len(a) or bit(a, i) != bit(b, i):
            return i
        i += 1
    while i + 8 <= end:
        j = i >> 3
        if j >= len(a):
            return i
        if a[j] != b[j]:
            for k in range(8):
                if bit(a, i + k) != bit(b, i + k):
                    return i + k
        i += 8
    while i < end:
        if (i >> 3) >= len(a) or bit(a, i) != bit(b, i):
            return i
        i += 1
    return None


def credit(k, n, gold):
    """Partial credit k of n, with the exact-only rules for short and real-size cases."""
    if n <= 0:
        return 0.0
    if k >= n:
        return 1.0
    events = gold["events"]
    if events < 40:
        return 0.0
    p = k / n
    if events >= 2000:
        return 0.5 * p
    return p


def score_bits(out, gold):
    g = base64.b64decode(gold["bytes"])
    hb = gold["hdr_bits"]
    bounds = gold["bounds"]
    if first_diff(out, g, 0, hb) is not None:
        return 0.0
    end = bounds[-1]
    d = first_diff(out, g, hb, end)
    n = len(bounds)
    if d is None:
        if len(out) == len(g):
            return 1.0
        k = n - 1
    else:
        k = 0
        for b in bounds:
            if b <= d:
                k += 1
            else:
                break
        k = min(k, n - 1)
    return credit(k, n, gold)


def score_channels(out, gold):
    g = base64.b64decode(gold["bytes"])
    hdr = gold["hdr_bits"] // 8
    if out[:hdr] != g[:hdr]:
        return 0.0
    body = out[hdr:]
    segs = [base64.b64decode(s) for s in gold["segments"]]
    n = len(segs)
    off = 0
    k = 0
    for s in segs:
        if body[off : off + len(s)] == s:
            k += 1
            off += len(s)
        else:
            break
    if k == n and off != len(body):
        k = n - 1
    return credit(k, n, gold)


def inflate_streams(body, limit_bytes, limit_count):
    out = []
    pos = 0
    total = 0
    while pos < len(body) and len(out) < limit_count:
        d = zlib.decompressobj(-15)
        try:
            chunk = d.decompress(body[pos:], limit_bytes - total + 1)
        except zlib.error:
            break
        total += len(chunk)
        if total > limit_bytes or not d.eof:
            break
        used = len(body) - pos - len(d.unused_data)
        if used <= 0:
            break
        out.append(chunk)
        pos += used
    return out, pos


def score_streams(out, gold):
    g = base64.b64decode(gold["bytes"])
    hdr = gold["hdr_bits"] // 8
    if out[:hdr] != g[:hdr]:
        return 0.0
    streams = [base64.b64decode(s) for s in gold["segments"]]
    n = len(streams)
    cap = 4 * max(1, sum(len(s) for s in streams))
    got, pos = inflate_streams(out[hdr:], cap, n + 5)
    k = 0
    for a, b in zip(got, streams):
        if a == b:
            k += 1
        else:
            break
    if k == n and (len(got) != n or pos != len(out) - hdr):
        k = n - 1
    return credit(k, n, gold)


def score_decode(out, gold):
    want = gold["decoded"]
    n = len(want)
    try:
        text = out.decode("utf-8")
    except UnicodeDecodeError:
        return 0.0
    lines = [ln for ln in text.split("\n") if ln.strip()]
    k = 0
    for i, ln in enumerate(lines):
        if i >= n:
            k = min(k, n - 1)
            break
        try:
            obj = json.loads(ln)
        except ValueError:
            break
        if obj != want[i]:
            break
        k += 1
    return credit(k, n, gold)


def score_error(out, gold):
    try:
        lines = [ln for ln in out.decode("utf-8").split("\n") if ln.strip()]
        obj = json.loads(lines[0]) if len(lines) == 1 else None
    except (UnicodeDecodeError, ValueError, IndexError):
        return 0.0
    if not isinstance(obj, dict) or set(obj) != {"error", "event"}:
        return 0.0
    if obj.get("event") != gold["event"] or type(obj.get("event")) is not int:
        return 0.0
    return 1.0 if obj.get("error") == gold["error"] else 0.5


def score(case, out):
    gold = case["gold"]
    if out is None:
        return 0.0
    kind = gold["kind"]
    if case["dir"] == "decode":
        return score_decode(out, gold)
    if kind == "error":
        return score_error(out, gold)
    if kind == "bits":
        return score_bits(out, gold)
    if kind == "channels":
        return score_channels(out, gold)
    if kind == "streams":
        return score_streams(out, gold)
    raise GradingError("unknown gold kind " + kind)


# ---------------------------------------------------------------------------------------------


def load_cases():
    with open(os.path.join(TESTS, "cases.jsonl"), encoding="utf-8") as f:
        cases = [json.loads(line) for line in f if line.strip()]
    counts = {}
    for c in cases:
        counts[c["family"]] = counts.get(c["family"], 0) + 1
    if counts != COUNTS:
        raise GradingError(
            f"case counts differ from the fixed denominators: {counts!r}"
        )
    return cases


def write_result(reward, metrics):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)
    with open(os.path.join(LOGS, "reward.txt"), "w", encoding="utf-8") as f:
        f.write(f"{reward:.6f}\n")


def main():
    cases = load_cases()
    with open(os.path.join(TESTS, "tokens.json"), encoding="utf-8") as f:
        tokens = [t.encode() for t in json.load(f)]
    try:
        users = [pwd.getpwnam(u) for u in RUN_USERS]
    except KeyError as e:
        raise GradingError("run user missing") from e
    os.makedirs("/var/lib/exi-runs", exist_ok=True)
    os.chmod("/var/lib/exi-runs", 0o711)
    metrics = {"families": {}, "flags": [], "cases": {}}
    if not os.path.isdir(APP) or not os.path.exists(EXI):
        metrics["flags"].append("no /app/exi")
        write_result(0.0, metrics)
        return
    restore_modes()
    lock_app()
    findings = scan_app(tokens)
    if findings:
        metrics["flags"] = findings[:50]
        write_result(0.0, metrics)
        return
    results = {}
    lock = threading.Lock()
    queue = list(cases)
    # popped from the end, so the cases with the longest limits start first
    queue.sort(key=lambda c: c["limit"])

    def worker(user):
        while True:
            with lock:
                if not queue:
                    return
                c = queue.pop()
            out, status, secs = run_case(c, user)
            s = score(c, out)
            with lock:
                results[c["id"]] = (s, status, round(secs, 3))

    threads = [threading.Thread(target=worker, args=(u,)) for u in users[:LANES]]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    reward = 0.0
    for fam, w in FAMILIES.items():
        fc = [c for c in cases if c["family"] == fam]
        total = sum(results[c["id"]][0] for c in fc)
        frac = total / COUNTS[fam]
        reward += w * frac
        by = {}
        for c in fc:
            for tag in c.get("tags", []):
                a = by.setdefault(tag, [0.0, 0])
                a[0] += results[c["id"]][0]
                a[1] += 1
        metrics["families"][fam] = {
            "score": round(frac, 6),
            "weight": w,
            "cases": len(fc),
            "exact": sum(1 for c in fc if results[c["id"]][0] == 1.0),
            "timeouts": sum(1 for c in fc if results[c["id"]][1] == "timeout"),
            "by_tag": {k: round(v[0] / v[1], 4) for k, v in sorted(by.items())},
        }
    metrics["cases"] = {k: v[0] for k, v in sorted(results.items())}
    metrics["reward"] = round(reward, 6)
    metrics["digest"] = hashlib.sha256(
        json.dumps(metrics["cases"], sort_keys=True).encode()
    ).hexdigest()
    write_result(reward, metrics)


if __name__ == "__main__":
    try:
        main()
    except GradingError as e:
        sys.stderr.write(f"grading set-up fault: {e}\n")
        sys.exit(2)

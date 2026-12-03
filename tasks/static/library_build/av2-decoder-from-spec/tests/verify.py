"""Build the submitted decoder and measure its output on the private stream set.

Reads /app/decoder (the submitted source), /var/lib/fsmaint/out/manifest.json (the list of the files the
source tree held when it was copied) and /tests/private (gold.json and the streams). Writes
/logs/verifier/reward.txt and /logs/verifier/metrics.json.

1. Every file the manifest lists must have arrived with its size and SHA-256; otherwise the copy was
   damaged and no reward is written.
2. The tree is copied to a fresh folder without build outputs (decoder/bin/, folders Cargo marks with
   CACHEDIR.TAG, ELF files, static archives, *.o, *.a, *.so, *.rlib, *.rmeta) and built with
   `bash build.sh` by an unprivileged user, offline, within BUILD_SECONDS. Without bin/av2dec the reward
   is 0.
3. Each stream is decoded in its own process by one of four unprivileged users, on one core, in a
   fresh folder holding only the stream: `av2dec stream.obu out.yuv` and `av2dec --headers stream.obu`,
   each stopped after RUN_SECONDS or above MEMORY_BYTES of resident memory. Frames are read from
   out.yuv as the process left it.
4. Scores (scoring.py): F1-F4 score the 64x64 regions of every output frame, F0 the header report.
"""

import hashlib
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
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import scoring

TREE = "/app/decoder"
MANIFEST = "/var/lib/fsmaint/out/manifest.json"
PRIVATE = "/tests/private"
LOGS = "/logs/verifier"
WORK = "/var/tmp/av2-check"
BUILDER = "builder"
RUNNERS = ["run1", "run2", "run3", "run4"]
BUILD_SECONDS = 900
RUN_SECONDS = 20
MEMORY_BYTES = 1 << 30
ADDRESS_BYTES = 4 << 30
OUTPUT_BYTES = 16 << 20
REPORT_BYTES = 8 << 20
PROCESSES = 256
OUTPUT_SUFFIXES = (".o", ".a", ".so", ".rlib", ".rmeta")
PATH = "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin"


class DamagedCopy(Exception):
    pass


def sha_file(path):
    h = hashlib.sha256()
    size = 0
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            size += len(chunk)
    return size, h.hexdigest()


def check_copy():
    """Compare what arrived with the manifest written before the copy."""
    try:
        with open(MANIFEST) as f:
            manifest = json.load(f)
    except (OSError, ValueError) as e:
        raise DamagedCopy(f"no readable manifest: {e}") from e
    for rel, size, digest in manifest["files"]:
        path = os.path.join(TREE, rel)
        try:
            got = sha_file(path)
        except OSError as e:
            raise DamagedCopy(f"{rel} did not arrive: {e}") from e
        if got != (size, digest):
            raise DamagedCopy(f"{rel} arrived changed")
    return manifest


def is_output(path, name):
    if name.endswith(OUTPUT_SUFFIXES):
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return True
    return head.startswith((b"\x7fELF", b"!<arch>\n"))


def copy_source(dest):
    """Copy the regular files and folders of the tree, leaving out build outputs; count what is left out."""
    left_out = 0
    for top, dirs, files in os.walk(TREE, followlinks=False):
        rel_top = os.path.relpath(top, TREE)
        keep = []
        for d in sorted(dirs):
            p = os.path.join(top, d)
            rel = os.path.normpath(os.path.join(rel_top, d))
            if (
                os.path.islink(p)
                or rel == "bin"
                or os.path.isfile(os.path.join(p, "CACHEDIR.TAG"))
            ):
                left_out += 1
                continue
            keep.append(d)
            os.makedirs(os.path.join(dest, rel), exist_ok=True)
        dirs[:] = keep
        for name in files:
            p = os.path.join(top, name)
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode) or is_output(p, name):
                left_out += 1
                continue
            target = os.path.join(dest, os.path.normpath(os.path.join(rel_top, name)))
            shutil.copyfile(p, target, follow_symlinks=False)
            os.chmod(target, 0o644 | (0o111 if st.st_mode & 0o111 else 0))
    return left_out


def user(name):
    pw = pwd.getpwnam(name)
    return pw.pw_uid, pw.pw_gid


def user_pids(uid):
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/status") as f:
                fields = dict(line.split(":", 1) for line in f if ":" in line)
        except OSError:
            continue
        if fields.get("State", "Z").split()[0] in ("Z", "X"):
            continue  # finished processes not yet collected by their parent can no longer act
        if uid in [int(v) for v in fields.get("Uid", "").split()]:
            pids.append(int(entry))
    return pids


def end_all(uid):
    for _ in range(400):
        pids = user_pids(uid)
        if not pids:
            return
        for sig in (signal.SIGSTOP, signal.SIGKILL):
            for pid in pids:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
        time.sleep(0.02)
    raise RuntimeError(f"processes of uid {uid} could not be ended")


def resident(uid):
    total = 0
    for pid in user_pids(uid):
        try:
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        total += int(line.split()[1]) * 1024
                        break
        except OSError:
            continue
    return total


def limited(argv, core, fsize, seconds, address):
    """argv wrapped so that it runs on one core with resource limits (util-linux taskset and prlimit)."""
    lim = [
        "/usr/bin/prlimit",
        f"--fsize={fsize}",
        "--core=0",
        f"--cpu={seconds + 5}",
        f"--nproc={PROCESSES if core is not None else 4 * PROCESSES}",
    ]
    if address:
        lim.append(f"--as={ADDRESS_BYTES}")
    lim.append("--")
    pin = ["/usr/bin/taskset", "-c", str(core)] if core is not None else []
    return pin + lim + list(argv)


def cores():
    return sorted(os.sched_getaffinity(0))


def run_as(
    name,
    argv,
    cwd,
    env,
    seconds,
    stdout,
    core=None,
    fsize=OUTPUT_BYTES,
    memory=True,
    stderr=None,
):
    """Run argv as `name`; stop it and every process of that user after `seconds` or above MEMORY_BYTES."""
    uid, gid = user(name)
    t0 = time.time()
    proc = subprocess.Popen(
        limited(argv, core, fsize, seconds, memory),
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr if stderr is not None else subprocess.DEVNULL,
        user=uid,
        group=gid,
        extra_groups=[],
        start_new_session=True,
    )
    why = None
    while True:
        try:
            proc.wait(timeout=0.05)
            break
        except subprocess.TimeoutExpired:
            pass
        if time.time() - t0 > seconds:
            why = "time"
            break
        if memory and resident(uid) > MEMORY_BYTES:
            why = "memory"
            break
    end_all(uid)
    proc.wait()
    return proc.returncode, why, time.time() - t0


def build(src):
    home = os.path.join(WORK, "home-" + BUILDER)
    os.makedirs(os.path.join(home, ".cargo"), exist_ok=True)
    uid, gid = user(BUILDER)
    for p in (home, os.path.join(home, ".cargo")):
        os.chown(p, uid, gid)
        os.chmod(p, 0o700)
    for top, dirs, files in os.walk(os.path.dirname(src)):
        for n in dirs + files:
            os.lchown(os.path.join(top, n), uid, gid)
    os.chown(os.path.dirname(src), uid, gid)
    env = {
        "PATH": PATH,
        "HOME": home,
        "CARGO_HOME": os.path.join(home, ".cargo"),
        "CARGO_NET_OFFLINE": "true",
        "RUSTUP_HOME": "/usr/local/rustup",
        "TMPDIR": home,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    log = os.path.join(WORK, "build.log")
    with open(log, "wb") as out:
        os.fchmod(out.fileno(), 0o600)
        rc, why, secs = run_as(
            BUILDER,
            ["/bin/bash", "build.sh"],
            src,
            env,
            BUILD_SECONDS,
            out,
            fsize=4 << 30,
            memory=False,
            stderr=out,
        )
    with open(log, "rb") as f:
        f.seek(max(0, os.path.getsize(log) - 4000))
        tail = f.read().decode("utf-8", "replace")
    return {"status": rc, "stopped": why, "seconds": round(secs, 1), "log_tail": tail}


def seal(src):
    """Hand the built tree to root, readable and runnable by all, writable by none."""
    for top, dirs, files in os.walk(src):
        for n in dirs + files:
            p = os.path.join(top, n)
            os.lchown(p, 0, 0)
            if not os.path.islink(p):
                st = os.lstat(p)
                os.chmod(
                    p,
                    0o755 if stat.S_ISDIR(st.st_mode) or st.st_mode & 0o111 else 0o644,
                )
    os.chown(src, 0, 0)
    os.chmod(src, 0o755)


def read_output(path, limit):
    """The bytes of a regular file the run left, never through a link; b'' if there is none."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return b""
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return b""
        return f.read(limit)


def decode_one(av2dec, stream, slot, core):
    """Run the decoder and the header report on one stream as runner `slot`; return their raw outputs."""
    name = RUNNERS[slot]
    uid, gid = user(name)
    folder = os.path.join(WORK, "runs", name)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder, mode=0o700)
    shutil.copyfile(
        os.path.join(PRIVATE, "streams", stream["name"] + ".obu"),
        os.path.join(folder, "stream.obu"),
    )
    os.chmod(os.path.join(folder, "stream.obu"), 0o400)
    for p in (folder, os.path.join(folder, "stream.obu")):
        os.chown(p, uid, gid)
    env = {
        "PATH": PATH,
        "HOME": folder,
        "TMPDIR": folder,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    result = {}
    if stream["weight"] > 0:
        rc, why, secs = run_as(
            name,
            [av2dec, "stream.obu", "out.yuv"],
            folder,
            env,
            RUN_SECONDS,
            subprocess.DEVNULL,
            core=core,
        )
        expected = sum(
            scoring.frame_bytes(fr["w"], fr["h"], stream["bitdepth"], stream["mono"])
            for fr in stream["frames"]
        )
        result["yuv"] = read_output(os.path.join(folder, "out.yuv"), expected + 1)
        result["decode"] = {"status": rc, "stopped": why, "seconds": round(secs, 2)}
    if stream["headers"] is not None:
        report = os.path.join(WORK, "reports", name)
        with open(report, "wb") as out:
            os.fchmod(out.fileno(), 0o600)
            rc, why, secs = run_as(
                name,
                [av2dec, "--headers", "stream.obu"],
                folder,
                env,
                RUN_SECONDS,
                out,
                core=core,
                fsize=REPORT_BYTES,
            )
        with open(report, "rb") as f:
            result["report"] = f.read(REPORT_BYTES)
        result["headers"] = {"status": rc, "stopped": why, "seconds": round(secs, 2)}
    shutil.rmtree(folder, ignore_errors=True)
    return result


def write(reward, metrics):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1)
    with open(os.path.join(LOGS, "reward.txt"), "w") as f:
        f.write(f"{reward:.6f}\n")


def main():
    started = time.time()
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(os.path.join(WORK, "runs"), mode=0o711)
    os.makedirs(os.path.join(WORK, "reports"), mode=0o700)
    os.chmod(WORK, 0o711)
    manifest = check_copy()
    with open(os.path.join(PRIVATE, "gold.json")) as f:
        gold = json.load(f)["streams"]
    with open(os.path.join(PRIVATE, "meta.json")) as f:
        recorded = json.load(f)
    metrics = {
        "streams_kept": len(gold),
        "recorded": {
            k: recorded.get(k)
            for k in ("agreement", "valid_share", "targets_met", "families", "builds")
        },
        "removed_before_copy": manifest.get("removed", {}),
        "files": len(manifest["files"]),
    }
    src = os.path.join(WORK, "build", "decoder")
    os.makedirs(src)
    metrics["left_out_of_build"] = copy_source(src)
    metrics["build"] = build(src)
    for name in [BUILDER] + RUNNERS:
        end_all(user(name)[0])
    seal(os.path.dirname(src))
    av2dec = os.path.join(src, "bin", "av2dec")
    target = os.path.realpath(av2dec)
    inside = target.startswith(os.path.realpath(src) + os.sep)
    if not (inside and os.path.isfile(target)):
        metrics["build"]["result"] = "no decoder/bin/av2dec after the build"
        metrics["scores"] = scoring.empty()
        metrics["seconds"] = round(time.time() - started, 1)
        write(0.0, metrics)
        return
    os.chmod(target, 0o755)
    lock = threading.Lock()
    free = list(range(len(RUNNERS)))
    allowed = cores()

    def task(stream):
        with lock:
            slot = free.pop()
        try:
            return decode_one(av2dec, stream, slot, allowed[slot % len(allowed)])
        finally:
            with lock:
                free.append(slot)

    with ThreadPoolExecutor(len(RUNNERS)) as pool:
        outputs = list(pool.map(task, gold))
    total, scores, per_stream = scoring.score(gold, outputs)
    metrics["scores"] = scores
    metrics["streams"] = per_stream
    metrics["seconds"] = round(time.time() - started, 1)
    write(total, metrics)


if __name__ == "__main__":
    try:
        main()
    except DamagedCopy as e:
        print(f"the submitted tree did not arrive intact: {e}", file=sys.stderr)
        sys.exit(2)

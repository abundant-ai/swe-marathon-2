"""Build the submitted decoder and measure its output on the private stream set.

Reads /app/decoder (the submitted source), /var/lib/fsmaint/out/manifest.json (written as root on the
working machine once the work ended: every folder and file the tree held after the copy rules, each
file with its size, SHA-256 and execute bit, or why the tree was refused) and /tests/private (gold.json
and the streams). Writes /logs/verifier/metrics.json, then /logs/verifier/reward.txt.

The output folder may arrive writable by every user, and a reward file there is read as the result.
So, before anything of the submission runs, the check opens that folder once without following links,
makes it root's and closed to everyone else, removes whatever stands under its output names, and closes
the other places root later runs or reads from: the directories on root's PATH and the record folder.
Before it writes, it ends every process of the build and run users (a process whose first thread has
exited included), checks that none is left, removes whatever stands under its output names again, and
creates each output fresh, relative to the folder it opened, the reward last.

1. A manifest that says the tree was refused or is missing scores 0 without a build. Otherwise every
   file the manifest lists is copied from /app/decoder into a fresh folder, read once without following
   links; it must have arrived with its size and SHA-256 (else the copy was damaged and no reward is
   written), and it gets the execute bit the manifest recorded. Build outputs (bin/, *.o, *.a, *.so,
   *.rlib, *.rmeta, ELF files and static archives) are not copied.
2. `bash build.sh` runs in the copy as an unprivileged user, offline, within BUILD_SECONDS. Without
   bin/av2dec the reward is 0.
3. Each stream is decoded in its own process by one of four unprivileged users, pinned to one core
   (unpinned where the machine refuses pinning), in a fresh folder holding only the stream:
   `av2dec stream.obu out.yuv` and `av2dec --headers stream.obu`, each stopped after RUN_SECONDS, above
   MEMORY_BYTES of resident memory, or held to ADDRESS_BYTES of address space. Frames are read from
   out.yuv as the process left it.
4. Scores (scoring.py): F1-F5 score the 64x64 regions of every output frame, F0 the header report.

A failure of the check itself (a damaged copy, a process that cannot be ended, run limits the machine
cannot apply) writes evaluation-error.txt and no reward.
"""

import errno
import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import procs
import scoring

TREE = "/app/decoder"
RECORDS = "/var/lib/fsmaint/out"
MANIFEST = os.path.join(RECORDS, "manifest.json")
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
MANIFEST_BYTES = 64 << 20
PROCESSES = 256
MAX_PATH = 1000
MAX_DEPTH = 65
CHUNK = 1 << 20
OUTPUT_SUFFIXES = (".o", ".a", ".so", ".rlib", ".rmeta")
PATH = "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin"
ROOT_PATH = (
    "/usr/local/cargo/bin",
    "/usr/local/sbin",
    "/usr/local/bin",
    "/usr/sbin",
    "/usr/bin",
    "/sbin",
    "/bin",
)
OUTPUTS = ("reward.txt", "reward.json", "metrics.json", "evaluation-error.txt")


class EvaluationError(Exception):
    pass


class Outputs:
    """The output folder, opened once without following a link and kept root's alone; every name is
    handled relative to that descriptor, so a link planted under an output name redirects nothing."""

    def __init__(self, path):
        os.makedirs(path, exist_ok=True)
        self.path = path
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchown(self.fd, 0, 0)
            os.fchmod(self.fd, 0o755)
            self.closed = True
        except OSError:
            self.closed = False

    def same(self):
        """Whether the folder's path still names the folder this holds open."""
        try:
            here, there = os.fstat(self.fd), os.lstat(self.path)
        except OSError:
            return False
        return (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino)

    def remove(self, names):
        for name in names:
            try:
                os.unlink(name, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            except OSError as exc:  # a folder planted under the name
                if exc.errno not in (errno.EISDIR, errno.EPERM):
                    raise
                if not procs.remove_tree(os.path.join(self.path, name)):
                    raise EvaluationError(f"cannot remove {self.path}/{name}") from exc

    def write(self, name, text):
        self.remove((name,))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o644, dir_fd=self.fd), "w") as f:
            f.write(text)


def _close(path):
    """Make one entry writable by root alone, changing nothing else; whether it already was."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True  # only who may write its folder can change a link
    ok = True
    if st.st_uid != 0:
        os.lchown(path, 0, -1)
        ok = False
    open_bits = st.st_mode & (0o002 | (0o020 if st.st_gid != 0 else 0))
    if open_bits:
        os.chmod(path, stat.S_IMODE(st.st_mode) & ~open_bits)
        ok = False
    return ok


def close_root_path():
    """Root runs programs by name from these folders (and `tar` on the output folder after the
    check), so none of them, nothing in them and none of their parents may be writable by another
    user. The image is built that way; this makes sure. Returns what had to be closed."""
    fixed = []
    for d in ROOT_PATH:
        real = os.path.realpath(d)
        parts = real.split("/")
        for i in range(2, len(parts) + 1):
            p = "/".join(parts[:i]) or "/"
            if not _close(p):
                fixed.append(p)
        try:
            names = os.listdir(real)
        except OSError:
            continue
        for name in names:
            p = os.path.join(real, name)
            if not _close(p):
                fixed.append(p)
    return fixed


def close_records():
    """The record folder arrives open: make it and its parent root's alone."""
    done = True
    for p in (os.path.dirname(RECORDS), RECORDS):
        try:
            if not os.path.islink(p):
                os.lchown(p, 0, 0)
                os.chmod(p, 0o700)
        except OSError:
            done = False
    return done


def load_manifest():
    try:
        fd = os.open(MANIFEST, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        raise EvaluationError(f"no manifest arrived: {e}") from e
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > MANIFEST_BYTES:
            raise EvaluationError("the manifest is not a file of a readable size")
        try:
            manifest = json.loads(f.read(MANIFEST_BYTES))
        except (ValueError, RecursionError) as e:
            raise EvaluationError(f"the manifest cannot be read: {e}") from e
    if not isinstance(manifest, dict) or manifest.get("state") not in (
        "listed",
        "refused",
        "missing",
    ):
        raise EvaluationError("the manifest has no state")
    return manifest


def parts_of(rel):
    """The components of a manifest path, which must name an entry inside the tree."""
    if not isinstance(rel, str) or "\0" in rel or len(rel.encode()) > MAX_PATH:
        raise EvaluationError(f"a manifest path is not usable: {rel!r}")
    parts = rel.split("/")
    if len(parts) > MAX_DEPTH or any(p in ("", ".", "..") for p in parts):
        raise EvaluationError(f"a manifest path is not usable: {rel!r}")
    return parts


def open_arrived(parts):
    """The arrived file at TREE/parts, opened without following a link at any level."""
    fd = os.open(TREE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in parts[:-1]:
            nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
        )
    finally:
        os.close(fd)


def copy_tree(manifest, dest):
    """Copy the files the manifest lists into dest, checking each as it is read. Returns (files
    copied, build outputs left out)."""
    for rel in manifest.get("dirs") or []:
        os.makedirs(os.path.join(dest, *parts_of(rel)), exist_ok=True)
    copied = left_out = 0
    for entry in manifest.get("files") or []:
        try:
            rel, size, digest, executable = entry
        except (TypeError, ValueError) as e:
            raise EvaluationError(f"a manifest entry is not usable: {entry!r}") from e
        parts = parts_of(rel)
        if parts[0] == "bin" or rel.endswith(OUTPUT_SUFFIXES):
            left_out += 1
            continue
        try:
            src = open_arrived(parts)
        except OSError as e:
            raise EvaluationError(f"{rel} did not arrive: {e}") from e
        target = os.path.join(dest, *parts)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        h, n, head = hashlib.sha256(), 0, b""
        with os.fdopen(src, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise EvaluationError(f"{rel} did not arrive as a file")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(target, flags, 0o600), "wb") as out:
                while n <= size:
                    chunk = f.read(min(CHUNK, size + 1 - n))
                    if not chunk:
                        break
                    if n < 8:
                        head += chunk[: 8 - n]
                    h.update(chunk)
                    out.write(chunk)
                    n += len(chunk)
        if n != size or h.hexdigest() != digest:
            raise EvaluationError(f"{rel} arrived changed")
        if head.startswith((b"\x7fELF", b"!<arch>\n")):
            os.unlink(target)
            left_out += 1
            continue
        os.chmod(target, 0o755 if executable else 0o644)
        copied += 1
    return copied, left_out


def walk(root):
    """Every entry below root as (path, lstat), without recursion and without following links."""
    stack = [root]
    while stack:
        top = stack.pop()
        try:
            names = os.listdir(top)
        except OSError:
            continue
        for name in names:
            p = os.path.join(top, name)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            yield p, st
            if stat.S_ISDIR(st.st_mode):
                stack.append(p)


def give(root, uid, gid):
    os.lchown(root, uid, gid)
    for p, _ in walk(root):
        os.lchown(p, uid, gid)


def seal(root):
    """Hand the built tree to root: readable and runnable by all, writable by none, no set-id bits."""
    os.lchown(root, 0, 0)
    os.chmod(root, 0o755)
    for p, st in walk(root):
        os.lchown(p, 0, 0)
        if not stat.S_ISLNK(st.st_mode):
            runnable = stat.S_ISDIR(st.st_mode) or st.st_mode & 0o111
            os.chmod(p, 0o755 if runnable else 0o644)


def limited(argv, core, fsize, seconds, address, nproc):
    """argv wrapped so that it runs with resource limits, on one core when `core` is given
    (util-linux taskset and prlimit)."""
    lim = [
        "/usr/bin/prlimit",
        f"--fsize={fsize}",
        "--core=0",
        f"--cpu={seconds + 5}",
        f"--nproc={nproc}",
    ]
    if address:
        lim.append(f"--as={ADDRESS_BYTES}")
    lim.append("--")
    pin = ["/usr/bin/taskset", "-c", str(core)] if core is not None else []
    return pin + lim + list(argv)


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
    stderr=subprocess.DEVNULL,
    nproc=PROCESSES,
):
    """Run argv as `name`; end every process of that user after `seconds` or above MEMORY_BYTES."""
    uid, gid = procs.ids(name)
    t0 = time.monotonic()
    proc = subprocess.Popen(
        limited(argv, core, fsize, seconds, memory, nproc),
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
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
        if time.monotonic() - t0 > seconds:
            why = "time"
            break
        if memory and procs.resident(uid) > MEMORY_BYTES:
            why = "memory"
            break
    if procs.end_user(name):
        raise EvaluationError(f"a process of {name} could not be ended")
    proc.wait()
    return proc.returncode, why, time.monotonic() - t0


def build(src):
    home = os.path.join(WORK, "home-" + BUILDER)
    os.makedirs(os.path.join(home, ".cargo"))
    uid, gid = procs.ids(BUILDER)
    give(home, uid, gid)
    give(os.path.dirname(src), uid, gid)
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
            nproc=4 * PROCESSES,
        )
    with open(log, "rb") as f:
        f.seek(max(0, os.path.getsize(log) - 4000))
        tail = f.read().decode("utf-8", "replace")
    return {"status": rc, "stopped": why, "seconds": round(secs, 1), "log_tail": tail}


def self_test(cores):
    """Whether runs can be pinned to a core: a trivial program under the same wrapper as a runner.
    Without pinning the runs go unpinned; without the limits there is no check."""
    env = {"PATH": PATH, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    folder = os.path.join(WORK, "runs")
    for core in (cores[0], None):
        rc, _, _ = run_as(
            RUNNERS[0], ["/bin/true"], folder, env, 10, subprocess.DEVNULL, core
        )
        if rc == 0:
            return core is not None
    raise EvaluationError("the run limits cannot be applied on this machine")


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
    """Run the decoder and the header report on one stream as runner `slot`; their raw outputs."""
    name = RUNNERS[slot]
    uid, gid = procs.ids(name)
    folder = os.path.join(WORK, "runs", name)
    procs.remove_tree(folder)
    os.makedirs(folder, mode=0o700)
    with open(os.path.join(PRIVATE, "streams", stream["name"] + ".obu"), "rb") as f:
        data = f.read()
    path = os.path.join(folder, "stream.obu")
    with open(path, "wb") as f:
        f.write(data)
    os.chmod(path, 0o400)
    for p in (folder, path):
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
    procs.remove_tree(folder)
    procs.remove_files_of(name)
    procs.remove_ipc_of(name)
    return result


def check(metrics):
    """The reward of the submission; metrics are filled in as the check goes."""
    procs.remove_tree(WORK)
    os.makedirs(os.path.join(WORK, "runs"), mode=0o711)
    os.makedirs(os.path.join(WORK, "reports"), mode=0o700)
    os.chmod(WORK, 0o711)
    manifest = load_manifest()
    with open(os.path.join(PRIVATE, "gold.json")) as f:
        gold = json.load(f)["streams"]
    metrics.update(
        streams=len(gold),
        sweep={
            k: manifest.get(k)
            for k in ("state", "reason", "removed", "removed_examples", "record")
        },
        files=len(manifest.get("files") or []),
    )
    if manifest["state"] != "listed":
        metrics["scores"] = scoring.empty()
        return 0.0
    src = os.path.join(WORK, "build", "decoder")
    os.makedirs(src)
    metrics["files_copied"], metrics["left_out_of_build"] = copy_tree(manifest, src)
    metrics["build"] = build(src)
    for name in [BUILDER] + RUNNERS:
        if procs.clear_user(name):
            raise EvaluationError(f"a process of {name} could not be ended")
    procs.remove_tree(os.path.join(WORK, "home-" + BUILDER))
    seal(os.path.dirname(src))
    av2dec = os.path.join(src, "bin", "av2dec")
    target = os.path.realpath(av2dec)
    if not (target.startswith(src + os.sep) and os.path.isfile(target)):
        metrics["build"]["result"] = "no decoder/bin/av2dec after the build"
        metrics["scores"] = scoring.empty()
        return 0.0
    os.chmod(target, 0o755)
    allowed = sorted(os.sched_getaffinity(0))
    pinned = self_test(allowed)
    metrics["runs_pinned"] = pinned
    lock = threading.Lock()
    free = list(range(len(RUNNERS)))

    def task(stream):
        with lock:
            slot = free.pop()
        try:
            core = allowed[slot % len(allowed)] if pinned else None
            return decode_one(av2dec, stream, slot, core)
        finally:
            with lock:
                free.append(slot)

    with ThreadPoolExecutor(len(RUNNERS)) as pool:
        outputs = list(pool.map(task, gold))
    total, scores, per_stream = scoring.score(gold, outputs)
    metrics["scores"] = scores
    metrics["streams_detail"] = per_stream
    return total


def settle(outputs):
    """End every process of the build and run users, check none is left, remove what they left in
    the shared folders, then whatever stands under the output names."""
    for name in [BUILDER] + RUNNERS:
        if procs.clear_user(name):
            raise EvaluationError(f"a process of {name} is still alive")
    if not outputs.same():
        raise EvaluationError(
            f"{outputs.path} is no longer the folder the check opened"
        )
    outputs.remove(OUTPUTS)


def main():
    began = time.monotonic()
    protected = procs.protect_self()
    reaper = procs.become_subreaper()
    try:
        _close(os.path.dirname(LOGS))
    except OSError:
        pass
    outputs = Outputs(LOGS)
    outputs.remove(OUTPUTS)
    metrics = {}
    try:
        metrics["root_path_closed_here"] = close_root_path()
        metrics["records_closed"] = close_records()
        reward = check(metrics)
        settle(outputs)
    except Exception:  # noqa: BLE001 - any failure here is the check's, never the submission's
        error = traceback.format_exc()
        try:
            settle(outputs)
        except Exception:  # noqa: BLE001
            error += (
                "\nwhile ending the submission's processes:\n" + traceback.format_exc()
            )
        outputs.write("evaluation-error.txt", error)
        print(error, file=sys.stderr)
        return 1
    metrics.update(
        seconds=round(time.monotonic() - began, 1),
        output_folder_closed=outputs.closed,
        grader_protected_from_oom=protected,
        adopts_orphans=reaper,
    )
    outputs.write("metrics.json", json.dumps(metrics, indent=1))
    outputs.write("reward.txt", f"{reward:.6f}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

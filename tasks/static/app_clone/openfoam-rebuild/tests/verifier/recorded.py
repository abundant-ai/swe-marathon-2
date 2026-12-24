"""Replays a recorded program run and compares the outcome with the record.

One run gives several checks: "exit" (exit code), "files" (no expected file missing, and no
other file written, changed or removed), "stdout", "stderr", and "file <path>" for each file
the program wrote.
"""

from __future__ import annotations

import base64
import contextlib
import errno
import json
import math
import os
import re
import selectors
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import time
from concurrent.futures import FIRST_COMPLETED, wait
from dataclasses import dataclass, field
from pathlib import Path

from . import compare as C
from . import normalise as N
from .contracts import EvaluationError

# Popen OSError codes caused by a defective candidate executable (scored as candidate failure).
CANDIDATE_EXEC_ERRNOS = frozenset(
    {
        errno.ENOENT,
        errno.EACCES,
        errno.ENOEXEC,
        errno.ENOTDIR,
        errno.EISDIR,
        errno.ELOOP,
        errno.ENAMETOOLONG,
        errno.EPERM,
        errno.ETXTBSY,
    }
)
_LAUNCH_ERRORS = CANDIDATE_EXEC_ERRNOS
# Transient host-side launch errors retried briefly before aborting via EvaluationError.
TRANSIENT_LAUNCH_ERRNOS = frozenset(
    {
        errno.EAGAIN,
        errno.ENOMEM,
        errno.ENFILE,
        errno.EMFILE,
        errno.EINTR,
    }
)
LAUNCH_MAX_RETRIES = 4
LAUNCH_BACKOFF_BASE = 0.05

LOGS = [r"(.*/)?log\.[^/]*"]
MPIRUN = "/usr/bin/mpirun"
MAX_FILE_BYTES = 4 << 30  # a written file larger than this is not compared
MAX_STREAM_BYTES = (
    64 << 20
)  # cap captured stdout/stderr per stream to prevent worker OOM
RECORDING_HOME = "/home/dev"  # HOME of the user the tests were recorded as, where a record does not say


def _chown_tree(root: str | os.PathLike, uid: int, gid: int) -> None:
    try:
        os.chown(root, uid, gid, follow_symlinks=False)
    except OSError:
        return
    for d, dirs, files in os.walk(root):
        for name in dirs + files:
            p = os.path.join(d, name)
            try:
                os.chown(p, uid, gid, follow_symlinks=False)
            except OSError:
                pass


def _communicate_bounded(
    p: subprocess.Popen, timeout: float, max_bytes: int
) -> tuple[bytes, bytes, str | None]:
    """Read stdout and stderr from `p` up to `max_bytes` per stream within `timeout`.

    Returns:
        (stdout_bytes, stderr_bytes, exceeded_stream_name_or_None).
    Raises:
        subprocess.TimeoutExpired: If `p` does not finish within `timeout`.
    """
    deadline = time.monotonic() + timeout
    chunks: dict[str, list[bytes]] = {"stdout": [], "stderr": []}
    sizes: dict[str, int] = {"stdout": 0, "stderr": 0}
    sel = selectors.DefaultSelector()
    try:
        for name, pipe in (("stdout", p.stdout), ("stderr", p.stderr)):
            if pipe is not None:
                os.set_blocking(pipe.fileno(), False)
                sel.register(pipe, selectors.EVENT_READ, data=name)
        while sel.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(p.args, timeout)
            events = sel.select(timeout=remaining)
            if not events:
                raise subprocess.TimeoutExpired(p.args, timeout)
            for key, _ in events:
                name = key.data
                pipe = key.fileobj
                try:
                    chunk = os.read(pipe.fileno(), 65536)
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    sel.unregister(pipe)
                    pipe.close()
                    continue
                sizes[name] += len(chunk)
                if sizes[name] > max_bytes:
                    return b"", b"", name
                chunks[name].append(chunk)
        if p.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(p.args, timeout)
            p.wait(timeout=remaining)
        return b"".join(chunks["stdout"]), b"".join(chunks["stderr"]), None
    finally:
        for key in list(sel.get_map().values()):
            with contextlib.suppress(Exception):
                sel.unregister(key.fileobj)
            with contextlib.suppress(OSError):
                key.fileobj.close()
        sel.close()
        for pipe in (p.stdout, p.stderr):
            if pipe is not None and not pipe.closed:
                with contextlib.suppress(OSError):
                    pipe.close()


def _status_is_dead(status_path: str) -> bool:
    try:
        with open(status_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("State:"):
                    parts = line.split()
                    return len(parts) >= 2 and parts[1].startswith(("Z", "X"))
    except OSError:
        return True
    return False


def _proc_matches_uid(pid_dir: str, uid: int) -> bool:
    """True only for a live process whose /proc/<pid>/status Uid line contains `uid`.
    Single-thread zombies (State: Z/X with Threads: 1, or all task threads Z/X) are ignored,
    whereas a multithreaded process whose thread-group leader exited (State: Z with live
    worker threads, Threads > 1) still matches so kill_user terminates it."""
    uid_str = str(uid)
    matched_uid = False
    is_dead_leader = False
    threads = 1
    try:
        with open(
            os.path.join(pid_dir, "status"), "r", encoding="utf-8", errors="ignore"
        ) as f:
            for line in f:
                if line.startswith("State:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].startswith(("Z", "X")):
                        is_dead_leader = True
                elif line.startswith("Threads:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        threads = int(parts[1])
                elif line.startswith("Uid:"):
                    matched_uid = uid_str in line.split()[1:]
    except OSError:
        return False
    if not matched_uid:
        return False
    if not is_dead_leader:
        return True
    if threads <= 1:
        return False
    task_dir = os.path.join(pid_dir, "task")
    try:
        tids = [t for t in os.listdir(task_dir) if t.isdigit()]
    except OSError:
        # Cannot inspect task threads when Threads > 1: assume live worker threads remain.
        return True
    if not tids:
        return True
    return any(
        not _status_is_dead(os.path.join(task_dir, tid, "status")) for tid in tids
    )


def _proc_diag(pid: int) -> str:
    state = comm = threads = "?"
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("Name:"):
                    comm = line.split(":", 1)[1].strip()
                elif line.startswith("State:"):
                    state = line.split(":", 1)[1].strip()
                elif line.startswith("Threads:"):
                    threads = line.split(":", 1)[1].strip()
    except OSError:
        return f"{pid}(gone)"
    return f"{pid}({comm}, state={state}, threads={threads})"


def kill_user(uid: int, timeout: float = 60.0) -> None:
    """SIGKILL every live process owned by `uid` (including setsid daemons and grandchildren),
    waiting up to `timeout` seconds until none remain in /proc."""
    if not os.path.isdir("/proc"):
        return
    self_pid = os.getpid()
    deadline = time.monotonic() + timeout
    attempt = 0
    pids: list[int] = []
    while True:
        pids = []
        try:
            entries = os.listdir("/proc")
        except OSError:
            return
        for d in entries:
            if d.isdigit():
                pid = int(d)
                if pid != self_pid and _proc_matches_uid(f"/proc/{d}", uid):
                    pids.append(pid)
        if not pids:
            return
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        if time.monotonic() >= deadline:
            break
        attempt += 1
        time.sleep(0.05 if attempt <= 20 else 0.1)
    detail = ", ".join(_proc_diag(pid) for pid in pids[:8])
    raise EvaluationError(f"could not stop all processes for uid {uid}: {detail}")


def clean_user_temp(uid: int) -> None:
    """Remove any leftover files or directories owned by `uid` in shared temp mounts."""
    for base in ("/tmp", "/var/tmp", "/dev/shm"):
        if not os.path.isdir(base):
            continue
        try:
            with os.scandir(base) as it:
                for entry in it:
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if st.st_uid != uid:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            shutil.rmtree(entry.path, ignore_errors=True)
                        else:
                            os.unlink(entry.path)
                    except OSError:
                        pass
        except OSError:
            pass


def processes(program, args):
    """Processors a recorded command keeps busy: the process count given to mpirun, else one."""
    if program == "mpirun":
        for flag in ("-n", "-np", "--np", "-c"):
            if flag in args:
                return int(args[args.index(flag) + 1])
    return 1


def run_packed(pool, jobs, cpus):
    """Runs jobs [(processors, fn, *args)] on `pool` in the given order, starting each only when
    its processors are free (one wider than the machine runs alone), so that runs are not slowed
    by sharing processors. Yields (index in jobs, result) as they finish."""
    running, free, nxt = {}, cpus, 0
    while nxt < len(jobs) or running:
        while nxt < len(jobs) and min(jobs[nxt][0], cpus) <= free:
            n, fn, *args = jobs[nxt]
            running[pool.submit(fn, *args)] = (nxt, min(n, cpus))
            free -= min(n, cpus)
            nxt += 1
        done, _ = wait(running, return_when=FIRST_COMPLETED)
        for f in done:
            i, n = running.pop(f)
            free += n
            yield i, f.result()


@dataclass
class Record:
    """A recorded run. `input` and `output` map a path in the case to the sha256 of its
    content (found by `blob`), None for an empty folder, or "link:<target>"."""

    command: dict
    input: dict
    output: dict
    removed: set
    exit: int
    stdout: str
    stderr: str
    blob: callable = field(repr=False)
    stdin: bytes | None = None

    @staticmethod
    def _parse_stdin(raw: dict) -> bytes | None:
        if raw.get("stdin_b64") is not None:
            return base64.b64decode(raw["stdin_b64"])
        val = raw.get("stdin")
        if val is None and isinstance(raw.get("command"), dict):
            val = raw["command"].get("stdin")
        if val is None:
            return None
        if isinstance(val, bytes):
            return val
        if isinstance(val, str):
            return val.encode("utf-8")
        if isinstance(val, dict) and isinstance(val.get("base64"), str):
            return base64.b64decode(val["base64"])
        raise ValueError(f"unsupported stdin field type: {type(val).__name__}")

    @classmethod
    def load(cls, path, files_dir):
        """A record file of the test dataset; contents are in files_dir/<h[:2]>/<h>."""
        r = json.loads(Path(path).read_text())
        return cls(
            r["command"],
            r["input"],
            r["output"],
            {x for x in r["removed"] if x},
            r["exit"],
            r["stdout"],
            r["stderr"],
            lambda h: os.path.join(files_dir, h[:2], h),
            stdin=cls._parse_stdin(r),
        )

    def files(self, part):
        """{path: content file} of the input or output files."""
        return {
            rel: self.blob(h)
            for rel, h in getattr(self, part).items()
            if h and not h.startswith("link:")
        }

    def links(self, part):
        return {
            rel: h[5:]
            for rel, h in getattr(self, part).items()
            if h and h.startswith("link:")
        }


@dataclass
class Limits:
    """How the program is run: base environment (HOME, TMPDIR and PWD are set per run),
    time limit and, when set, the user."""

    env: dict
    timeout: float
    uid: int | None = None
    gid: int | None = None


class Run:
    """Sets up the recorded input in a new private 0700 folder and runs the command there
    under an isolated worker UID, then reaps all processes and re-owns the folder to root."""

    def __init__(self, rec: Record, limits: Limits, work_root=None):
        self.rec = rec
        self._uid = limits.uid
        self.work = tempfile.mkdtemp(prefix="run-", dir=work_root)
        self.private: str | None = None
        try:
            os.chmod(self.work, 0o700)
            self.root = os.path.join(self.work, os.path.basename(rec.command["root"]))
            for rel, h in rec.input.items():
                if h is None:
                    os.makedirs(os.path.join(self.root, rel), exist_ok=True)
                elif h.startswith("link:"):
                    os.makedirs(
                        os.path.dirname(os.path.join(self.root, rel)), exist_ok=True
                    )
                    os.symlink(h[5:], os.path.join(self.root, rel))
            for rel, src in rec.files("input").items():
                dst = os.path.join(self.root, rel)
                if os.path.lexists(dst):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
                os.chmod(
                    dst, 0o755 if os.path.basename(rel).startswith("All") else 0o644
                )
            os.makedirs(self.root, exist_ok=True)
            # the input as set up, kept where the program cannot reach it (a folder only root opens)
            self.private = tempfile.mkdtemp(prefix="before-", dir=work_root)
            self.before = os.path.join(self.private, "case")
            shutil.copytree(self.root, self.before, symlinks=True)
            cwd = os.path.normpath(os.path.join(self.root, rec.command["cwd"]))
            os.makedirs(cwd, exist_ok=True)
            home, tmp = (
                os.path.join(self.work, ".home"),
                os.path.join(self.work, ".tmp"),
            )
            self.home = home
            os.makedirs(home)
            os.makedirs(tmp)
            if limits.uid is not None:
                _chown_tree(self.work, limits.uid, limits.gid)
            env = {**limits.env, "HOME": home, "TMPDIR": tmp, "PWD": cwd}
            t0 = time.time()
            self.timed_out = False
            self.fs_error: str | None = None
            stream_limit = max(
                MAX_STREAM_BYTES,
                len(rec.stdout.encode("utf-8")),
                len(rec.stderr.encode("utf-8")),
            )
            # mpirun is the system's, never one of the submission's programs
            program = rec.command["program"]
            if program == "mpirun":
                program = MPIRUN
            stdin_file = None
            if rec.stdin is not None:
                stdin_path = os.path.join(self.private, "stdin")
                with open(stdin_path, "wb") as sf:
                    sf.write(rec.stdin)
                stdin_file = open(stdin_path, "rb")
                os.unlink(stdin_path)
            try:
                p = self._spawn(
                    program,
                    rec.command["args"],
                    cwd,
                    env,
                    limits,
                    stdin=stdin_file,
                )
            finally:
                if stdin_file is not None:
                    stdin_file.close()
            if p is not None:
                try:
                    out, err, exceeded = _communicate_bounded(
                        p, limits.timeout, stream_limit
                    )
                    if exceeded is not None:
                        self.rc = None
                        self.out = b""
                        self.err = (
                            f"{exceeded} exceeded {stream_limit} byte capture limit"
                        ).encode()
                    else:
                        self.out, self.err = out, err
                        # a program killed by signal N: the shell reports 128+N, Python -N
                        self.rc = (
                            p.returncode if p.returncode >= 0 else 128 - p.returncode
                        )
                except subprocess.TimeoutExpired:
                    self.timed_out, self.rc, self.out, self.err = True, None, b"", b""
                finally:  # the program and anything it started
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    p.wait()
                    if limits.uid is not None and os.geteuid() == 0:
                        kill_user(limits.uid)
                        clean_user_temp(limits.uid)
                        try:
                            _chown_tree(self.work, 0, 0)
                            os.chmod(self.work, 0o700)
                        except OSError as e:
                            self.fs_error = str(e)
            elif limits.uid is not None and os.geteuid() == 0:
                kill_user(limits.uid)
                clean_user_temp(limits.uid)
                try:
                    _chown_tree(self.work, 0, 0)
                    os.chmod(self.work, 0o700)
                except OSError as e:
                    self.fs_error = str(e)
            self.seconds = time.time() - t0
        except BaseException:
            self.close()
            raise

    def _spawn(
        self,
        program: str,
        args: list,
        cwd: str,
        env: dict,
        limits: Limits,
        *,
        stdin=None,
    ) -> subprocess.Popen | None:
        """Spawn the candidate process, distinguishing candidate execution defects from
        transient host launch failures (retried briefly before raising EvaluationError)."""
        for attempt in range(LAUNCH_MAX_RETRIES + 1):
            try:
                return subprocess.Popen(
                    [program, *args],
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.DEVNULL if stdin is None else stdin,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    user=limits.uid,
                    group=limits.gid,
                    extra_groups=[] if limits.uid is not None else None,
                    start_new_session=True,
                )
            except OSError as e:
                if e.errno in CANDIDATE_EXEC_ERRNOS:
                    self.rc, self.out, self.err = None, b"", str(e).encode()
                    return None
                if e.errno in TRANSIENT_LAUNCH_ERRNOS and attempt < LAUNCH_MAX_RETRIES:
                    time.sleep(LAUNCH_BACKOFF_BASE * (2**attempt))
                    continue
                raise EvaluationError(f"failed to launch {program!r}: {e}") from e
        raise EvaluationError(f"failed to launch {program!r} after retries")

    def close(self):
        if self._uid is not None and os.geteuid() == 0:
            try:
                kill_user(self._uid)
                clean_user_temp(self._uid)
            except EvaluationError:
                pass
        if getattr(self, "work", None):
            shutil.rmtree(self.work, ignore_errors=True)
        if getattr(self, "private", None):
            shutil.rmtree(self.private, ignore_errors=True)


def check(run: Run, tols=None, masked=(), calibrating=False, host=None):
    """Compares a run with its record. Returns {check name: compare.Result}."""
    rec = run.rec
    tols = dict(tols or {})
    tols.update({k: math.inf for k in masked if C.is_valid_masked_key(k)})
    checks = {name: C.Result() for name in ("exit", "files", "stdout", "stderr")}
    expected = rec.files("output")
    ref_files = {**rec.files("input"), **expected}
    for rel in expected:
        checks[f"file {rel}"] = C.Result()
    if run.timed_out or run.rc is None:
        reason = "timed out" if run.timed_out else run.err.decode("utf-8", "replace")
        for r in checks.values():
            r.fail("run", reason)
        return checks
    if run.rc != rec.exit:
        checks["exit"].fail("exit", f"{rec.exit} expected, got {run.rc}")
    for stream, got in (("stdout", run.out), ("stderr", run.err)):
        g = N.normalise(
            getattr(rec, stream),
            case_dir=rec.command["root"],
            host=rec.command["host"],
            home=rec.command.get("home", RECORDING_HOME),
            install=(N.RECORDED_INSTALL,),
        )
        c = N.normalise(
            got.decode("utf-8", "replace"),
            case_dir=run.root,
            host=host or socket.gethostname(),
            home=run.home,
            install=N.SUBMISSION_INSTALL,
        )
        C.compare_lines(
            g, c, tols, checks[stream], prefix=f"{stream} ", calibrating=calibrating
        )
    if getattr(run, "fs_error", None):
        checks["files"].fail(
            "case", f"filesystem error in case directory: {run.fs_error}"
        )
    if os.path.islink(run.root) or not os.path.isdir(run.root):
        checks["files"].fail("case", "case directory was removed or replaced by a link")
        for rel in expected:
            checks[f"file {rel}"].fail(rel, "missing")
        return checks
    walk_errors: list[OSError] = []
    after = C.list_files(run.root, ignore=LOGS, onerror=walk_errors.append)
    if walk_errors:
        checks["files"].fail("case", f"unreadable case directory: {walk_errors[0]}")
    before = set(C.list_files(run.before, ignore=LOGS))
    links = rec.links("output")
    for rel, target in links.items():
        got = os.path.join(run.root, rel)
        try:
            ok_link = os.path.islink(got) and os.readlink(got) == target
        except OSError:
            ok_link = False
        if not ok_link:
            checks["files"].fail(rel, f"symbolic link to {target!r} expected")
    for rel in after:
        if rel in expected or rel in links:
            continue
        if rel not in before:
            if not _is_unrecorded_decompose_uniform_link(run, rec, expected, rel):
                checks["files"].fail(rel, "written, but not by OpenFOAM")
        elif not _same(run.root, run.before, rel):
            checks["files"].fail(rel, "changed, but not by OpenFOAM")
    removed = before - set(after)
    if removed != rec.removed:
        checks["files"].fail(
            "removed", f"expected {sorted(rec.removed)[:5]}, got {sorted(removed)[:5]}"
        )
    for rel, src in expected.items():
        got = os.path.join(run.root, rel)
        try:
            exists = os.path.lexists(got)
        except OSError as e:
            checks["files"].fail(rel, f"unreadable output path: {e}")
            checks[f"file {rel}"].fail(rel, f"unreadable output path: {e}")
            continue
        if not exists:
            checks["files"].fail(rel, "missing")
            checks[f"file {rel}"].fail(rel, "missing")
            continue
        if not _regular(run.root, rel):
            checks["files"].fail(rel, "not a regular file")
            checks[f"file {rel}"].fail(rel, "not a regular file")
            continue
        try:
            size = os.path.getsize(got)
        except OSError as e:
            checks["files"].fail(rel, f"unreadable output file: {e}")
            checks[f"file {rel}"].fail(rel, f"unreadable output file: {e}")
            continue
        if size > MAX_FILE_BYTES:
            checks[f"file {rel}"].fail(rel, "larger than any file OpenFOAM writes here")
            continue
        C.compare_file(
            src,
            got,
            tols,
            checks[f"file {rel}"],
            rel,
            calibrating,
            ref_files=ref_files,
        )
    return checks


_DECOMPOSE_UNIFORM_LINK = re.compile(
    r"^(?P<base>(?:.+/)?)(?P<proc>processor\d+)/(?P<subpath>.+)/uniform$"
)


def _real_dir(root: str, rel: str) -> str | None:
    """Return full path if `rel` is an existing directory under `root` with no symlinks."""
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    cur = root
    for p in parts:
        cur = os.path.join(cur, p)
        if os.path.islink(cur) or not os.path.isdir(cur):
            return None
    return cur


def _is_unrecorded_decompose_uniform_link(
    run: Run, rec: Record, expected: dict[str, str], rel: str
) -> bool:
    """Allow OpenFOAM `decomposePar`'s unrecorded `processor<N>/<time>/uniform` directory
    symlinks to `<time>/uniform` (omitted by `os.walk` during `d964394` dataset packing)."""
    if os.path.basename(rec.command.get("program", "")) != "decomposePar":
        return False
    m = _DECOMPOSE_UNIFORM_LINK.match(rel)
    if not m:
        return False
    base, proc, subpath = m.group("base"), m.group("proc"), m.group("subpath")
    proc_prefix = f"{base}{proc}/"
    if not any(e.startswith(proc_prefix) for e in expected):
        return False
    src_rel = f"{base}{subpath}/uniform"
    if _real_dir(run.before, src_rel) is None:
        return False
    src_root = _real_dir(run.root, src_rel)
    if src_root is None:
        return False
    full = os.path.join(run.root, rel)
    if not os.path.islink(full) or not os.path.isdir(full):
        return False
    try:
        root_real = os.path.realpath(run.root)
        full_real = os.path.realpath(full)
        src_real = os.path.realpath(src_root)
        return (
            full_real == src_real
            and os.path.commonpath([root_real, full_real]) == root_real
        )
    except (OSError, ValueError):
        return False


def _regular(root, rel):
    """A regular file, reached without a link on the way: the verifier reads as root and
    follows no link, in the case root, the file's name, or the folders above it."""
    try:
        if os.path.islink(root):
            return False
        path = root
        for part in rel.split("/"):
            path = os.path.join(path, part)
            if os.path.islink(path):
                return False
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _same(root, before, rel):
    """rel under root (written by the program) is still rel under before (the input as set up)."""
    a, b = os.path.join(root, rel), os.path.join(before, rel)
    try:
        if os.path.islink(a) or os.path.islink(b):
            return (
                os.path.islink(a)
                and os.path.islink(b)
                and os.readlink(a) == os.readlink(b)
            )
        if not _regular(root, rel) or os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, "rb") as f, open(b, "rb") as g:
            return f.read() == g.read()
    except OSError:
        return False

"""A recorded `kicad-cli` run: the project folder before the run, the arguments, and what the
run produced. Replaying runs the same arguments on a fresh copy of the folder and compares.

One record gives these checks: "exit" (exit code), "stdout", "stderr", "files" (no file written,
changed or removed other than the recorded ones) and "file <path>" for each file written.
"""

from __future__ import annotations

import errno
import gzip
import hashlib
import json
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass, field

from . import compare as C
from . import normalise as N
from .contracts import EvaluationError

# Popen OSError codes caused by a defective candidate executable (scored as candidate failure).
CANDIDATE_EXEC_ERRNOS = frozenset(
    {
        errno.ENOEXEC,
        errno.ENOENT,
        errno.EACCES,
        errno.EISDIR,
        errno.ENOTDIR,
        errno.ELOOP,
        errno.ENAMETOOLONG,
        errno.ETXTBSY,
    }
)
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
MAX_STREAM_BYTES = 64 << 20  # 64 MiB streaming capture cap per stdout/stderr stream
SHUTDOWN_GRACE_SECONDS = (
    0.25  # bounded post-exit wait before flagging surviving children
)
SHUTDOWN_POLL_INTERVAL = 0.05


def _chown_tree(root: str | os.PathLike, uid: int, gid: int) -> None:
    try:
        os.chown(root, uid, gid, follow_symlinks=False)
    except OSError:
        return
    if os.path.islink(root) or not os.path.isdir(root):
        return
    for d, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            p = os.path.join(d, name)
            try:
                os.chown(p, uid, gid, follow_symlinks=False)
            except OSError:
                pass


def _communicate_bounded(
    p: subprocess.Popen,
    timeout: float,
    max_bytes: int = MAX_STREAM_BYTES,
) -> tuple[bytes, bytes, bool, bool]:
    """Capture stdout and stderr concurrently up to `max_bytes` each (draining any excess
    without buffering it in memory) and wait for `p` within `timeout` seconds."""
    end = time.monotonic() + timeout
    bufs = [bytearray(), bytearray()]
    truncated = [False, False]
    streams = (p.stdout, p.stderr)
    sel = selectors.DefaultSelector()
    try:
        for idx, stream in enumerate(streams):
            if stream is not None:
                os.set_blocking(stream.fileno(), False)
                sel.register(stream, selectors.EVENT_READ, data=idx)
        while sel.get_map():
            rem = end - time.monotonic()
            if rem <= 0:
                raise subprocess.TimeoutExpired(p.args, timeout)
            events = sel.select(timeout=rem)
            if not events:
                raise subprocess.TimeoutExpired(p.args, timeout)
            for key, _ in events:
                idx = key.data
                try:
                    chunk = os.read(key.fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    sel.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                if not truncated[idx]:
                    keep = max_bytes - len(bufs[idx])
                    if len(chunk) <= keep:
                        bufs[idx].extend(chunk)
                    else:
                        if keep > 0:
                            bufs[idx].extend(chunk[:keep])
                        truncated[idx] = True
        rem = max(0.0, end - time.monotonic())
        p.wait(timeout=rem)
    finally:
        sel.close()
        for stream in streams:
            if stream is not None and not stream.closed:
                stream.close()
    return bytes(bufs[0]), bytes(bufs[1]), truncated[0], truncated[1]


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


def live_user_pids(uid: int) -> list[int]:
    """Return PIDs of live (non-zombie) processes currently owned by `uid` (excluding self)."""
    if not os.path.isdir("/proc"):
        return []
    self_pid = os.getpid()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    pids: list[int] = []
    for d in entries:
        if d.isdigit():
            pid = int(d)
            if pid != self_pid and _proc_matches_uid(f"/proc/{d}", uid):
                pids.append(pid)
    return pids


def detect_leftover_user_procs(
    uid: int,
    grace: float = SHUTDOWN_GRACE_SECONDS,
    poll_interval: float = SHUTDOWN_POLL_INTERVAL,
) -> list[int]:
    """Check whether any live non-zombie processes still run under isolated worker `uid`
    after normal command exit. Returns immediately with `[]` when no processes remain; if
    any are present, polls up to `grace` seconds to allow dying children to finish exiting,
    then returns any surviving PIDs."""
    pids = live_user_pids(uid)
    if not pids or grace <= 0:
        return pids
    deadline = time.monotonic() + grace
    while pids:
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        time.sleep(min(poll_interval, rem))
        pids = live_user_pids(uid)
    return pids


def kill_user(uid: int) -> None:
    """SIGKILL every process owned by `uid` (including setsid daemons and grandchildren),
    waiting until none remain in /proc."""
    if uid <= 0 or not os.path.isdir("/proc"):
        return
    for _ in range(100):
        pids = live_user_pids(uid)
        if not pids:
            return
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.05)
    raise EvaluationError(f"could not stop all processes for uid {uid}")


def clean_user_temp(uid: int) -> None:
    """Remove any leftover files or directories owned by `uid` in shared temp mounts."""
    if uid <= 0:
        return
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


def read_blob(path: str) -> bytes:
    """Content of a stored file (gzip-compressed in the dataset)."""
    with gzip.open(path, "rb") as f:
        return f.read()


def _read_sexpr_input_text(rel: str, blob_path: str) -> str | None:
    """Return UTF-8 text of a stored input blob if it is a KiCad s-expression file,
    reading only the header for non-s-expression inputs."""
    with gzip.open(blob_path, "rb") as f:
        head = f.read(1024)
        if C.kicad_sexpr_kind_bytes(rel, head) is None:
            return None
        rest = f.read()
    try:
        return (head + rest).decode("utf-8")
    except UnicodeDecodeError:
        return None


# Volatile KiCad CLI project sidecars (project-local settings and footprint cache)
# written next to projects during recorded replays; persistent files (such as `.history/...`)
# and leftover lock files (`*.lck`) are never ignored.
IGNORED = re.compile(r"(^|/)([^/]+\.kicad_prl|fp-info-cache)$")


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree(root: str, *, ignore_transient: bool = True) -> dict[str, str]:
    """{relative path: sha256} of the regular files under root. When `ignore_transient` is
    False, returns a complete unfiltered snapshot including every regular file."""
    out = {}
    if os.path.islink(root) or not os.path.isdir(root):
        return out
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root)
            if ignore_transient and IGNORED.search(rel):
                continue
            st = os.lstat(p)
            if stat.S_ISREG(st.st_mode):
                if st.st_size > C.MAX_FILE_BYTES:
                    out[rel] = f"oversize:{st.st_size}"
                else:
                    out[rel] = sha256(p)
    return out


@dataclass
class Record:
    """`input` and `output` map a path in the project folder to the sha256 of its content, which
    `blob` locates (gzip-compressed). Plots (SVG, PDF, PostScript) are kept only as their rendered
    pages: `rendered` maps such an output to the sha256s of its page images (PNG). `root` and
    `home` are the folder and HOME the run was recorded in."""

    id: str
    family: str
    argv: list
    root: str
    home: str
    input: dict
    output: dict
    removed: list
    exit: int
    stdout: str
    stderr: str
    seconds: float
    checks: list = field(default_factory=list)
    rendered: dict = field(default_factory=dict)
    blob: callable = field(default=None, repr=False)

    @classmethod
    def load(cls, path: str, files_dir: str) -> Record:
        with open(path) as f:
            r = json.load(f)
        keys = {
            k: r[k]
            for k in (
                "id",
                "family",
                "argv",
                "root",
                "home",
                "input",
                "output",
                "removed",
                "exit",
                "stdout",
                "stderr",
                "seconds",
            )
        }
        return cls(
            **keys,
            checks=r.get("checks", []),
            rendered=r.get("rendered", {}),
            blob=lambda h: os.path.join(files_dir, h[:2], h + ".gz"),
        )

    def check_names(self) -> list[str]:
        return ["exit", "stdout", "stderr", "files"] + [
            f"file {rel}" for rel in sorted(self.output)
        ]


@dataclass
class Limits:
    env: dict
    timeout: float
    uid: int | None = None
    gid: int | None = None
    deadline: float | None = None


class Run:
    """Copies the recorded input into a new private 0700 folder and runs the recorded arguments
    there with a new empty HOME and TMPDIR under an isolated worker UID."""

    def __init__(
        self,
        rec: Record,
        limits: Limits,
        work_root: str | None = None,
        program: str = "kicad-cli",
    ):
        self.rec = rec
        self._uid = limits.uid
        try:
            self.work = tempfile.mkdtemp(prefix="run-", dir=work_root)
        except OSError as e:
            raise EvaluationError(f"could not create run directory: {e}") from e
        try:
            os.chmod(self.work, 0o700)
            self.root = os.path.join(self.work, "p")
            os.makedirs(self.root)
            for rel, h in rec.input.items():
                try:
                    blob_data = read_blob(rec.blob(h))
                except Exception as e:
                    raise EvaluationError(
                        f"recorded input {rel} of {rec.id} unreadable: {type(e).__name__}"
                    ) from e
                dst = os.path.join(self.root, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    f.write(blob_data)
            self.before = tree(self.root)
            self.home = os.path.join(self.work, "home")
            tmp = os.path.join(self.work, "tmp")
            os.makedirs(self.home)
            os.makedirs(tmp)
            for sub in (self.root, self.home, tmp):
                os.chmod(sub, 0o700)
            if limits.uid is not None:
                # Keep self.work owned by root:root (0711) so the candidate can traverse into
                # p/home/tmp but cannot unlink or replace $PWD (self.root) with a symlink.
                os.chmod(self.work, 0o711)
                for sub in (self.root, self.home, tmp):
                    _chown_tree(sub, limits.uid, limits.gid)
            env = {**limits.env, "HOME": self.home, "TMPDIR": tmp, "PWD": self.root}
            t0 = time.time()
            self.timed_out = False
            self.leftover_procs = False
            self.out_truncated = False
            self.err_truncated = False
            self.fs_error: str | None = None
            run_timeout = limits.timeout
            if limits.deadline is not None:
                rem = limits.deadline - t0
                if rem <= 0:
                    self.timed_out, self.rc, self.out, self.err = True, None, b"", b""
                    p = None
                else:
                    run_timeout = min(run_timeout, rem)
                    p = self._spawn(program, rec.argv, env, limits)
            else:
                p = self._spawn(program, rec.argv, env, limits)
            if p is not None:
                try:
                    (
                        self.out,
                        self.err,
                        self.out_truncated,
                        self.err_truncated,
                    ) = _communicate_bounded(p, run_timeout, MAX_STREAM_BYTES)
                    self.rc = p.returncode if p.returncode >= 0 else 128 - p.returncode
                except subprocess.TimeoutExpired:
                    self.timed_out, self.rc, self.out, self.err = True, None, b"", b""
                    self.out_truncated = False
                    self.err_truncated = False
                finally:
                    if (
                        not self.timed_out
                        and limits.uid is not None
                        and os.geteuid() == 0
                    ):
                        p.wait()
                        if detect_leftover_user_procs(limits.uid):
                            self.leftover_procs = True
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    p.wait()
                    if limits.uid is not None and os.geteuid() == 0:
                        kill_user(limits.uid)
                        clean_user_temp(limits.uid)
                        for sub in (self.root, self.home, tmp):
                            _chown_tree(sub, 0, 0)
                        os.chmod(self.work, 0o700)
            elif limits.uid is not None and os.geteuid() == 0:
                kill_user(limits.uid)
                clean_user_temp(limits.uid)
                for sub in (self.root, self.home, tmp):
                    _chown_tree(sub, 0, 0)
                os.chmod(self.work, 0o700)
            self.seconds = time.time() - t0
            if not os.path.islink(self.root) and os.path.isdir(self.root):
                self.after = tree(self.root)
            else:
                self.after = {}
                self.fs_error = "run directory missing or replaced with symlink"
        except BaseException:
            self.close()
            raise

    def _spawn(
        self, program: str, argv: list, env: dict, limits: Limits
    ) -> subprocess.Popen | None:
        """Spawn the candidate process, distinguishing candidate execution defects from
        transient host launch failures (which are retried, then raised as EvaluationError)."""
        for attempt in range(LAUNCH_MAX_RETRIES + 1):
            try:
                return subprocess.Popen(
                    [program, *argv],
                    cwd=self.root,
                    env=env,
                    stdin=subprocess.DEVNULL,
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
                raise EvaluationError(f"replay launch failed: {e}") from e
        raise EvaluationError("replay launch failed after retries")

    def written(self) -> dict[str, str]:
        """Files new or changed by the run."""
        return {rel: h for rel, h in self.after.items() if self.before.get(rel) != h}

    def removed(self) -> list[str]:
        return sorted(set(self.before) - set(self.after))

    def close(self):
        if self._uid is not None and os.geteuid() == 0:
            try:
                kill_user(self._uid)
                clean_user_temp(self._uid)
            except EvaluationError:
                pass
        shutil.rmtree(self.work, ignore_errors=True)


def check(
    run: Run,
    invariants: set[str] | frozenset[str] = frozenset(),
    unstable: set[str] | frozenset[str] = frozenset(),
) -> dict[str, str | None]:
    """{check name: None if it passes, else the first difference} for every check of the record."""
    rec = run.rec
    names = rec.check_names()
    if run.timed_out:
        return {n: "timed out" for n in names}
    if getattr(run, "leftover_procs", False):
        return {n: "background process left running" for n in names}
    if getattr(run, "fs_error", None):
        return {n: run.fs_error for n in names}
    out = {}
    out["exit"] = (
        None if run.rc == rec.exit else f"exit code {rec.exit} expected, got {run.rc}"
    )
    for stream, got, trunc in (
        ("stdout", run.out, getattr(run, "out_truncated", False)),
        ("stderr", run.err, getattr(run, "err_truncated", False)),
    ):
        if trunc:
            out[stream] = (
                f"{stream} exceeded maximum captured size ({MAX_STREAM_BYTES} bytes)"
            )
            continue
        d = C.compare_stream(
            getattr(rec, stream),
            got.decode("utf-8", "replace"),
            rec.root,
            run.root,
            rec.home,
            run.home,
            stream=stream,
            argv=rec.argv,
        )
        out[stream] = None if d is None else f"{stream} {d}"
    written = run.written()
    problems = [
        f"{rel}: written, but not by KiCad" for rel in written if rel not in rec.output
    ]
    problems += [f"{rel}: missing" for rel in rec.output if rel not in run.after]
    if run.removed() != sorted(rec.removed):
        problems.append(
            f"removed files: {sorted(rec.removed)[:3]} expected, got {run.removed()[:3]}"
        )
    out["files"] = problems[0] if problems else None

    loaded: list[tuple[str, list | None, bytes | None, str | None]] = []
    for rel, h in sorted(rec.output.items()):
        if rel not in run.after:
            loaded.append((rel, None, None, None))
            continue
        pages = None
        expected = None
        try:  # the recorded side failing is the verifier's fault, not the submission's
            if rel in rec.rendered:
                pages = [
                    C.render.load_png(read_blob(rec.blob(p))) for p in rec.rendered[rel]
                ]
            else:
                expected = read_blob(rec.blob(h))
        except Exception as e:
            raise EvaluationError(
                f"recorded output {rel} of {rec.id} unreadable: {type(e).__name__}"
            ) from e
        kind = None
        if expected is not None and f"file {rel}" not in unstable:
            kind = C.kicad_sexpr_kind_bytes(rel, expected)
        loaded.append((rel, pages, expected, kind))

    sexpr_count = sum(1 for _, _, _, kind in loaded if kind is not None)
    seed_ids: dict[str, str] = {}
    if sexpr_count >= 1 and rec.input:
        removed_set = set(rec.removed)
        for rel, h in sorted(rec.input.items()):
            if rel in rec.output or rel in removed_set:
                continue
            try:
                text = _read_sexpr_input_text(rel, rec.blob(h))
            except Exception as e:
                raise EvaluationError(
                    f"recorded input {rel} of {rec.id} unreadable: {type(e).__name__}"
                ) from e
            if text is not None:
                N.seed_ids(text, seed_ids)
    use_shared_ids = sexpr_count >= 2 or bool(seed_ids)
    exp_ids: dict[str, str] | None = dict(seed_ids) if use_shared_ids else None
    got_ids: dict[str, str] | None = dict(seed_ids) if use_shared_ids else None

    # Lazy trusted board/schematic context from rec.input for validating nondeterministic
    # DRC/ERC endpoint selection without trusting candidate-modified files in run.root.
    report_ctx_cache: list = []

    def _load_report_context():
        if not report_ctx_cache:
            boards: list[tuple[str, str]] = []
            schematics: list[str] = []
            for in_rel, in_h in sorted(rec.input.items()):
                low = in_rel.lower()
                if not low.endswith((".kicad_pcb", ".kicad_sch")):
                    continue
                try:
                    raw = read_blob(rec.blob(in_h)).decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if low.endswith(".kicad_pcb") or raw.lstrip().startswith("(kicad_pcb"):
                    boards.append((in_rel, raw))
                elif low.endswith(".kicad_sch") or raw.lstrip().startswith(
                    "(kicad_sch"
                ):
                    schematics.append(raw)
            report_ctx_cache.append(
                N.build_report_context(boards=boards, schematics=schematics)
            )
        return report_ctx_cache[0]

    # Compare non-PCB files first so schematics/footprints populate shared UUID maps before
    # board files verify their cross-file sheet/symbol paths against those maps.
    ordered = [item for item in loaded if item[3] != "pcb"] + [
        item for item in loaded if item[3] == "pcb"
    ]
    file_results: dict[str, str | None] = {}
    for rel, pages, expected, kind in ordered:
        if rel not in run.after:
            file_results[rel] = "missing"
            continue
        got = os.path.join(run.root, rel)
        use_shared = kind is not None and exp_ids is not None
        try:
            if rel in rec.rendered:
                d = C.compare_plot_pages(pages, got, rel)
            elif f"file {rel}" in invariants:
                d = C.compare_invariant_file(
                    expected,
                    got,
                    rel,
                    rec.root,
                    run.root,
                    rec.home,
                    run.home,
                    exp_ids=exp_ids if use_shared else None,
                    got_ids=got_ids if use_shared else None,
                )
            else:
                d = C.compare_file(
                    expected,
                    got,
                    rel,
                    rec.root,
                    run.root,
                    rec.home,
                    run.home,
                    exp_ids=exp_ids if use_shared else None,
                    got_ids=got_ids if use_shared else None,
                    report_context_loader=_load_report_context,
                )
        except EvaluationError:
            raise
        except Exception as e:  # noqa: BLE001 - a submitted file that breaks the comparison fails it
            d = f"could not be compared ({type(e).__name__})"
        file_results[rel] = None if d is None else d

    for rel in sorted(rec.output):
        out[f"file {rel}"] = file_results[rel]
    return out

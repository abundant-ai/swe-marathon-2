"""Run submitted code only in an unprivileged, resource-limited worker.

Submitted Python runs in two places, both as a sandbox user in its own
process group with a scrubbed environment: the export worker
(``worker.py``), which traces ``trace_op`` into serialized JAX programs and
never sees data, and the submitted unit tests. The verifier itself runs only
the deserialized programs (see ``exported.py``).
"""

from __future__ import annotations

import os
import pwd
import secrets
import select
import shutil
import signal
import stat
import struct
import subprocess
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import numpy as np

from verifier.contracts import CandidateFailure, EvaluationError

THREAD_ENV = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
              "XLA_FLAGS": "--xla_cpu_multi_thread_eigen=false", "JAX_PLATFORMS": "cpu",
              "XLA_PYTHON_CLIENT_PREALLOCATE": "false", "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1"}
MAX_REPLY_BYTES = 1 << 30
SKIP = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "experiments", "report", "dev"}


def copy_tree(source: Path, dest: Path, skip: set[str] = SKIP) -> None:
    """Copy regular files and directories from ``source``; symbolic links and special files are dropped."""
    dest.mkdir(parents=True, exist_ok=True)
    for entry in os.scandir(source):
        if entry.name in skip:
            continue
        mode = os.lstat(entry.path).st_mode
        if stat.S_ISDIR(mode):
            copy_tree(Path(entry.path), dest / entry.name, skip)
        elif stat.S_ISREG(mode):
            shutil.copyfile(entry.path, dest / entry.name)


def private_dir(scratch: Path, owner: str | None) -> Path:
    """A fresh directory with an unguessable name under ``scratch``, owned by ``owner``."""
    path = scratch / secrets.token_hex(16)
    path.mkdir(mode=0o700)
    if owner is not None:
        entry = pwd.getpwnam(owner)
        os.chown(path, entry.pw_uid, entry.pw_gid)
    return path


def read_only_copy(app: Path, scratch: Path) -> Path:
    """A root-owned, world-readable copy of ``app/trace_op`` in an unguessable directory; returns its parent."""
    package = app / "trace_op"
    if not package.is_dir() or package.is_symlink():
        raise CandidateFailure("/app/trace_op is not a directory")
    root = private_dir(scratch, None)
    copy_tree(package, root / "trace_op", skip={"__pycache__", ".pytest_cache"})
    for path in [root, *root.rglob("*")]:
        os.chmod(path, 0o755 if path.is_dir() else 0o644)
    return root


def _ids(user: str | None) -> tuple[int, int] | None:
    if user is None:
        return None
    entry = pwd.getpwnam(user)
    return entry.pw_uid, entry.pw_gid


def kill_user(user: str | None) -> None:
    """Kill every process of the sandbox user."""
    if user is not None:
        subprocess.run(["pkill", "-KILL", "-u", user], check=False, capture_output=True)


class Exporter:
    """A long-lived export worker. Create one per evaluation and ``close`` it at the end."""

    def __init__(self, *, worker: Path, library: Path, app: Path, scratch: Path, user: str | None,
                 python: Path, memory_bytes: int, import_seconds: float, export_seconds: float) -> None:
        """Start the worker on a read-only copy of ``trace_op``.

        Raises:
            CandidateFailure: ``/app/trace_op`` is missing.
            EvaluationError: The worker could not be started.
        """
        self.user, self.first = user, True
        self.import_seconds, self.export_seconds = import_seconds, export_seconds
        code = read_only_copy(app, scratch)
        home = private_dir(scratch, user)
        to_r, to_w = os.pipe()
        from_r, from_w = os.pipe()
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), **THREAD_ENV}
        ids = _ids(user)
        try:
            self.process = subprocess.Popen(
                [str(python), "-I", "-B", str(worker), str(library), str(code), str(to_r), str(from_w),
                 str(memory_bytes)],
                pass_fds=(to_r, from_w), env=env, cwd=str(home), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                user=ids[0] if ids else None, group=ids[1] if ids else None, extra_groups=[] if ids else None)
        except OSError as exc:
            raise EvaluationError(f"could not start the export worker: {exc}") from exc
        os.close(to_r)
        os.close(from_w)
        self.writer, self.reader = os.fdopen(to_w, "wb"), from_r

    def _read_exact(self, size: int, deadline: float) -> bytes:
        chunks, remaining = [], size
        while remaining:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.reader], [], [], left)[0]:
                raise CandidateFailure("trace_op did not finish tracing in time")
            chunk = os.read(self.reader, min(remaining, 1 << 20))
            if not chunk:
                raise CandidateFailure("the process tracing trace_op exited")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def export(self, meta: dict) -> tuple[list[tuple[tuple[int, ...], str]], dict[str, bytes]]:
        """Request one export.

        Args:
            meta: ``spec`` (dict), ``seeds``, ``windows``, ``length``, ``float``, ``platform``.

        Returns:
            ``(aux_avals, blobs)``: the auxiliary leaves' shapes and dtypes, and
            the serialized ``init``, ``observe``, and ``targets`` programs.

        Raises:
            CandidateFailure: Tracing failed, timed out, or replied malformed data.
        """
        import io
        import json
        buffer = io.BytesIO()
        np.savez(buffer, meta=np.frombuffer(json.dumps({"op": "export", **meta}).encode(), dtype=np.uint8))
        payload = buffer.getvalue()
        try:
            self.writer.write(struct.pack("<Q", len(payload)) + payload)
            self.writer.flush()
        except OSError as exc:
            raise CandidateFailure("the process tracing trace_op exited") from exc
        limit = self.import_seconds if self.first else self.export_seconds
        self.first = False
        deadline = time.monotonic() + limit
        (size,) = struct.unpack("<Q", self._read_exact(8, deadline))
        if size > MAX_REPLY_BYTES:
            raise CandidateFailure("export reply too large")
        try:
            with np.load(io.BytesIO(self._read_exact(size, deadline)), allow_pickle=False) as archive:
                arrays = {k: archive[k] for k in archive.files}
            reply = json.loads(bytes(arrays.pop("meta")).decode("utf-8"))
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            raise CandidateFailure(f"malformed export reply: {exc}") from exc
        if not isinstance(reply, dict) or not reply.get("ok"):
            error = str(reply.get("error", "unknown error"))[-2000:] if isinstance(reply, dict) else "bad reply"
            raise CandidateFailure(f"tracing trace_op failed: {error}")
        try:
            aux = [(tuple(int(d) for d in shape), str(np.dtype(dtype))) for shape, dtype in reply["aux"]]
            blobs = {name: bytes(arrays[name].astype(np.uint8)) for name in ("init", "observe", "targets")}
        except (KeyError, TypeError, ValueError) as exc:
            raise CandidateFailure(f"malformed export reply: {exc}") from exc
        return aux, blobs

    def close(self) -> None:
        """Stop the worker and every process of the sandbox user."""
        try:
            self.writer.close()
        except OSError:
            pass
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        self.process.wait(timeout=30)
        os.close(self.reader)
        kill_user(self.user)


def run_unit_tests(*, app: Path, library: Path, scratch: Path, user: str | None, python: Path,
                   seconds: float) -> tuple[int, int, int, str]:
    """Run ``pytest trace_op`` in a sandbox-owned copy of ``/app``.

    Returns:
        ``(exit_code, passed, failed_or_errors, tail_of_output)``; exit code −9
        on a time-out.
    """
    work = private_dir(scratch, user)
    copy_tree(app, work / "app", skip={".git", "__pycache__", ".pytest_cache", ".venv", "credit_lab"})
    if user is not None:
        ids = _ids(user)
        for path in [work, *work.rglob("*")]:
            os.chown(path, *ids, follow_symlinks=False)
    report = work / "junit.xml"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(work), "TMPDIR": str(work),
           "PYTHONPATH": f"{library}:{work / 'app'}", **THREAD_ENV}
    ids = _ids(user)
    try:
        done = subprocess.run([str(python), "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                               f"--junitxml={report}", "trace_op"], cwd=work / "app", env=env,
                              capture_output=True, text=True, timeout=seconds, start_new_session=True,
                              user=ids[0] if ids else None, group=ids[1] if ids else None,
                              extra_groups=[] if ids else None)
        code, tail = done.returncode, (done.stdout + done.stderr)[-3000:]
    except subprocess.TimeoutExpired:
        code, tail = -9, "time-out"
    finally:
        kill_user(user)
    passed = failed = 0
    if report.is_file() and not report.is_symlink() and report.stat().st_size < 8 << 20:
        try:
            for suite in ElementTree.parse(report).getroot().iter("testsuite"):
                tests = int(suite.get("tests", 0))
                bad = int(suite.get("failures", 0)) + int(suite.get("errors", 0))
                passed += tests - bad - int(suite.get("skipped", 0))
                failed += bad
        except (ElementTree.ParseError, ValueError):
            pass
    return code, passed, failed, tail

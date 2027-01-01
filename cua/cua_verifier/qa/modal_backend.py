"""Modal Sandbox backend for remote x86_64 execution of task-verify check."""

from __future__ import annotations

import asyncio
import gzip
import io
import os
import subprocess
import sys
import tarfile
import threading
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Any

from cua_verifier.qa.desktop import DISPLAY, DesktopExec, PythonExec

MODAL_PREFIX = "modal:"
DEFAULT_MODAL_APP = "task-verify-qa"
_SKIP_TAR_PARTS = {"__pycache__", ".git", ".pytest_cache", ".ruff_cache", "experiment"}
_GZIP_LOCKS_GUARD = threading.Lock()
_GZIP_LOCKS: dict[Path, threading.Lock] = {}
# Dedicated I/O pool so high --concurrency (20-32 Modal sandboxes) never starves behind
# Python's default asyncio.to_thread executor (which caps at cpu_count + 4 on laptops).
_MODAL_EXECUTOR = ThreadPoolExecutor(max_workers=128, thread_name_prefix="modal-io")


async def _run_modal_io[T](fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_MODAL_EXECUTOR, partial(fn, *args, **kwargs))


def is_modal_image(image: str | None) -> bool:
    """Return True when ``image`` is a resolved Modal image reference."""
    return bool(image and image.startswith(MODAL_PREFIX))


def _import_modal() -> Any:
    try:
        import modal  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ValueError(
            "Modal backend requires the modal package "
            "(install with `pip install 'cua-verifier[modal]'` and run `modal setup`)."
        ) from exc
    return modal


def _modal_app(modal: Any) -> Any:
    app_name = os.environ.get("TASK_QA_MODAL_APP", "").strip() or DEFAULT_MODAL_APP
    env_name = os.environ.get("MODAL_ENVIRONMENT", "").strip() or None
    try:
        return modal.App.lookup(
            app_name,
            create_if_missing=True,
            environment_name=env_name,
        )
    except Exception as exc:
        hint = (
            " Set MODAL_ENVIRONMENT=<env> if your Modal profile lacks access to the default environment."
            if not env_name
            else ""
        )
        raise ValueError(
            f"Modal App.lookup({app_name!r}) failed: {exc}.{hint}"
        ) from exc


def ensure_modal_image(
    image_spec: str | None,
    *,
    task: Path | None = None,
) -> str:
    """Build or resolve a Modal image (Dockerfile, registry image, or modal:<id>) and return ``modal:<id>``."""
    if is_modal_image(image_spec):
        return str(image_spec)
    modal = _import_modal()
    app = _modal_app(modal)

    dockerfile: Path | None = None
    if image_spec:
        candidate = Path(image_spec)
        if candidate.is_file():
            dockerfile = candidate.resolve()
        elif candidate.is_dir() and (candidate / "Dockerfile").is_file():
            dockerfile = (candidate / "Dockerfile").resolve()
    elif task is not None and (task / "tests/Dockerfile").is_file():
        dockerfile = (task / "tests/Dockerfile").resolve()

    if dockerfile is not None:
        print(
            f"Building/resolving Modal image from {dockerfile} ...",
            file=sys.stderr,
        )
        img = modal.Image.from_dockerfile(dockerfile, context_dir=dockerfile.parent)
    elif image_spec:
        print(f"Resolving Modal image from registry {image_spec} ...", file=sys.stderr)
        img = modal.Image.from_registry(image_spec)
    else:
        img = modal.Image.debian_slim(python_version="3.13")

    try:
        img.build(app)
    except Exception as exc:
        raise ValueError(f"Modal image build failed: {exc}") from exc
    if not img.object_id:
        raise ValueError("Modal image build succeeded without an object_id.")
    return f"{MODAL_PREFIX}{img.object_id}"


def _tar_task_bytes(task: Path) -> bytes:
    """Pack regular task files (excluding caches and experiment outputs) into a gzip tar buffer."""
    buf = io.BytesIO()
    resolved = task.resolve()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=1) as archive:
        for path in sorted(resolved.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(resolved)
            if any(part in _SKIP_TAR_PARTS for part in rel.parts):
                continue
            archive.add(path, rel.as_posix(), recursive=False)
    return buf.getvalue()


def _read_bounded(stream: Any, limit: int) -> bytes:
    """Read a Modal byte stream while capping host memory at ``limit`` bytes."""
    buf = bytearray()
    for chunk in stream:
        remaining = limit - len(buf)
        if remaining > 0:
            buf.extend(chunk[:remaining])
    return bytes(buf)


def _cached_gzip_archive(archive_path: Path) -> Path:
    """Compress ``archive_path`` once on disk into a sibling .gz file for shared chunked streaming."""
    resolved = archive_path.resolve()
    gz_path = resolved.with_name(resolved.name + ".gz")
    with _GZIP_LOCKS_GUARD:
        lock = _GZIP_LOCKS.setdefault(resolved, threading.Lock())
    with lock:
        if (
            gz_path.is_file()
            and gz_path.stat().st_mtime_ns >= resolved.stat().st_mtime_ns
        ):
            return gz_path
        tmp_path = gz_path.with_name(f".{gz_path.name}.{os.getpid()}.tmp")
        try:
            with (
                resolved.open("rb") as src,
                gzip.open(tmp_path, "wb", compresslevel=1) as dst,
            ):
                while chunk := src.read(512 * 1024):
                    dst.write(chunk)
            tmp_path.replace(gz_path)
        finally:
            tmp_path.unlink(missing_ok=True)
        return gz_path


def _stream_tar_into_sandbox(
    sb: Any,
    source: Path | bytes,
    dest_dir: str,
    *,
    read_only: bool = False,
    wipe: bool = False,
) -> None:
    """Stream a gzip tar archive (path or bytes) into a Modal sandbox in 512 KiB chunks."""
    prefix = f'rm -rf "{dest_dir}" && ' if wipe else ""
    setup = f'{prefix}mkdir -p "{dest_dir}" && tar -xzf - -C "{dest_dir}"'
    if read_only:
        setup += f' && chmod -R a-w "{dest_dir}"'
    try:
        proc = sb.exec("/bin/sh", "-c", setup, text=False)
        with (
            source.open("rb") if isinstance(source, Path) else io.BytesIO(source)
        ) as src:
            while chunk := src.read(512 * 1024):
                proc.stdin.write(chunk)
                proc.stdin.drain()
        proc.stdin.write_eof()
        proc.stdin.drain()
        stderr = _read_bounded(proc.stderr, 1024)
        rc = proc.wait()
    except OSError:
        raise
    except Exception as exc:
        raise OSError(f"Failed to stage files into Modal sandbox: {exc}") from exc
    if rc != 0:
        raise OSError(
            f"Failed to stage files into Modal sandbox ({rc}): {stderr.decode(errors='replace')[:400]}"
        )


def _create_sandbox(
    modal: Any,
    image_id: str,
    *,
    env: dict[str, str],
    cpu: float,
    memory: int,
    timeout: int = 15000,
) -> Any:
    try:
        app = _modal_app(modal)
        img = modal.Image.from_id(image_id)
        return modal.Sandbox.create(
            "sleep",
            "15000",
            app=app,
            image=img,
            env=env,
            cpu=cpu,
            memory=(memory, memory),
            block_network=True,
            timeout=timeout,
        )
    except OSError:
        raise
    except Exception as exc:
        raise OSError(f"Modal Sandbox.create failed: {exc}") from exc


def _terminate_sandbox(sb: Any) -> None:
    try:
        sb.terminate()
    except Exception as exc:  # noqa: BLE001
        print(f"Warning: failed to terminate Modal sandbox: {exc}", file=sys.stderr)


async def _start_sandbox_cancellable(
    start_fn: Callable[[threading.Event], Any],
) -> Any:
    """Run ``start_fn(cancelled)`` in a worker thread, terminating any sandbox if cancelled."""
    cancelled = threading.Event()
    lock = threading.Lock()
    created: list[Any] = []

    def _guarded() -> Any:
        sb = start_fn(cancelled)
        if sb is None:
            return None
        with lock:
            if cancelled.is_set():
                late_sb = sb
            else:
                created.append(sb)
                late_sb = None
        if late_sb is not None:
            _terminate_sandbox(late_sb)
            return None
        return sb

    try:
        sb = await _run_modal_io(_guarded)
    except BaseException:
        with lock:
            cancelled.set()
            to_close = created.pop() if created else None
        if to_close is not None:
            await _run_modal_io(_terminate_sandbox, to_close)
        raise
    if sb is None:
        raise asyncio.CancelledError
    return sb


def _exec_sync_merged(
    sb: Any, command: str, *, workdir: str, timeout_s: int, limit: int
) -> tuple[int, bytes]:
    try:
        proc = sb.exec(
            "/bin/bash",
            "-c",
            f'exec timeout {timeout_s} bash -c "$1" 2>&1',
            "_",
            command,
            workdir=workdir,
            timeout=timeout_s + 10,
            text=False,
        )
        out = _read_bounded(proc.stdout, limit)
        rc = proc.wait()
        return rc, out
    except OSError:
        raise
    except Exception as exc:
        raise OSError(f"Modal sandbox exec failed: {exc}") from exc


def _exec_sync_python(
    sb: Any,
    code: str,
    *,
    probe_dir: str,
    timeout_s: int,
    limit: int,
) -> tuple[int, str, str]:
    shell_cmd = (
        'mkdir -p "$1" && cd "$1" && '
        "if command -v timeout >/dev/null 2>&1; then "
        '  exec timeout "$2" python3 -B -; '
        "else "
        "  exec python3 -B -; "
        "fi"
    )
    try:
        proc = sb.exec(
            "/bin/sh",
            "-c",
            shell_cmd,
            "_",
            probe_dir,
            str(timeout_s),
            env={"HOME": probe_dir, "TMPDIR": probe_dir},
            timeout=timeout_s + 10,
            text=False,
        )
        proc.stdin.write(code.encode("utf-8"))
        proc.stdin.write_eof()
        proc.stdin.drain()
        out_bytes = _read_bounded(proc.stdout, limit)
        err_bytes = _read_bounded(proc.stderr, limit)
        rc = proc.wait()
    except OSError:
        raise
    except Exception as exc:
        raise OSError(f"Modal python probe exec failed: {exc}") from exc
    stdout = out_bytes.decode(errors="replace")
    stderr = err_bytes.decode(errors="replace")
    if rc == 124:
        stderr = f"{stderr}\n[timed out after {timeout_s}s]".strip()
    return rc, stdout, stderr


_TASK_FINGERPRINT_PY = (
    "import hashlib, os, pathlib, stat\n"
    "h = hashlib.sha256()\n"
    "root = pathlib.Path('/task')\n"
    "h.update(('ROOT:' + oct(stat.S_IMODE(root.lstat().st_mode)) + '\\n').encode())\n"
    "for dirpath, dirnames, filenames in os.walk(root):\n"
    "    dirnames.sort()\n"
    "    filenames.sort()\n"
    "    for name in dirnames:\n"
    "        p = pathlib.Path(dirpath) / name\n"
    "        mode = oct(stat.S_IMODE(p.lstat().st_mode))\n"
    "        h.update(('D:' + p.relative_to(root).as_posix() + ':' + mode + '\\n').encode())\n"
    "    for name in filenames:\n"
    "        p = pathlib.Path(dirpath) / name\n"
    "        rel = p.relative_to(root).as_posix()\n"
    "        mode = oct(stat.S_IMODE(p.lstat().st_mode))\n"
    "        if p.is_symlink():\n"
    "            h.update(('L:' + rel + ':' + mode + '->' + os.readlink(p) + '\\n').encode())\n"
    "        else:\n"
    "            fh = hashlib.sha256(p.read_bytes()).hexdigest()\n"
    "            h.update(('F:' + rel + ':' + mode + ':' + fh + '\\n').encode())\n"
    "print(h.hexdigest())\n"
)


def _task_tree_fingerprint(sb: Any) -> str:
    """Return a SHA-256 fingerprint of all files and directories under /task."""
    try:
        proc = sb.exec(
            "python3",
            "-I",
            "-B",
            "-c",
            _TASK_FINGERPRINT_PY,
            env={"PYTHONPATH": ""},
            text=False,
        )
        out = _read_bounded(proc.stdout, 128).decode(errors="replace").strip()
        rc = proc.wait()
        return out if rc == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def _try_bind_ro(sb: Any, path: str) -> bool:
    """Attempt a kernel read-only bind mount; returns True if enforced."""
    try:
        proc = sb.exec(
            "/bin/sh",
            "-c",
            f'mount --bind "{path}" "{path}" && mount -o remount,ro,bind "{path}"',
            text=False,
        )
        return proc.wait() == 0
    except Exception:  # noqa: BLE001
        return False


@asynccontextmanager
async def modal_desktop(archive_path: Path, image: str) -> AsyncIterator[DesktopExec]:
    """Run one fresh, offline Modal Sandbox with /task staged and DISPLAY=:99."""
    modal = _import_modal()
    image_id = image.removeprefix(MODAL_PREFIX)

    def _start(cancelled: threading.Event) -> Any:
        if cancelled.is_set():
            return None
        sb = _create_sandbox(
            modal,
            image_id,
            env={"DISPLAY": DISPLAY},
            cpu=4.0,
            memory=6144,
        )
        try:
            if cancelled.is_set():
                _terminate_sandbox(sb)
                return None
            _stream_tar_into_sandbox(
                sb,
                _cached_gzip_archive(archive_path),
                "/task",
            )
            if cancelled.is_set():
                _terminate_sandbox(sb)
                return None
        except BaseException:
            _terminate_sandbox(sb)
            raise
        return sb

    sb = await _start_sandbox_cancellable(_start)
    try:

        async def execute(command: str, limit: int = 12000) -> tuple[int, bytes]:
            if "\x00" in command:
                return 2, b"Command cannot contain NUL bytes.\n"
            try:
                async with asyncio.timeout(75):
                    return await _run_modal_io(
                        _exec_sync_merged,
                        sb,
                        command,
                        workdir="/task",
                        timeout_s=60,
                        limit=limit,
                    )
            except TimeoutError:
                return 124, b"[command timed out after 60s]\n"

        yield execute
    finally:
        await _run_modal_io(_terminate_sandbox, sb)


@asynccontextmanager
async def modal_python_sandbox(task: Path, image: str) -> AsyncIterator[PythonExec]:
    """Run one offline Modal Sandbox with read-only /task and writable /work."""
    modal = _import_modal()
    image_id = image.removeprefix(MODAL_PREFIX)
    task_tar = await _run_modal_io(_tar_task_bytes, task)
    state: dict[str, Any] = {"kernel_ro": False, "fingerprint": ""}

    def _start(cancelled: threading.Event) -> Any:
        if cancelled.is_set():
            return None
        sb = _create_sandbox(
            modal,
            image_id,
            env={
                "PYTHONPATH": "/task/tests:/task",
                "TASK_DIR": "/task",
                "PYTHONDONTWRITEBYTECODE": "1",
                "HOME": "/work",
                "TMPDIR": "/work",
            },
            cpu=2.0,
            memory=4096,
        )
        try:
            if cancelled.is_set():
                _terminate_sandbox(sb)
                return None
            _stream_tar_into_sandbox(sb, task_tar, "/task", read_only=True)
            try:
                mk = sb.exec("/bin/sh", "-c", "mkdir -p /work && chmod 1777 /work")
                mk_rc = mk.wait()
            except Exception as exc:
                raise OSError(
                    f"Failed to prepare /work in Modal sandbox: {exc}"
                ) from exc
            if mk_rc != 0:
                raise OSError(
                    f"Failed to prepare /work in Modal sandbox (exit {mk_rc})"
                )
            state["kernel_ro"] = _try_bind_ro(sb, "/task")
            if not state["kernel_ro"]:
                state["fingerprint"] = _task_tree_fingerprint(sb)
            if cancelled.is_set():
                _terminate_sandbox(sb)
                return None
        except BaseException:
            _terminate_sandbox(sb)
            raise
        return sb

    sb = await _start_sandbox_cancellable(_start)
    probe_lock = threading.Lock()
    try:

        def _exec_verified_probe(
            code: str,
            *,
            probe_dir: str,
            timeout_s: int,
            limit: int,
            abort_ev: threading.Event,
        ) -> tuple[int, str, str]:
            with probe_lock:
                if abort_ev.is_set():
                    return 124, "", f"[timed out after {timeout_s}s]"
                if not state["kernel_ro"] and (
                    not state["fingerprint"]
                    or _task_tree_fingerprint(sb) != state["fingerprint"]
                ):
                    if abort_ev.is_set():
                        return 124, "", f"[timed out after {timeout_s}s]"
                    _stream_tar_into_sandbox(
                        sb, task_tar, "/task", read_only=True, wipe=True
                    )
                    state["fingerprint"] = _task_tree_fingerprint(sb)
                if abort_ev.is_set():
                    return 124, "", f"[timed out after {timeout_s}s]"
                return _exec_sync_python(
                    sb, code, probe_dir=probe_dir, timeout_s=timeout_s, limit=limit
                )

        async def exec_python(
            code: str,
            *,
            probe_id: int,
            timeout_s: int = 20,
            limit: int = 12_000,
        ) -> tuple[int, str, str]:
            probe_dir = f"/work/probe-{probe_id}"
            abort_ev = threading.Event()
            try:
                async with asyncio.timeout(timeout_s + 15):
                    return await _run_modal_io(
                        _exec_verified_probe,
                        code,
                        probe_dir=probe_dir,
                        timeout_s=timeout_s,
                        limit=limit,
                        abort_ev=abort_ev,
                    )
            except TimeoutError:
                abort_ev.set()
                return 124, "", f"[timed out after {timeout_s}s]"
            except BaseException:
                abort_ev.set()
                raise

        yield exec_python
    finally:
        await _run_modal_io(_terminate_sandbox, sb)


def _tar_pytest_site_bytes() -> bytes:
    """Pack pure-Python pytest packages from the host venv into a tar buffer."""
    import importlib.metadata as importlib_metadata

    from cua_verifier.qa.desktop import _PYTEST_PACKAGES

    buf = io.BytesIO()
    seen: set[str] = set()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=1) as archive:
        for pkg in _PYTEST_PACKAGES:
            try:
                dist = importlib_metadata.distribution(pkg)
            except importlib_metadata.PackageNotFoundError:
                continue
            for rel in dist.files or ():
                top = rel.parts[0]
                if top == ".." or top in seen:
                    continue
                src = dist.locate_file(top).resolve()
                if src.exists():
                    seen.add(top)
                    archive.add(
                        src,
                        top,
                        filter=lambda ti: (
                            None if "__pycache__" in Path(ti.name).parts else ti
                        ),
                    )
    return buf.getvalue()


def modal_run_isolated_pytest(
    task: Path,
    test_files: list[Path],
    *,
    image: str,
    timeout_s: int = 120,
) -> subprocess.CompletedProcess[str]:
    """Run bundled pytest inside an offline Modal Sandbox."""
    modal = _import_modal()
    image_id = image.removeprefix(MODAL_PREFIX)
    resolved_task = task.resolve()
    container_tests = [
        "/task/" + p.resolve().relative_to(resolved_task).as_posix() for p in test_files
    ]
    sb = _create_sandbox(
        modal,
        image_id,
        env={
            "PYTHONPATH": "/task/tests:/task",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": "/tmp",
            "TMPDIR": "/tmp",
        },
        cpu=2.0,
        memory=4096,
        timeout=max(600, timeout_s + 300),
    )
    try:
        _stream_tar_into_sandbox(sb, _tar_task_bytes(task), "/task", read_only=True)
        _try_bind_ro(sb, "/task")
        pytest_tar = _tar_pytest_site_bytes()
        if pytest_tar:
            _stream_tar_into_sandbox(sb, pytest_tar, "/opt/pytest-site", read_only=True)
            _try_bind_ro(sb, "/opt/pytest-site")
        runner_script = (
            'if python3 -B -c "import pytest" 2>/dev/null; then '
            '  exec python3 -B -m pytest "$@"; '
            "elif [ -d /opt/pytest-site ]; then "
            '  PYTHONPATH="${PYTHONPATH:+$PYTHONPATH:}/opt/pytest-site" exec python3 -B -m pytest "$@"; '
            "else "
            "  echo \"ModuleNotFoundError: No module named 'pytest'\" >&2; exit 1; "
            "fi"
        )
        try:
            proc = sb.exec(
                "/bin/sh",
                "-c",
                runner_script,
                "_",
                "-q",
                "--tb=short",
                "-o",
                "cache_dir=/tmp/pytest_cache",
                *container_tests,
                workdir="/task",
                timeout=timeout_s,
                text=False,
            )
            stdout = _read_bounded(proc.stdout, 512 * 1024).decode(errors="replace")
            stderr = _read_bounded(proc.stderr, 512 * 1024).decode(errors="replace")
            rc = proc.wait()
        except OSError:
            raise
        except Exception as exc:
            raise OSError(f"Modal pytest exec failed: {exc}") from exc
        return subprocess.CompletedProcess(
            args=["modal", "pytest", *container_tests],
            returncode=rc,
            stdout=stdout,
            stderr=stderr,
        )
    finally:
        _terminate_sandbox(sb)

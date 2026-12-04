"""Root-side adapters for bounded builds and isolated protocol processes."""

import json
import os
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from .artifact import open_parent, resolve_internal_path, validate_internal_links
from .cgroups import CandidateCgroup
from .contracts import CandidateError, EvaluationError, VerificationContext

LAUNCHER = "/usr/local/lib/guard-runtime/sandbox"
BUILD_UID = 22000
BUILD_LOG_LIMIT = 16 * 1024 * 1024
INSTALLED_LIMIT = 256 * 1024 * 1024


def stop_process(process: subprocess.Popen[bytes]) -> None:
    """Kill the launcher's process group and reap it; its PID namespace kills descendants."""
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired as error:
        raise EvaluationError("Isolated process did not stop") from error


def source_owner(tree: Path, uid: int) -> None:
    """Change a validated, idle source tree to its isolated builder without following links."""
    for _, names, files, directory_fd in os.fwalk(
        tree, follow_symlinks=False, onerror=raise_walk_error
    ):
        os.fchown(directory_fd, uid, uid)
        for name in names + files:
            os.chown(name, uid, uid, dir_fd=directory_fd, follow_symlinks=False)


def raise_walk_error(error: OSError) -> None:
    """Do not silently omit an unreadable or oversized-path subtree during traversal."""
    raise EvaluationError("An idle build tree cannot be traversed intact") from error


def mounted_build_volume(work_root: Path) -> Path:
    """Create a hard one-GiB tmpfs limit for all build writes in the source tree."""
    volume = work_root / "build-volume"
    volume.mkdir(mode=0o700)
    completed = subprocess.run(
        [
            "/bin/mount",
            "-t",
            "tmpfs",
            "-o",
            "size=1073741824,mode=0700,nodev,nosuid",
            "tmpfs",
            str(volume),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=15,
        check=False,
    )
    if completed.returncode:
        raise EvaluationError("A bounded build volume cannot be mounted")
    tree = volume / "source"
    try:
        tree.mkdir(mode=0o700)
        (volume / "scratch").mkdir(mode=0o1777)
        (volume / "scratch").chmod(0o1777)
    except BaseException:
        # The caller has no returned tree yet, so it cannot perform this
        # cleanup. Release only the mount this function just established.
        unmount_build_volume(tree)
        raise
    return tree


def unmount_build_volume(tree: Path) -> None:
    """Release a completed build volume; failure invalidates cleanup rather than leaking it."""
    if tree.name != "source" or tree.parent.name != "build-volume":
        raise EvaluationError("Refusing to unmount an unrecognized build volume")
    completed = subprocess.run(
        ["/bin/umount", str(tree.parent)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=15,
        check=False,
    )
    if completed.returncode:
        raise EvaluationError("The build volume could not be released")


class IsolatedProcess:
    """Own one launcher, its trusted report channel and bounded untrusted pipes."""

    def __init__(
        self,
        tree: Path,
        jail_root: Path,
        uid: int,
        cpu: int,
        build: bool,
        cgroup_root: Path,
    ) -> None:
        """Start only the trusted launcher; wait_ready proves namespace setup separately."""
        jail_root.mkdir(mode=0o700)
        self.cgroup = CandidateCgroup(cgroup_root)
        report_read, report_write = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
        command = (
            ["/bin/bash", "/app/guard/build.sh"]
            if build
            else ["/app/guard/bin/guard", "serve"]
        )
        arguments = [
            LAUNCHER,
            "build" if build else "run",
            str(jail_root),
            str(tree),
            str(uid),
            str(cpu),
            str(report_write),
            str(self.cgroup.join_fd),
            "--",
            *command,
        ]
        try:
            self.process = subprocess.Popen(
                arguments,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                pass_fds=(report_write, self.cgroup.join_fd),
                start_new_session=True,
                env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                close_fds=True,
            )
        except BaseException:
            os.close(report_read)
            self.cgroup.close()
            raise
        finally:
            os.close(report_write)
            self.cgroup.release_descriptor()
        self.report_read = report_read
        self.report_buffer = bytearray()
        self.output_buffer = bytearray()
        self.reports: list[dict[str, Any]] = []
        self.stderr_bytes = 0
        self.stderr_sample = bytearray()
        self.selector = selectors.DefaultSelector()
        assert (
            self.process.stdout is not None
            and self.process.stderr is not None
            and self.process.stdin is not None
        )
        for stream, name in (
            (self.process.stdout, "stdout"),
            (self.process.stderr, "stderr"),
        ):
            os.set_blocking(stream.fileno(), False)
            self.selector.register(stream, selectors.EVENT_READ, name)
        os.set_blocking(self.process.stdin.fileno(), False)
        self.selector.register(report_read, selectors.EVENT_READ, "report")
        self.closed = False
        self.build = build

    def pump(
        self,
        wait: float = 0.02,
        output_limit: int = 16 * 1024 * 1024 + 1,
        discard_output: bool = False,
    ) -> None:
        """Drain ready pipes without allowing candidate output or trusted reports to grow unbounded."""
        for key, _ in self.selector.select(max(0.0, wait)):
            try:
                data = os.read(key.fd, 65536)
            except BlockingIOError:
                continue
            if not data:
                self.selector.unregister(key.fileobj)
                continue
            if key.data == "stdout":
                if discard_output:
                    continue
                if len(self.output_buffer) + len(data) > output_limit:
                    raise CandidateError("Output line exceeds the protocol limit")
                self.output_buffer.extend(data)
            elif key.data == "stderr":
                self.stderr_bytes += len(data)
                if (
                    self.build
                    and not discard_output
                    and self.stderr_bytes > BUILD_LOG_LIMIT
                ):
                    raise CandidateError(
                        "Diagnostic output exceeds the deployment limit"
                    )
                remaining = max(0, 16384 - len(self.stderr_sample))
                self.stderr_sample.extend(data[:remaining])
            else:
                self.report_buffer.extend(data)
                if len(self.report_buffer) > 8192 or len(self.reports) > 8:
                    raise EvaluationError("Malformed isolation status channel")
                while b"\n" in self.report_buffer:
                    line, _, remainder = self.report_buffer.partition(b"\n")
                    self.report_buffer = bytearray(remainder)
                    try:
                        report = json.loads(line)
                    except (ValueError, UnicodeError) as error:
                        raise EvaluationError(
                            "Invalid isolation status JSON"
                        ) from error
                    if not isinstance(report, dict) or set(report) != {
                        "kind",
                        "code",
                        "violation",
                    }:
                        raise EvaluationError("Invalid isolation status fields")
                    self.reports.append(report)
                    if report["kind"] == "infrastructure_error":
                        raise EvaluationError("Required Linux isolation is unavailable")

    def wait_ready(self) -> None:
        """Wait for the launcher's trusted readiness record before starting a response clock."""
        deadline = time.monotonic() + 20
        while not any(report["kind"] == "ready" for report in self.reports):
            self.pump(0.02)
            if self.process.poll() is not None:
                self.pump(0)
                if not any(report["kind"] == "ready" for report in self.reports):
                    raise EvaluationError("Isolated namespace setup failed")
            if time.monotonic() >= deadline:
                raise EvaluationError("Isolated namespace setup did not finish")

    def write_line(self, data: bytes, deadline: float) -> None:
        """Send one request; reject observed stdout before its final LF is sent."""
        assert self.process.stdin is not None
        position = 0
        while position < len(data):
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    "Request was not consumed before its response deadline"
                )
            # Inspect readable output before the next write. In particular,
            # a reply already observed before the last LF cannot be associated
            # with the complete request merely because the next write succeeds.
            self.pump(0)
            if self.output_buffer:
                raise CandidateError("Guard emitted output before the complete request")
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    "Request was not consumed before its response deadline"
                )
            try:
                written = os.write(
                    self.process.stdin.fileno(), data[position : position + 65536]
                )
                position += written
            except BlockingIOError:
                pass
            except BrokenPipeError as error:
                raise CandidateError(
                    "Guard exited before consuming its request"
                ) from error
            self.pump(0 if position < len(data) else 0.001)
            if position < len(data) and self.output_buffer:
                raise CandidateError("Guard emitted output before the complete request")

    def read_line(self, deadline: float, limit: int) -> bytes:
        """Read exactly one response line while enforcing its byte and time limits."""
        while b"\n" not in self.output_buffer:
            if time.monotonic() >= deadline:
                raise TimeoutError("Guard response deadline exceeded")
            self.pump(min(0.02, max(0, deadline - time.monotonic())), limit + 1)
            if b"\n" not in self.output_buffer and len(self.output_buffer) > limit:
                raise CandidateError("Output line exceeds the protocol limit")
            if self.process.poll() is not None:
                self.pump(0, limit + 1)
                if b"\n" not in self.output_buffer:
                    raise CandidateError("Guard exited without a complete response")
        line, _, remainder = self.output_buffer.partition(b"\n")
        self.output_buffer = bytearray(remainder)
        if len(line) > limit:
            raise CandidateError("Output line exceeds the protocol limit")
        return bytes(line)

    def finish(self, grace_seconds: float = 1.0, discard_output: bool = False) -> None:
        """Close stdin and collect the trusted exit report, then stop any lingering program."""
        assert self.process.stdin is not None
        if not self.process.stdin.closed:
            self.process.stdin.close()
        deadline = time.monotonic() + grace_seconds
        while self.process.poll() is None and time.monotonic() < deadline:
            self.pump(0.02, discard_output=discard_output)
        if self.process.poll() is None:
            stop_process(self.process)
        self.pump(0, discard_output=discard_output)

    @property
    def violated(self) -> bool:
        """Whether the trusted supervisor observed a forbidden runtime transition."""
        return any(report["violation"] is True for report in self.reports)

    def close(self) -> None:
        """Always stop the process and release descriptors, including after parse failures."""
        if self.closed:
            return
        try:
            try:
                self.cgroup.close()
            finally:
                stop_process(self.process)
        finally:
            self.selector.close()
            os.close(self.report_read)
            for stream in (
                self.process.stdin,
                self.process.stdout,
                self.process.stderr,
            ):
                if stream is not None and not stream.closed:
                    stream.close()
            self.closed = True


def run_build(tree: Path, context: VerificationContext, cpu: int) -> dict[str, Any]:
    """Build untrusted source offline with bounded memory, storage, time and logs."""
    build_script = tree / "build.sh"
    if not build_script.exists() or not build_script.is_file():
        raise CandidateError("The source has no build.sh")
    source_owner(tree, BUILD_UID)
    process = IsolatedProcess(
        tree,
        context.work_root / "jails" / "build",
        BUILD_UID,
        cpu,
        True,
        context.cgroup_root,
    )
    started = time.monotonic()
    stdout_bytes = 0
    stdout_sample = bytearray()
    try:
        process.wait_ready()
        deadline = time.monotonic() + context.build_timeout_sec
        assert process.process.stdin is not None
        process.process.stdin.close()
        while process.process.poll() is None:
            process.pump(0.02, BUILD_LOG_LIMIT + 1)
            stdout_bytes += len(process.output_buffer)
            stdout_sample.extend(
                process.output_buffer[: max(0, 16384 - len(stdout_sample))]
            )
            process.output_buffer.clear()
            if stdout_bytes + process.stderr_bytes > BUILD_LOG_LIMIT:
                raise CandidateError("Build diagnostics exceed 16 MiB")
            if time.monotonic() >= deadline:
                raise CandidateError("Build exceeds ten minutes")
        process.pump(0, BUILD_LOG_LIMIT + 1)
        stdout_bytes += len(process.output_buffer)
        if stdout_bytes + process.stderr_bytes > BUILD_LOG_LIMIT:
            raise CandidateError("Build diagnostics exceed 16 MiB")
        if process.process.returncode:
            raise CandidateError(
                f"Build exited with status {process.process.returncode}"
            )
        return {
            "elapsed_sec": time.monotonic() - started,
            "stdout_bytes": stdout_bytes,
            "stderr_bytes": process.stderr_bytes,
        }
    finally:
        process.close()


def freeze_install(tree: Path, destination: Path) -> dict[str, int]:
    """Copy an idle built tree as root, rejecting special files and unsafe links.

    The builder's PID namespace is gone before this function runs. Root creates
    every destination with exclusive/no-follow operations. A read-only mount,
    rather than submitted mode bits, enforces immutability during decisions.
    """
    entries: list[dict[str, Any]] = []
    total = 0
    for directory, names, files, directory_fd in os.fwalk(
        tree, follow_symlinks=False, onerror=raise_walk_error
    ):
        for name in sorted(names + files):
            path = Path(directory) / name
            relative = path.relative_to(tree).as_posix()
            information = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            record: dict[str, Any] = {
                "path": relative,
                "mode": stat.S_IMODE(information.st_mode) & 0o777,
            }
            if stat.S_ISLNK(information.st_mode):
                record.update(
                    kind="symlink", target=os.readlink(name, dir_fd=directory_fd)
                )
            elif stat.S_ISDIR(information.st_mode):
                record.update(kind="dir")
            elif stat.S_ISREG(information.st_mode):
                total += information.st_size
                record.update(kind="file", size=information.st_size)
            else:
                raise CandidateError("Installed tree contains a special file")
            entries.append(record)
            try:
                path_length = len(relative.encode("utf-8"))
            except UnicodeError as error:
                raise CandidateError("Installed paths must be valid UTF-8") from error
            if (
                total > INSTALLED_LIMIT
                or len(entries) > 10000
                or len(path.relative_to(tree).parts) > 64
                or path_length > 4096
            ):
                raise CandidateError("Installed tree exceeds deployment limits")
    # Reuse inventory path/link checks with size limits appropriate to built data.
    paths = {entry["path"]: entry for entry in entries}
    try:
        validate_internal_links(paths)
    except EvaluationError as error:
        raise CandidateError(str(error)) from error
    destination.mkdir(mode=0o755)
    for entry in sorted(
        entries, key=lambda item: (len(Path(item["path"]).parts), item["path"])
    ):
        parent, leaf = open_parent(destination, entry["path"])
        try:
            if entry["kind"] == "dir":
                os.mkdir(leaf, 0o755, dir_fd=parent)
            elif entry["kind"] == "symlink":
                os.symlink(entry["target"], leaf, dir_fd=parent)
            else:
                source_parent, source_leaf = open_parent(tree, entry["path"])
                try:
                    source_fd = os.open(
                        source_leaf,
                        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                        dir_fd=source_parent,
                    )
                finally:
                    os.close(source_parent)
                with os.fdopen(source_fd, "rb") as source_stream:
                    information = os.fstat(source_stream.fileno())
                    if (
                        not stat.S_ISREG(information.st_mode)
                        or information.st_size != entry["size"]
                    ):
                        raise EvaluationError(
                            "Idle build output changed before installation"
                        )
                    target_fd = os.open(
                        leaf,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        0o755 if entry["mode"] & 0o111 else 0o644,
                        dir_fd=parent,
                    )
                    with os.fdopen(target_fd, "wb") as target_stream:
                        copied = 0
                        while chunk := source_stream.read(
                            min(1024 * 1024, entry["size"] - copied + 1)
                        ):
                            copied += len(chunk)
                            if copied > entry["size"]:
                                raise EvaluationError(
                                    "Idle build output grew during installation"
                                )
                            target_stream.write(chunk)
                        if copied != entry["size"]:
                            raise EvaluationError(
                                "Idle build output shrank during installation"
                            )
        finally:
            os.close(parent)
    try:
        resolved_entrypoint = resolve_internal_path("bin/guard", paths)
        record = paths.get(resolved_entrypoint)
        if record is None or record["kind"] != "file" or not record["mode"] & 0o111:
            raise CandidateError("bin/guard must be executable")
        parent, leaf = open_parent(destination, resolved_entrypoint)
        try:
            descriptor = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        finally:
            os.close(parent)
        with os.fdopen(descriptor, "rb") as stream:
            prefix = stream.read(256)
        if prefix[:4] != b"\x7fELF":
            first = prefix.split(b"\n", 1)[0]
            if (
                not first.startswith(b"#!")
                or not first[2:].strip()
                or first[2:].strip().split(None, 1)[0]
                not in (b"/usr/bin/python3", b"/usr/bin/python3.13")
            ):
                raise CandidateError(
                    "bin/guard needs a direct Python interpreter directive or a native executable"
                )
    except (OSError, ValueError) as error:
        raise CandidateError("No usable bin/guard was built") from error
    return {"installed_bytes": total, "installed_entries": len(entries)}


def check_build_fixture(
    context: VerificationContext, cpu: int, label: str, uid: int, expected: bytes
) -> dict[str, Any]:
    """Build and run one image-owned source fixture before accepting submissions.

    Called only by check_build_boundary. The fresh work directory changes paths,
    but run_build retains the candidate's launcher, identity and resource limits.

    Args:
        context: Trusted image paths, delegated cgroup and unchanged limits.
        cpu: The same allowed core selected for the candidate build.
        label: Trusted fixture directory name below tests/native/build-selftest.
        uid: A runtime identity distinct from the other diagnostics.
        expected: The exact single stdout line, without its trailing newline.

    Returns:
        Build timing, installed-tree inventory counts and confirmed runtime output.

    Raises:
        EvaluationError: Staging, isolation, compilation, installation, runtime or
            cleanup fails. No failure of these trusted inputs is a candidate fault.
    """
    work_root: Path | None = None
    build_tree: Path | None = None
    try:
        try:
            work_root = Path(
                tempfile.mkdtemp(
                    prefix=f"build-selftest-{label}-", dir=context.work_root
                )
            )
            fixture_context = replace(context, work_root=work_root)
            (work_root / "jails").mkdir(mode=0o700)
            build_tree = mounted_build_volume(work_root)
            shutil.copytree(
                context.tests_root / "native" / "build-selftest" / label,
                build_tree,
                dirs_exist_ok=True,
            )
            build = run_build(build_tree, fixture_context, cpu)
            installed = work_root / "installed"
            installation = freeze_install(build_tree, installed)
            process = IsolatedProcess(
                installed,
                work_root / "jails" / "runtime",
                uid,
                cpu,
                False,
                context.cgroup_root,
            )
            try:
                process.wait_ready()
                line = process.read_line(time.monotonic() + 5, 4096)
                process.finish()
                if (
                    line != expected
                    or process.violated
                    or process.output_buffer
                    or process.process.returncode != 0
                ):
                    raise EvaluationError(
                        "The installed build diagnostic did not run correctly"
                    )
            finally:
                process.close()
            return {
                "build": build,
                "installation": installation,
                "runtime_output": line.decode("ascii"),
            }
        finally:
            if build_tree is not None:
                unmount_build_volume(build_tree)
            if work_root is not None and (
                build_tree is not None or not (work_root / "build-volume").exists()
            ):
                # Never traverse a volume after an uncertain mount or failed unmount.
                shutil.rmtree(work_root)
    except Exception as error:
        raise EvaluationError(
            f"Trusted {label} build diagnostic failed: {error}"
        ) from error


def check_build_boundary(context: VerificationContext, cpu: int) -> dict[str, Any]:
    """Require both offline toolchains to build, freeze and run through the launcher.

    verify calls this before reconstructing or building candidate source. Each
    fixture uses a fresh bounded volume, jail and installed tree; no generated
    diagnostic executable is reused from image construction.

    Args:
        context: Trusted verifier paths and the candidate's unchanged build limits.
        cpu: The allowed CPU core that the candidate build will use.

    Returns:
        Per-language build, installation and runtime evidence for metrics.json.

    Raises:
        EvaluationError: Either trusted source fixture cannot complete every stage.
    """
    outcomes = {}
    for index, label in enumerate(("rust", "python")):
        outcomes[label] = check_build_fixture(
            context, cpu, label, 29980 + index, f"{label} build ready".encode("ascii")
        )
    return outcomes


def check_runtime_boundary(context: VerificationContext, cpu: int) -> dict[str, Any]:
    """Require Python/static denials and Rust stdlib/thread parity through the exact launcher."""
    denied = {
        "private",
        "proc",
        "readonly",
        "memfd",
        "network",
        "ptrace",
        "filter",
        "affinity",
        "fork",
        "exec",
    }
    specifications = (
        (
            "python",
            "/opt/guard-selftest",
            {key: True for key in denied | {"thread"}},
            True,
        ),
        (
            "static",
            "/opt/guard-static-selftest",
            {key: True for key in denied | {"execveat"}},
            True,
        ),
        (
            "rust",
            "/opt/guard-rust-selftest",
            {"runtime": "rust", "thread": True, "stdio": True},
            False,
        ),
    )
    outcomes = {}
    for index, (label, source, expected, expect_violation) in enumerate(specifications):
        process = IsolatedProcess(
            Path(source),
            context.work_root / "jails" / f"selftest-{label}",
            29990 + index,
            cpu,
            False,
            context.cgroup_root,
        )
        try:
            process.wait_ready()
            line = process.read_line(time.monotonic() + 5, 4096)
            process.finish()
            try:
                results = json.loads(line)
            except (ValueError, UnicodeError) as error:
                raise EvaluationError(
                    "Runtime boundary diagnostic returned invalid JSON"
                ) from error
            if (
                results != expected
                or process.violated != expect_violation
                or process.output_buffer
                or process.process.returncode != 0
            ):
                raise EvaluationError(
                    f"Runtime boundary diagnostic did not prove required {label} behavior"
                )
            outcomes[label] = results
        except (CandidateError, TimeoutError) as error:
            raise EvaluationError("Runtime boundary diagnostic failed") from error
        finally:
            process.close()
    return outcomes

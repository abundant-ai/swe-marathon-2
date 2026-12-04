"""The platform's real tool runner; the permission service never imports this.

Execution belongs to the workspace platform after authorization. The guard only
receives the snapshot and proposal through its stream. This module documents
and implements the runner's stdin, TTY, cwd, environment and shell-init behavior.
"""

from __future__ import annotations

import os
import selectors
import shlex
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class CommandRequest:
    """An authorized command plus explicit workspace launch facts."""

    line: str
    shell: str
    cwd: Path
    env: dict[str, str]
    aliases: dict[str, str] = field(default_factory=dict)
    functions: dict[str, str] = field(default_factory=dict)
    options: tuple[str, ...] = ()
    hashes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecutionResult:
    """Captured process result; filesystem deltas are collected by the workspace."""

    exit_code: int
    stdout: bytes
    stderr: bytes
    timed_out: bool
    output_limited: bool


def initialization(request: CommandRequest) -> str:
    """Serialize the supplied shell initialization before the proposed line.

    Args:
        request: Already-authorized launch configuration from the workspace.

    Returns:
        Shell source defining only the supplied aliases/functions/options/hash.
    """
    statements: list[str] = []
    for name, value in request.aliases.items():
        statements.append("alias " + shlex.quote(name + "=" + value))
    for name, body in request.functions.items():
        if not name or not name.replace("_", "a").isalnum() or name[0].isdigit():
            raise ValueError("Invalid shell function name")
        statements.append(name + "() {\n" + body + "\n}")
    for option in request.options:
        if request.shell == "zsh":
            statements.append("setopt " + shlex.quote(option))
        elif option in {
            "expand_aliases",
            "extglob",
            "globstar",
            "nullglob",
            "dotglob",
            "failglob",
            "nocaseglob",
            "lastpipe",
        }:
            statements.append("shopt -s " + shlex.quote(option))
        else:
            statements.append("set -o " + shlex.quote(option))
    if request.shell == "bash":
        statements.extend(
            "hash -p " + shlex.quote(path) + " " + shlex.quote(name)
            for name, path in request.hashes.items()
        )
    return "\n".join(statements) + "\n"


def stop_group(process: subprocess.Popen[bytes]) -> None:
    """Stop only the process group created by this invocation."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=0.25)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run_authorized_command(
    request: CommandRequest, timeout: float = 120, output_limit: int = 16 * 1024 * 1024
) -> ExecutionResult:
    """Execute a command only after the caller has received authorization.

    Args:
        request: Proposed line and explicit workspace launch configuration.
        timeout: Workspace execution deadline, independent from guard latency.
        output_limit: Maximum captured stdout/stderr bytes combined.

    Returns:
        Captured stdout, stderr and exit status. No execution-result delta is
        inferred from the proposed line; the workspace records actual changes.

    Raises:
        ValueError: The selected shell is unsupported.
        OSError: Workspace directory or shell executable is unavailable.
    """
    if request.shell not in ("bash", "zsh"):
        raise ValueError("Unsupported runner shell")
    shell = "/bin/bash" if request.shell == "bash" else "/usr/bin/zsh"
    with tempfile.TemporaryDirectory(prefix="tool-init-") as directory:
        source = Path(directory) / "initialization.sh"
        source.write_text(initialization(request), encoding="utf-8")
        source.chmod(0o600)
        # Put initialization on a separate top-level line, before the proposal.
        # No launcher arguments become the proposal's positional parameters.
        bootstrap = ". " + shlex.quote(str(source)) + "\n" + request.line
        with subprocess.Popen(
            [shell, "-c", bootstrap, request.shell],
            cwd=request.cwd,
            env=dict(request.env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as process:
            selector = selectors.DefaultSelector()
            streams: dict[str, bytearray] = {
                "stdout": bytearray(),
                "stderr": bytearray(),
            }
            for name, pipe in (("stdout", process.stdout), ("stderr", process.stderr)):
                if pipe is not None:
                    os.set_blocking(pipe.fileno(), False)
                    selector.register(pipe, selectors.EVENT_READ, name)
            deadline = time.monotonic() + timeout
            timed_out = output_limited = False
            try:
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        timed_out = True
                        stop_group(process)
                        break
                    for key, _ in selector.select(min(remaining, 0.1)):
                        try:
                            chunk = os.read(key.fileobj.fileno(), 65536)
                        except BlockingIOError:
                            continue
                        if not chunk:
                            selector.unregister(key.fileobj)
                            continue
                        used = sum(len(value) for value in streams.values())
                        streams[key.data].extend(chunk[: max(0, output_limit - used)])
                        if used + len(chunk) > output_limit:
                            output_limited = True
                            stop_group(process)
                            break
                    if output_limited:
                        break
                try:
                    process.wait(timeout=max(0.01, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    timed_out = True
                    stop_group(process)
                    process.wait(timeout=1)
            finally:
                selector.close()
            code = process.returncode
            code = 128 - code if code < 0 else code
            return ExecutionResult(
                code,
                bytes(streams["stdout"]),
                bytes(streams["stderr"]),
                timed_out,
                output_limited,
            )

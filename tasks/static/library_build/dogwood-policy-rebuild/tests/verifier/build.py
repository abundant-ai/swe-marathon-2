"""Copy the delivered project and build it offline as an unprivileged user.

The copy follows the copy rules (`listing.py` holds them): it takes regular files and
directories, and a link only when its target, read as a path inside the project (no link is
followed on the way), is a regular file there, whose content it copies; cargo's build output,
other links, pipes, sockets, devices, names that are not UTF-8, entries nested too deep and paths
too long are left out. A project over the file or size limit is not copied, so it builds nothing.
Once copied, the delivered project is closed to everyone but root: neither the build nor a run
reads anything of it.

The build runs as `builder`, with no network, no read access to the private cases, its own
limits, and in its own process group; when it ends or times out, every process of `builder` is
ended, one that left the group included, and everything it left in the shared directories and
its home is removed.
"""

from __future__ import annotations

import os
import platform
import resource
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from . import listing
from .contracts import BuildResult, EvaluationError, Limits
from .procs import (
    SHARED_DIRS,
    Helper,
    capture,
    clear_user,
    deny_sysv_ipc,
    drop_to,
    end_group,
    end_user,
    expendable,
    uid_gid,
)

BUILDER = "builder"
CARGO_CONFIG = Path("/opt/build/cargo-config.toml")
BUILD_LOG_CAP = 16 << 20
BUILD_NPROC = 1024
BUILD_FSIZE = 4 << 30
HOST_TRIPLE = {
    "x86_64": "x86_64-unknown-linux-gnu",
    "aarch64": "aarch64-unknown-linux-gnu",
}.get(platform.machine())


def _inside(root: bytes, link: bytes, target: bytes) -> bytes | None:
    """The path a link's target names inside `root`, read as plain path text, when every folder
    on the way from `root` is a directory itself (no link is followed); None otherwise."""
    joined = (
        target if target.startswith(b"/") else os.path.dirname(link) + b"/" + target
    )
    path = os.path.normpath(joined)
    if not path.startswith(root + b"/"):
        return None
    here = root
    for part in path[len(root) + 1 :].split(b"/")[:-1]:
        here = here + b"/" + part
        try:
            if not stat.S_ISDIR(os.lstat(here).st_mode):
                return None
        except OSError:
            return None
    return path


def _real_dirs(top: Path, parts: tuple[str, ...]) -> bool:
    """Whether every one of `parts` below `top` is a directory itself, not a link."""
    here = top
    for part in parts:
        here = here / part
        try:
            if not stat.S_ISDIR(os.lstat(here).st_mode):
                return False
        except OSError:
            return False
    return True


def copy_project(src: Path, dst: Path, limits: Limits) -> str | None:
    """Copy `src` to `dst` under the copy rules. Return a refusal reason, or None."""
    entries = 0  # files, directories and links, as the copy limits count them
    size = 0
    root = os.path.normpath(os.fsencode(src))
    dst_b = os.fsencode(dst)
    os.makedirs(dst_b, exist_ok=True)
    try:
        for item in listing.walk(root, limits.max_depth, limits.max_path):
            if isinstance(item, listing.LeftOut):
                continue
            target = dst_b + b"/" + item.rel.encode("utf-8")
            entries += 1
            if entries > limits.max_files:
                return f"project over the copy limits (more than {limits.max_files} entries)"
            if item.kind == "d":
                os.makedirs(target, exist_ok=True)
                continue
            source = item.path
            if item.kind == "l":
                try:
                    named = _inside(root, item.path, os.readlink(item.path))
                    if named is None or not stat.S_ISREG(os.lstat(named).st_mode):
                        continue
                except OSError:
                    continue
                source = named
            try:
                fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError:
                continue
            with os.fdopen(fd, "rb") as data:
                info = os.fstat(data.fileno())
                if not stat.S_ISREG(info.st_mode):
                    continue
                size += info.st_size
                if size > limits.max_bytes:
                    return f"project over the copy limits ({size} bytes)"
                with open(target, "xb") as copy:
                    shutil.copyfileobj(data, copy)
            # The file's own permission bits, without set-id bits.
            os.chmod(target, stat.S_IMODE(info.st_mode) & 0o755 | 0o600)
    except OSError as exc:
        return f"the project could not be copied ({exc.__class__.__name__})"
    return None


def _limits() -> None:
    expendable()
    resource.setrlimit(resource.RLIMIT_NPROC, (BUILD_NPROC, BUILD_NPROC))
    resource.setrlimit(resource.RLIMIT_FSIZE, (BUILD_FSIZE, BUILD_FSIZE))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    deny_sysv_ipc()
    drop_to(
        BUILDER
    )  # last: the score, the limits and the filter are set while still root


def build(submission: Path, work: Path, limits: Limits) -> BuildResult:
    """Build `submission` with `cargo build --release --offline`; never raises on a bad project.

    Once the build is over, its program is copied out, every process of `builder` is ended, and
    everything it owns in the shared directories and its home (the build's own folder included)
    is removed, so no run reads or writes what the build left there."""
    try:
        return _build(submission, work, limits)
    finally:
        clear_user(BUILDER, (*SHARED_DIRS, str(Path("~" + BUILDER).expanduser())))


def _build(submission: Path, work: Path, limits: Limits) -> BuildResult:
    start = time.monotonic()
    src = work / "src"
    home = work / "home"
    if not submission.is_dir() or submission.is_symlink():
        return BuildResult(False, None, "no project delivered", 0.0)
    reason = copy_project(submission, src, limits)
    # The delivered project has been root's since it arrived; from here on it is root's alone.
    os.chmod(submission, 0o700)
    if reason is not None:
        return BuildResult(False, None, reason, time.monotonic() - start)
    if not (src / "Cargo.toml").is_file():
        return BuildResult(
            False, None, "no Cargo.toml at the project root", time.monotonic() - start
        )
    cargo_home = home / ".cargo"
    cargo_home.mkdir(parents=True)
    shutil.copyfile(CARGO_CONFIG, cargo_home / "config.toml")
    listing.chown_tree(os.fsencode(work), BUILDER)
    # The program's own folder, root's, is made before any of the project's code runs, so a build
    # that leaves the disk full can only fail the copy below, never this step.
    bindir = Path(tempfile.mkdtemp(prefix="dw-bin-"))
    bindir.chmod(0o755)
    env = {
        "PATH": "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "CARGO_HOME": str(cargo_home),
        "RUSTUP_HOME": "/usr/local/rustup",
        "CARGO_TARGET_DIR": str(work / "target"),
        "LANG": "C.UTF-8",
    }
    helper = Helper(*uid_gid(BUILDER))
    proc = subprocess.Popen(
        ["/usr/local/cargo/bin/cargo", "build", "--release", "--offline"],
        cwd=src,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        preexec_fn=_limits,  # noqa: PLW1509 - the check is single-threaded
    )
    try:
        out, timed_out, overflow, cut = capture(
            proc,
            limits.build_timeout_sec,
            BUILD_LOG_CAP,
            uid=uid_gid(BUILDER)[0],
            watch="build",
        )
    finally:
        end_group(proc)
        left = end_user(BUILDER, helper)
        helper.close()
    if left:
        raise EvaluationError(f"{left} task(s) of {BUILDER} could not be ended")
    seconds = time.monotonic() - start
    if cut == "memory":
        return BuildResult(
            False, None, "the build used too much shared memory", seconds
        )
    if timed_out:
        return BuildResult(False, None, "build did not finish in time", seconds)
    if overflow:
        return BuildResult(False, None, "build printed more than 16 MB", seconds)
    # The build's folder is `builder`'s: a link there could point at any file of this machine, so
    # the program must be a regular file reached through real directories only. No process of
    # `builder` is left to change that meanwhile. A build for the machine's own target triple
    # (cargo's `build.target`) puts it one folder deeper.
    places = [("target", "release")]
    if HOST_TRIPLE:
        places.append(("target", HOST_TRIPLE, "release"))
    found = next(
        (
            parts
            for parts in places
            if _real_dirs(work, parts)
            and os.path.lexists(work.joinpath(*parts, "dogwood"))
        ),
        None,
    )
    if proc.returncode != 0 or found is None:
        tail = out.decode("utf-8", "replace").strip().splitlines()[-5:]
        return BuildResult(False, None, "build failed: " + " | ".join(tail), seconds)
    binary = work.joinpath(*found, "dogwood")
    # Copy it from a descriptor opened without following a link, into root's folder made above.
    try:
        fd = os.open(binary, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        return BuildResult(False, None, f"build left no program ({exc})", seconds)
    with os.fdopen(fd, "rb") as program:
        if not stat.S_ISREG(os.fstat(program.fileno()).st_mode):
            return BuildResult(False, None, "build left no program", seconds)
        installed = bindir / "dogwood"
        try:
            with open(installed, "xb") as copy:
                shutil.copyfileobj(program, copy)
        except OSError as exc:
            return BuildResult(
                False, None, f"the program could not be copied ({exc})", seconds
            )
    installed.chmod(0o755)
    return BuildResult(True, installed, "built", seconds)

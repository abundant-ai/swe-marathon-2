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
its home is removed. Cargo starts outside the project (`--manifest-path`), so a `.cargo`
configuration or toolchain file in the project is not read, and, except for the task's sealed
reference (verifier/seal.py), a project with code of its own that runs while it builds (a build
script or a procedural-macro crate of its own packages) is refused before it builds: such code
could produce source no scan of the project sees. Registry crates keep theirs.

The build's folder stays root's and outlives the build, so the check can read what the compiler
read (`compiled_inputs`, from cargo's dependency files beside what it built) before it removes
the folder.
"""

from __future__ import annotations

import json
import os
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
CARGO = "/usr/local/cargo/bin/cargo"
CARGO_CONFIG = Path("/opt/build/cargo-config.toml")
BUILD_LOG_CAP = 16 << 20
BUILD_NPROC = 1024
BUILD_FSIZE = 4 << 30
METADATA_SEC = 120.0
METADATA_CAP = 64 << 20
DEPINFO_CAP = 64 << 20
# Where the toolchain's and the registry's own sources are; the check does not read them.
NOT_THE_PROJECT = (b"/usr/local/rustup/", b"/usr/local/cargo/", b"/opt/cargo-registry/")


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


def build(
    submission: Path, work: Path, limits: Limits, own_code: bool = False
) -> BuildResult:
    """Build `submission` with `cargo build --release --offline`; never raises on a bad project.
    With `own_code` False, a project whose own packages have a build script or a procedural macro
    is refused (`refused` set) and not built.

    Once the build is over, its program is copied out, every process of `builder` is ended, and
    everything it owns in the shared directories and its home is removed, so no run reads or
    writes what the build left there. The build's folder, `work`, is the caller's to remove."""
    try:
        return _build(submission, work, limits, own_code)
    finally:
        clear_user(BUILDER, (*SHARED_DIRS, str(Path("~" + BUILDER).expanduser())))


def _run_as_builder(
    args: list[str], cwd: Path, env: dict, timeout: float, cap: int, stderr
) -> tuple[subprocess.Popen, bytes, bool, bool, str | None]:
    helper = Helper(*uid_gid(BUILDER))
    proc = subprocess.Popen(
        args,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=stderr,
        start_new_session=True,
        preexec_fn=_limits,  # noqa: PLW1509 - the check is single-threaded
    )
    try:
        out, timed_out, overflow, cut = capture(
            proc, timeout, cap, uid=uid_gid(BUILDER)[0], watch="build"
        )
    finally:
        end_group(proc)
        left = end_user(BUILDER, helper)
        helper.close()
    if left:
        raise EvaluationError(f"{left} task(s) of {BUILDER} could not be ended")
    return proc, out, timed_out, overflow, cut


def own_build_code(metadata: dict, project: str) -> list[str]:
    """The project's own packages (those cargo reads from a path, or whose manifest lies in the
    project, as `[replace]` leaves a registry crate's name on one) that run while it builds:
    those with a build script or that are procedural-macro crates, and those a registry package
    depends on (put in a registry crate's place by `[patch]` or `[replace]`, they would be
    compiled into the registry's own build scripts and macros)."""
    packages = metadata.get("packages") or []
    inside = project.rstrip("/") + "/"
    own = {
        p.get("id")
        for p in packages
        if p.get("source") is None or str(p.get("manifest_path", "")).startswith(inside)
    }
    names = {p.get("id"): str(p.get("name")) for p in packages}
    found = set()
    for package in packages:
        if package.get("id") not in own:
            continue
        for target in package.get("targets") or []:
            if {"custom-build", "proc-macro"} & set(target.get("kind") or []):
                found.add(str(package.get("name")))
    for node in (metadata.get("resolve") or {}).get("nodes") or []:
        if node.get("id") in own:
            continue
        for dep in node.get("deps") or []:
            if dep.get("pkg") in own:
                found.add(names.get(dep.get("pkg"), str(dep.get("pkg"))))
    return sorted(found)


def _packages(manifest: Path, home: Path, env: dict) -> tuple[dict | None, str]:
    """`cargo metadata`'s account of the project, its packages and how they depend on each
    other (no code of the project runs), or None and why it could not list them."""
    with tempfile.TemporaryFile() as errors:
        proc, out, timed_out, overflow, cut = _run_as_builder(
            [
                CARGO,
                "metadata",
                "--format-version",
                "1",
                "--offline",
                "--manifest-path",
                str(manifest),
            ],
            home,
            env,
            METADATA_SEC,
            METADATA_CAP,
            errors,
        )
        errors.seek(0)
        tail = errors.read(1 << 16).decode("utf-8", "replace").strip().splitlines()[-5:]
    if timed_out or overflow or cut:
        return None, "its packages could not be listed in time"
    if proc.returncode != 0:
        return None, " | ".join(tail) or "cargo metadata failed"
    try:
        metadata = json.loads(out)
        if (
            not isinstance(metadata, dict)
            or not isinstance(metadata.get("packages"), list)
            or not isinstance(metadata.get("resolve"), dict)
        ):
            raise TypeError("no package list or dependency graph")
    except (ValueError, TypeError):
        return None, "cargo metadata printed no package list or dependency graph"
    return metadata, ""


def _build(submission: Path, work: Path, limits: Limits, own_code: bool) -> BuildResult:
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
    target = work / "target"
    target.mkdir()
    # The build's folder stays root's, so it outlives the build's clean-up; what is in it is
    # builder's.
    work.chmod(0o755)
    for part in (src, home, target):
        listing.chown_tree(os.fsencode(part), BUILDER)
    # The program's own folder, root's, is made before any of the project's code runs, so a build
    # that leaves the disk full can only fail the copy below, never this step.
    bindir = Path(tempfile.mkdtemp(prefix="dw-bin-"))
    bindir.chmod(0o755)
    env = {
        "PATH": "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "CARGO_HOME": str(cargo_home),
        "RUSTUP_HOME": "/usr/local/rustup",
        "CARGO_TARGET_DIR": str(target),
        "LANG": "C.UTF-8",
    }
    manifest = src / "Cargo.toml"
    if not own_code:
        metadata, why = _packages(manifest, home, env)
        if metadata is None:
            return BuildResult(
                False, None, "build failed: " + why, time.monotonic() - start
            )
        own = own_build_code(metadata, str(src))
        if own:
            return BuildResult(
                False,
                None,
                "the project runs code of its own while it builds (a build script, a "
                "procedural macro, or a package in a registry crate's place, in "
                f"{', '.join(own[:5])}), which the release machines do not allow",
                time.monotonic() - start,
                refused=True,
            )
    proc, out, timed_out, overflow, cut = _run_as_builder(
        [CARGO, "build", "--release", "--offline", "--manifest-path", str(manifest)],
        home,
        env,
        limits.build_timeout_sec,
        BUILD_LOG_CAP,
        subprocess.STDOUT,
    )
    seconds = time.monotonic() - start
    if cut == "memory":
        return BuildResult(
            False, None, "the build used too much shared memory", seconds
        )
    if timed_out:
        return BuildResult(False, None, "build did not finish in time", seconds)
    if overflow:
        return BuildResult(False, None, "build printed more than 16 MB", seconds)
    # The build's output is `builder`'s: a link there could point at any file of this machine, so
    # the program must be a regular file reached through real directories only. No process of
    # `builder` is left to change that meanwhile.
    found = _real_dirs(work, ("target", "release")) and os.path.lexists(
        target / "release" / "dogwood"
    )
    if proc.returncode != 0 or not found:
        tail = out.decode("utf-8", "replace").strip().splitlines()[-5:]
        return BuildResult(False, None, "build failed: " + " | ".join(tail), seconds)
    binary = target / "release" / "dogwood"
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


def _depinfo_paths(text: str) -> list[str] | None:
    """The files cargo's dependency file for one artifact names: one line, `<artifact>: <file>
    <file> ...`, each file's spaces written as `\\ `, nothing else escaped. None when the text is
    not one such line (a name holding a line break splits it)."""
    lines = [line for line in text.split("\n") if line]
    if len(lines) != 1:
        return None
    _, sep, rest = lines[0].partition(": ")
    if not sep:
        return [] if lines[0].endswith(":") else None
    names, word = [], []
    for part in rest.split(" "):
        if part.endswith("\\"):
            word.append(part[:-1] + " ")
            continue
        word.append(part)
        name = "".join(word)
        word = []
        if name:
            names.append(name)
    return None if word else names


def compiled_inputs(work: Path) -> tuple[list[bytes], list[str], list[str]]:
    """Every file the compiler read for the project's own packages, as cargo lists it beside each
    program and library it builds (`target/release/<name>.d`: for the artifact and every package
    of the project it depends on, each file rustc read, `include!`, `include_str!` and `#[path]`
    modules included, by absolute path; the registry's files are not listed). The toolchain's, the
    registry's and cargo's own output are left out. Also, separately, the names the check cannot
    accept: inside the project, one that is not a regular file there; outside the project, any
    other name (`/proc/self/cwd/...` included), since the build needs nothing from elsewhere; and
    a dependency file it cannot read whole as one line of UTF-8 (over DEPINFO_CAP bytes, say)."""
    release = work / "target" / "release"
    root = os.fsencode(work / "src") + b"/"
    target = os.fsencode(work / "target") + b"/"
    files: dict[bytes, None] = {}
    missing: list[str] = []
    outside: list[str] = []
    if not _real_dirs(work, ("target", "release")):
        return [], [], []
    for entry in sorted(os.listdir(os.fsencode(release))):
        if not entry.endswith(b".d"):
            continue
        try:
            fd = os.open(
                release / os.fsdecode(entry),
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            )
        except OSError:
            continue
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                continue
            data = f.read(DEPINFO_CAP + 1)
        try:
            text = data.decode("utf-8") if len(data) <= DEPINFO_CAP else None
        except UnicodeDecodeError:
            text = None
        names = None if text is None else _depinfo_paths(text)
        if names is None:
            missing.append(os.fsdecode(entry))
            continue
        for name in names:
            raw = os.fsencode(name)
            path = os.path.normpath(raw if raw.startswith(b"/") else root + raw)
            if path.startswith(root):
                try:
                    regular = stat.S_ISREG(os.lstat(path).st_mode)
                except OSError:
                    regular = False
                if regular:
                    files[path] = None
                elif len(missing) < 20:
                    missing.append(name)
            elif path.startswith(NOT_THE_PROJECT) or path.startswith(target):
                continue
            elif len(outside) < 20:
                outside.append(name)
    return list(files), missing, outside


def odd_names(project: Path) -> list[str]:
    """Names in the project that cargo's and rustc's dependency files cannot carry intact: a
    control character, a space character other than the plain space, or a backslash."""
    found = []
    for item in listing.walk(os.fsencode(project)):
        if not isinstance(item, listing.Entry):
            continue
        name = item.rel
        if "\\" in name or any(
            ord(c) < 32 or ord(c) == 127 or (c.isspace() and c != " ") for c in name
        ):
            found.append(name.encode("unicode_escape").decode("ascii"))
            if len(found) >= 20:
                break
    return found

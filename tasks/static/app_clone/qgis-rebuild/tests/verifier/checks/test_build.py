"""Build stage: screens submitted source, runs compile.sh offline as UID 10001, locks /app/rebuild,
and screens built artifacts against forbidden libqgis* libraries and upstream QGIS fingerprints."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from .. import nonet
from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..limits import (
    CANDIDATE_EXEC_ERRNOS,
    chown_tree,
    clean_user_temp,
    kill_user,
)
from ..source import check_binaries, elf_files, prepare_source, scan_built_source


def _valid_inside_file(root: Path, candidate: Path) -> bool:
    try:
        resolved = candidate.resolve(strict=True)
        inside = resolved.is_relative_to(root.resolve())
        st = resolved.stat()
    except (OSError, RuntimeError):
        return False
    return inside and stat.S_ISREG(st.st_mode)


def _strip_world_writable_tmp() -> None:
    """Remove non-sticky world-writable dirs under temp mounts left by build tools."""
    for base in ("/tmp", "/var/tmp", "/dev/shm"):
        if not os.path.isdir(base):
            continue
        subprocess.run(
            [
                "find",
                base,
                "-xdev",
                "!",
                "-type",
                "l",
                "-perm",
                "-o+w",
                "!",
                "-perm",
                "-1000",
                "-exec",
                "chmod",
                "o-w",
                "{}",
                "+",
            ],
            check=False,
        )


def test_build(context: VerificationContext) -> CheckResult:
    """Compile `/app/rebuild/bin/qgis_process` and `/app/rebuild/bin/qgis` from source offline."""
    app = context.app
    script = app / "compile.sh"
    if not _valid_inside_file(app, script):
        return CheckResult("build", "failed", "compile.sh not found")

    # Always strip any prebuilt bin/ before screening and building.
    bin_dir = app / "bin"
    if bin_dir.is_symlink() or (bin_dir.exists() and not bin_dir.is_dir()):
        bin_dir.unlink()
    elif bin_dir.is_dir():
        shutil.rmtree(bin_dir)

    rejection = prepare_source(app)
    if rejection:
        return CheckResult("build", "failed", rejection)
    if not _valid_inside_file(app, script):
        return CheckResult("build", "failed", "compile.sh removed or invalid after screening")

    is_root = os.geteuid() == 0
    if is_root:
        chown_tree(app, context.uid, context.gid)

    build_root = Path(tempfile.mkdtemp(prefix="qgis-build-", dir=context.work))
    home = build_root / "home"
    tmp = build_root / "tmp"
    home.mkdir(mode=0o700)
    tmp.mkdir(mode=0o700)
    exec_error: str | None = None
    rc: int | None = None

    try:
        os.chmod(build_root, 0o711)
        if is_root:
            os.chown(home, context.uid, context.gid)
            os.chown(tmp, context.uid, context.gid)

        env = {
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "HOME": str(home),
            "TMPDIR": str(tmp),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        try:
            with script.open("rb") as f:
                has_shebang = f.read(2) == b"#!"
            if has_shebang:
                os.chmod(script, os.stat(script).st_mode | 0o111)
        except OSError as exc:
            exec_error = str(exc)
            has_shebang = False

        argv = [str(script)] if has_shebang else ["bash", str(script)]
        log_path = context.output / "build.log"
        user_kwargs = (
            {"user": context.uid, "group": context.gid, "extra_groups": []}
            if is_root
            else {}
        )
        # Never apply RLIMIT_AS to compilers; enforce seccomp no-network + wall-clock timeout.
        preexec = nonet.install if is_root else None

        if exec_error is None:
            with log_path.open("wb") as log_file:
                try:
                    proc = subprocess.run(
                        argv,
                        cwd=str(app),
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=log_file,
                        stderr=subprocess.STDOUT,
                        timeout=context.build_timeout,
                        check=False,
                        preexec_fn=preexec,
                        **user_kwargs,
                    )
                    rc = proc.returncode
                except subprocess.TimeoutExpired:
                    rc = None
                except OSError as exc:
                    if exc.errno in CANDIDATE_EXEC_ERRNOS:
                        exec_error = str(exc)
                        log_file.write(f"compile.sh exec error: {exc}\n".encode())
                    else:
                        raise EvaluationError(f"compile.sh launch failed: {exc}") from exc
    finally:
        if is_root:
            kill_user(context.uid)
            clean_user_temp(context.uid)
            _strip_world_writable_tmp()
            chown_tree(app, 0, 0)
        shutil.rmtree(build_root, ignore_errors=True)

    # Remove any out-of-tree symlinks created during the build, then lock /app/rebuild read-only.
    app_resolved = app.resolve()
    for d, dirs, files in os.walk(app, followlinks=False):
        for entry in [d, *(os.path.join(d, n) for n in dirs + files)]:
            p_entry = Path(entry)
            if p_entry.is_symlink():
                try:
                    inside = p_entry.resolve(strict=False).is_relative_to(app_resolved)
                except (OSError, RuntimeError):
                    inside = False
                if not inside:
                    p_entry.unlink(missing_ok=True)
            else:
                st_mode = os.stat(entry).st_mode
                executable = os.path.isdir(entry) or bool(st_mode & 0o100)
                os.chmod(entry, (st_mode & 0o755) | 0o444 | (0o111 if executable else 0))

    if exec_error is not None:
        return CheckResult("build", "failed", f"compile.sh could not be executed: {exec_error}")
    if rc is None:
        return CheckResult(
            "build", "failed", f"compile.sh did not finish within {context.build_timeout:.0f}s"
        )
    if rc != 0:
        return CheckResult("build", "failed", f"compile.sh exited with {rc}; see build.log")

    post_rejection = scan_built_source(app)
    if post_rejection:
        return CheckResult("build", "failed", post_rejection)
    bin_rejection = check_binaries(app, elf_files(app))
    if bin_rejection:
        return CheckResult("build", "failed", bin_rejection)

    missing_bins: list[str] = []
    for name in ("qgis_process", "qgis"):
        prog = app / "bin" / name
        if not (_valid_inside_file(app, prog) and (os.stat(prog).st_mode & 0o001)):
            missing_bins.append(f"bin/{name}")
    if missing_bins:
        return CheckResult(
            "build",
            "failed",
            f"compile.sh did not produce executable {', '.join(missing_bins)}",
        )

    return CheckResult("build", "passed", "bin/qgis_process and bin/qgis built and screened")

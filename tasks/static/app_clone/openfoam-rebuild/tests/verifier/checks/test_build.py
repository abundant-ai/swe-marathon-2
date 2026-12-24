"""compile.sh builds the programs from the submitted source."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..recorded import (
    CANDIDATE_EXEC_ERRNOS,
    LAUNCH_BACKOFF_BASE,
    LAUNCH_MAX_RETRIES,
    TRANSIENT_LAUNCH_ERRNOS,
    _chown_tree,
    clean_user_temp,
    kill_user,
)
from ..source import check_binaries, copied_source, prepare_source


def _valid_compile_script(app: Path, script: Path) -> bool:
    try:
        inside = script.resolve(strict=True).is_relative_to(app.resolve())
    except (OSError, RuntimeError):
        return False
    return inside and script.is_file()


def test_build(context: VerificationContext) -> CheckResult:
    """Build the delivered source with the same clean environment used for replay.

    Args:
        context: Submission path, unprivileged identity, timeout and verifier log paths.
    Returns:
        Build status and the number of executable entry points confined to the submission.
    """
    app = context.app
    script = app / "compile.sh"
    if not _valid_compile_script(app, script):
        return CheckResult("build", "failed", "compile.sh not found")
    if (app / "bin").is_symlink():
        (app / "bin").unlink()
    if (app / "bin").is_dir():
        shutil.rmtree(app / "bin")
    elif (app / "bin").exists():
        (app / "bin").unlink()
    rejection = prepare_source(app)
    if rejection:
        return CheckResult("build", "failed", rejection)
    # Re-check compile.sh after prepare_source: an ELF binary, bytecode, or broken link is removed.
    if not _valid_compile_script(app, script):
        return CheckResult("build", "failed", "compile.sh not found")
    build_timeout = context.build_timeout
    deadline_clamped = False
    if context.deadline is not None:
        left = context.deadline - time.time()
        if left <= 0:
            raise EvaluationError("verifier deadline reached before build started")
        if left < build_timeout:
            build_timeout = left
            deadline_clamped = True
    is_root = os.geteuid() == 0
    if is_root:
        _chown_tree(app, context.uid, context.gid)
    home = tempfile.mkdtemp(dir=context.work)
    tmp = tempfile.mkdtemp(dir=context.work)
    exec_error: str | None = None
    rc: int | None = None
    try:
        for d in (home, tmp):
            os.chmod(d, 0o700)
            if is_root:
                os.chown(d, context.uid, context.gid)
        env = {
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "HOME": home,
            "TMPDIR": tmp,
            "USER": "dev",
            "LOGNAME": "dev",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        try:
            with open(script, "rb") as f:
                shebang = f.read(2) == b"#!"
            if shebang:
                os.chmod(script, os.stat(script).st_mode | 0o111)
        except OSError as e:
            exec_error = str(e)
            shebang = False
        argv = [str(script)] if shebang else ["bash", str(script)]
        log = context.output / "build.log"
        as_user = (
            {"user": context.uid, "group": context.gid, "extra_groups": []}
            if is_root
            else {}
        )
        if exec_error is None:
            with open(log, "wb") as f:
                p = None
                for attempt in range(LAUNCH_MAX_RETRIES + 1):
                    try:
                        p = subprocess.Popen(
                            argv,
                            cwd=app,
                            env=env,
                            stdin=subprocess.DEVNULL,
                            stdout=f,
                            stderr=subprocess.STDOUT,
                            start_new_session=True,
                            **as_user,
                        )
                        break
                    except OSError as e:
                        if e.errno in CANDIDATE_EXEC_ERRNOS:
                            exec_error = str(e)
                            f.write(f"compile.sh exec error: {e}\n".encode())
                            break
                        if (
                            e.errno in TRANSIENT_LAUNCH_ERRNOS
                            and attempt < LAUNCH_MAX_RETRIES
                        ):
                            time.sleep(LAUNCH_BACKOFF_BASE * (2**attempt))
                            continue
                        raise EvaluationError(f"compile.sh launch failed: {e}") from e
                if p is not None:
                    try:
                        rc = p.wait(timeout=build_timeout)
                    except subprocess.TimeoutExpired:
                        rc = None
                    finally:  # compile.sh and anything it started
                        try:
                            os.killpg(p.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        p.wait()
    finally:
        if is_root:
            kill_user(context.uid)  # nothing compile.sh started may outlive the build
            clean_user_temp(context.uid)
            _chown_tree(app, 0, 0)
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
    if rc is None and deadline_clamped:
        raise EvaluationError(
            "verifier deadline reached before compile.sh finished its build budget"
        )
    # root's, readable by everyone, executable by everyone where the owner could execute it,
    # never set-user-id, set-group-id, or sticky
    walk_errors: list[OSError] = []
    for d, dirs, files in os.walk(app, onerror=walk_errors.append):
        for x in [d, *(os.path.join(d, n) for n in dirs + files)]:
            try:
                if not os.path.islink(x):
                    mode = os.stat(x).st_mode
                    os.chmod(
                        x,
                        mode & 0o755
                        | 0o444
                        | (0o111 if os.path.isdir(x) or mode & 0o100 else 0),
                    )
            except OSError as e:
                walk_errors.append(e)
    if walk_errors:
        return CheckResult(
            "build", "failed", f"unreadable build output path: {walk_errors[0]}"
        )
    rejection = copied_source(app)
    if rejection:
        return CheckResult("build", "failed", rejection)
    rejection = check_binaries(app)
    if rejection:
        return CheckResult("build", "failed", rejection)
    if exec_error is not None:
        return CheckResult(
            "build", "failed", f"compile.sh could not be executed: {exec_error}"
        )
    bin_dir = app / "bin"
    programs = []
    if _inside(bin_dir, app) and bin_dir.is_dir():
        for entry in bin_dir.iterdir():
            if not _inside(entry, app):
                return CheckResult(
                    "build", "failed", f"bin/{entry.name} leaves the submission"
                )
            if entry.is_file() and entry.stat().st_mode & 0o001:
                programs.append(entry.name)
    if rc is None:
        return CheckResult(
            "build",
            "failed",
            f"compile.sh did not finish in {context.build_timeout:.0f} s",
        )
    if rc != 0:
        return CheckResult(
            "build", "failed", f"compile.sh exited with {rc}; see build.log"
        )
    if not programs:
        return CheckResult("build", "failed", "compile.sh built no executables in bin/")
    return CheckResult(
        "build",
        "passed",
        f"{len(programs)} programs built",
        {"programs_built": float(len(programs))},
    )


def _inside(path: Path, root: Path) -> bool:
    """Check the final target of a build output before inspecting it as root.

    Args:
        path: A bin directory or executable, possibly a symlink.
        root: Absolute submission directory.
    Returns:
        True for an existing target strictly inside root, including internal symlinks.
    """
    try:
        resolved_root = root.resolve()
        target = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    return target != resolved_root and target.is_relative_to(resolved_root)


_kill_user = kill_user

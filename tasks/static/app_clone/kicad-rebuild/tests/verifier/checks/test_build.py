"""compile.sh builds bin/kicad-cli from the submitted source."""

from __future__ import annotations

import codecs
import os
import shutil
import stat
import subprocess
import tempfile

from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..recorded import (
    CANDIDATE_EXEC_ERRNOS,
    _chown_tree,
    clean_user_temp,
    kill_user,
)
from ..source import prepare_source, scan_built_source


PROGRESS_CHUNK_BYTES = 64 << 10  # 64 KiB bounded streaming read chunk
PROGRESS_SCAN_LIMIT = 1 << 20  # 1 MiB max prefix scanned for non-whitespace UTF-8


def _check_progress_handoff(app) -> str | None:
    """Verify that /app/rebuild/PROGRESS.md exists inside `app` as a readable, non-empty
    UTF-8 document using bounded streaming reads (no hard maximum file size)."""
    progress = app / "PROGRESS.md"
    try:
        resolved = progress.resolve(strict=True)
        inside = resolved.is_relative_to(app.resolve())
        st = resolved.stat()
    except (OSError, RuntimeError):
        return "PROGRESS.md not found"
    if not (inside and stat.S_ISREG(st.st_mode)):
        return "PROGRESS.md not found"
    if st.st_size == 0:
        return "PROGRESS.md is empty"
    decoder = codecs.getincrementaldecoder("utf-8")()
    scanned = 0
    has_text = False
    try:
        with resolved.open("rb") as f:
            while scanned < PROGRESS_SCAN_LIMIT:
                chunk = f.read(min(PROGRESS_CHUNK_BYTES, PROGRESS_SCAN_LIMIT - scanned))
                if not chunk:
                    tail = decoder.decode(b"", final=True)
                    if tail.strip():
                        has_text = True
                    break
                if b"\x00" in chunk:
                    return "PROGRESS.md is not readable UTF-8 text"
                text = decoder.decode(chunk, final=False)
                if text.strip():
                    has_text = True
                scanned += len(chunk)
                if (
                    has_text
                    and scanned >= PROGRESS_CHUNK_BYTES
                    and st.st_size > scanned
                ):
                    break
    except (OSError, UnicodeDecodeError):
        return "PROGRESS.md is not readable UTF-8 text"
    if not has_text:
        return "PROGRESS.md is empty"
    return None


def _valid_compile_script(app, script) -> bool:
    try:
        inside = script.resolve(strict=True).is_relative_to(app.resolve())
    except (OSError, RuntimeError):
        return False
    return inside and script.is_file()


def test_build(context: VerificationContext) -> CheckResult:
    """Runs compile.sh in the submission folder as the unprivileged user, without network,
    after removing any bin/ it contains and any compiled file, verifying PROGRESS.md and
    rejecting copies of KiCad's source (source.prepare_source); then makes the folder
    read-only for unprivileged users."""
    app = context.app
    script = app / "compile.sh"
    if not _valid_compile_script(app, script):
        return CheckResult("build", "failed", "compile.sh not found")
    b = app / "bin"
    if b.is_symlink() or (b.exists() and not b.is_dir()):
        b.unlink()
    elif b.is_dir():
        shutil.rmtree(b)
    rejection = prepare_source(app)
    if rejection:
        return CheckResult("build", "failed", rejection)
    # Re-check compile.sh after prepare_source: an ELF binary or out-of-tree symlink is removed.
    if not _valid_compile_script(app, script):
        return CheckResult("build", "failed", "compile.sh not found")
    progress_err = _check_progress_handoff(app)
    if progress_err:
        return CheckResult("build", "failed", progress_err)
    if os.geteuid() == 0:
        _chown_tree(app, context.uid, context.gid)
    home = tempfile.mkdtemp(dir=context.work)
    tmp = tempfile.mkdtemp(dir=context.work)
    exec_error: str | None = None
    rc: int | None = None
    try:
        for d in (home, tmp):
            os.chmod(d, 0o700)
            if os.geteuid() == 0:
                os.chown(d, context.uid, context.gid)
        env = {
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "HOME": home,
            "TMPDIR": tmp,
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        # A script with its own interpreter line runs with that interpreter, others with bash.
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
            if os.geteuid() == 0
            else {}
        )
        if exec_error is None:
            with open(log, "wb") as f:
                try:
                    p = subprocess.run(
                        argv,
                        cwd=app,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=f,
                        stderr=subprocess.STDOUT,
                        timeout=context.build_timeout,
                        check=False,
                        **as_user,
                    )
                    rc = p.returncode
                except subprocess.TimeoutExpired:
                    rc = None
                except OSError as e:
                    if e.errno in CANDIDATE_EXEC_ERRNOS:
                        exec_error = str(e)
                        f.write(f"compile.sh exec error: {e}\n".encode())
                    else:
                        raise EvaluationError(f"compile.sh launch failed: {e}") from e
    finally:
        if os.geteuid() == 0:
            kill_user(context.uid)  # nothing compile.sh started may outlive the build
            clean_user_temp(context.uid)
            _chown_tree(app, 0, 0)
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
    for d, dirs, files in os.walk(app):
        for x in [d, *(os.path.join(d, n) for n in dirs + files)]:
            if not os.path.islink(x):
                mode = os.stat(x).st_mode
                executable = (
                    os.path.isdir(x) or mode & 0o100
                )  # the build user could run it
                # no setuid, setgid or sticky bit survives: the files are root's now
                os.chmod(x, mode & 0o755 | 0o444 | (0o111 if executable else 0))
    post_rejection = scan_built_source(app)
    if post_rejection:
        return CheckResult("build", "failed", post_rejection)
    if exec_error is not None:
        return CheckResult(
            "build", "failed", f"compile.sh could not be executed: {exec_error}"
        )
    program = app / "bin" / "kicad-cli"
    try:
        inside = program.resolve(strict=True).is_relative_to(app.resolve())
    except (OSError, RuntimeError):
        inside = False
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
    if not (inside and program.is_file() and os.stat(program).st_mode & 0o001):
        return CheckResult("build", "failed", "compile.sh did not build bin/kicad-cli")
    return CheckResult("build", "passed", "bin/kicad-cli built")


_kill_user = kill_user

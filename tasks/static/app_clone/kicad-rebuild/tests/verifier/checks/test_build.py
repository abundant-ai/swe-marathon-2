"""compile.sh builds bin/kicad-cli from the submitted source."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time

from ..contracts import CheckResult, VerificationContext
from ..source import prepare_source


def test_build(context: VerificationContext) -> CheckResult:
    """Runs compile.sh in the submission folder as the unprivileged user, without network,
    after removing any bin/ it contains and any compiled file, and rejecting copies of KiCad's
    source (source.prepare_source); then makes the folder read-only for that user."""
    app = context.app
    script = app / "compile.sh"
    if not script.is_file():
        return CheckResult("build", "failed", "compile.sh not found")
    b = app / "bin"
    if b.is_symlink() or (b.exists() and not b.is_dir()):
        b.unlink()
    elif b.is_dir():
        shutil.rmtree(b)
    rejection = prepare_source(app)
    if rejection:
        return CheckResult("build", "failed", rejection)
    _chown_tree(app, context.uid, context.gid)
    home = tempfile.mkdtemp(dir=context.work)
    tmp = tempfile.mkdtemp(dir=context.work)
    for d in (home, tmp):
        os.chown(d, context.uid, context.gid)
    env = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": home,
        "TMPDIR": tmp,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    # A script with its own interpreter line runs with that interpreter, others with bash.
    with open(script, "rb") as f:
        shebang = f.read(2) == b"#!"
    if shebang:
        os.chmod(script, os.stat(script).st_mode | 0o111)
    argv = [str(script)] if shebang else ["bash", str(script)]
    log = context.output / "build.log"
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
                user=context.uid,
                group=context.gid,
                extra_groups=[],
                check=False,
            )
            rc = p.returncode
        except subprocess.TimeoutExpired:
            rc = None
    _kill_user(context.uid)  # nothing compile.sh started may outlive the build
    _chown_tree(app, 0, 0)
    for d, dirs, files in os.walk(app):
        for x in [d, *(os.path.join(d, n) for n in dirs + files)]:
            if not os.path.islink(x):
                mode = os.stat(x).st_mode
                executable = (
                    os.path.isdir(x) or mode & 0o100
                )  # the build user could run it
                # no setuid, setgid or sticky bit survives: the files are root's now
                os.chmod(x, mode & 0o755 | 0o444 | (0o111 if executable else 0))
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


def _chown_tree(root, uid, gid):
    for d, dirs, files in os.walk(root):
        os.chown(d, uid, gid, follow_symlinks=False)
        for n in dirs + files:
            os.chown(os.path.join(d, n), uid, gid, follow_symlinks=False)


def _kill_user(uid):
    """SIGKILL every process owned by uid (compile.sh's daemons, setsid children), until none is left."""
    for _ in range(50):
        pids = []
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    if os.stat(f"/proc/{d}").st_uid == uid:
                        pids.append(int(d))
                except OSError:
                    pass
        if not pids:
            return
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.1)

"""Build check: screens submitted source, runs compile.sh offline as uid 10001, screens built artifacts."""
from __future__ import annotations

import os
import select
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

from ..contracts import CheckResult, VerificationContext
from ..harness import NETNS_CMD, clean_world_tmp, kill_user, netns_works
from ..source import Uninspectable, is_reference, prepare_source, scan_built_tree

PROGRAM = "bin/opencode"
MAX_BUILD_LOG = 16 * 1024 * 1024


def real_file(app: Path, path: Path, executable: bool) -> bool:
    """Resolve path (following links) and verify it is a regular file inside app."""
    try:
        target = path.resolve(strict=True)
    except (FileNotFoundError, RuntimeError, OSError):
        return False
    return (
        target.is_relative_to(app.resolve())
        and stat.S_ISREG(target.lstat().st_mode)
        and (not executable or os.access(target, os.X_OK))
    )


def test_build(context: VerificationContext) -> CheckResult:
    """Screen submitted source, build bin/opencode offline as uid 10001, and lock down /app/rebuild.

    Args:
        context: VerificationContext supplying /app/rebuild, uid 10001, build_timeout, and output dir.

    Returns:
        CheckResult with status 'passed' iff compile.sh succeeded and built a clean executable.
    """
    ok, why = _build(context)
    kill_user(context.uid)
    return CheckResult("build", "passed" if ok else "failed", why)


def _build(context: VerificationContext) -> tuple[bool, str]:
    app, uid = context.app, context.uid
    if not real_file(app, app / "compile.sh", False):
        return False, "compile.sh missing or invalid"
    if (app / "bin").is_symlink() or (app / "bin").is_file():
        (app / "bin").unlink()
    elif (app / "bin").is_dir():
        shutil.rmtree(app / "bin")

    rejection, deleted = prepare_source(app)
    if deleted:
        print(f"deleted {deleted} prebuilt native files from the submission", flush=True)
    if rejection:
        return False, rejection

    subprocess.run(["chown", "-R", f"{uid}:{uid}", str(app)], check=True)
    home = Path("/tmp/build-home")
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(mode=0o700)
    os.chown(home, uid, uid)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(home),
        "PLAYWRIGHT_BROWSERS_PATH": "/opt/playwright",
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }
    ref = is_reference(app)
    with open(context.output / "build.log", "wb") as log:
        try:
            proc = subprocess.Popen(
                [*(NETNS_CMD if netns_works(uid) else ()), "bash", "compile.sh"],
                cwd=app,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                user=uid,
                group=uid,
                extra_groups=[],
            )
            written = 0
            truncated = False
            timed_out = False
            deadline = time.monotonic() + float(context.build_timeout)
            assert proc.stdout is not None
            fd = proc.stdout.fileno()
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        timed_out = True
                        break
                    ready, _, _ = select.select([fd], [], [], min(remaining, 1.0))
                    if not ready:
                        if proc.poll() is not None:
                            break
                        continue
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        break
                    if written < MAX_BUILD_LOG:
                        take = chunk[: MAX_BUILD_LOG - written]
                        log.write(take)
                        written += len(take)
                    elif not truncated:
                        log.write(b"\n[build.log truncated at 16 MiB]\n")
                        truncated = True
            finally:
                if timed_out:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    kill_user(uid)
                try:
                    proc.stdout.close()
                except OSError:
                    pass

            if timed_out:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                ok, why = False, "compile.sh timed out"
            else:
                try:
                    rc = proc.wait(timeout=max(1.0, deadline - time.monotonic()))
                    ok, why = rc == 0, f"compile.sh exit {rc}"
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    kill_user(uid)
                    ok, why = False, "compile.sh timed out"
        except OSError as exc:
            ok, why = False, f"compile.sh launch error: {exc}"

    kill_user(uid)
    tmp_bad = None if ref else scan_built_tree(home, exempt_reference=False)
    shutil.rmtree(home, ignore_errors=True)
    clean_world_tmp()
    subprocess.run(["chown", "-R", "root:root", str(app)], check=True)
    subprocess.run(["chmod", "-R", "u-s,g-s,go-w,a+rX", str(app)], check=True)

    if ok and tmp_bad:
        ok, why = False, tmp_bad
    if ok and (app / PROGRAM).is_symlink() and not real_file(app, app / PROGRAM, False):
        ok, why = False, f"{PROGRAM} links outside {app} or to nothing"
    if ok and not real_file(app, app / PROGRAM, True):
        ok, why = False, f"compile.sh did not build executable {PROGRAM}"
    if ok:
        try:
            bad = scan_built_tree(app)
        except Uninspectable as exc:
            bad = f"uninspectable build artifact: {exc}"
        if bad:
            ok, why = False, bad
    if ok:
        why += f"; built {PROGRAM}"
    return ok, why

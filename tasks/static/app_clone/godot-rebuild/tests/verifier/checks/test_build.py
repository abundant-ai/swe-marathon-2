"""Build check: screens submitted source, runs compile.sh as uid 10001 without network, screens binaries."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import threading
from pathlib import Path

from ..contracts import CheckResult, VerificationContext
from ..harness import NETNS, clean_world_tmp, kill_user, netns_works
from ..source import (
    Uninspectable,
    check_binaries,
    elf_files,
    is_reference,
    prepare_source,
    scan_built_tree,
)

PROGRAM = "bin/godot"
MAX_BUILD_LOG = 16 * 1024 * 1024


def real_file(app: Path, p: Path, executable: bool) -> bool:
    """Resolve p (links allowed) to a regular file inside app."""
    try:
        t = p.resolve(strict=True)
    except (FileNotFoundError, RuntimeError, OSError):
        return False
    return (
        t.is_relative_to(app.resolve())
        and stat.S_ISREG(t.lstat().st_mode)
        and (not executable or os.access(t, os.X_OK))
    )


def test_build(context: VerificationContext) -> CheckResult:
    """Screen submitted source, run compile.sh offline as uid 10001, and verify bin/godot."""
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
    home.mkdir()
    os.chown(home, uid, uid)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(home),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }
    ref = is_reference(app)
    with open(context.output / "build.log", "wb") as log:
        try:
            proc = subprocess.Popen(
                [*(NETNS if netns_works(uid) else []), "bash", "compile.sh"],
                cwd=app,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                user=uid,
                group=uid,
                extra_groups=[],
            )
            written = 0
            truncated = False
            timed_out = [False]

            def _kill_timeout() -> None:
                timed_out[0] = True
                try:
                    proc.kill()
                except OSError:
                    pass
                kill_user(uid)

            timer = threading.Timer(context.build_timeout, _kill_timeout)
            timer.start()
            assert proc.stdout is not None
            try:
                while True:
                    chunk = proc.stdout.read(65536)
                    if not chunk:
                        break
                    if written < MAX_BUILD_LOG:
                        take = chunk[: MAX_BUILD_LOG - written]
                        log.write(take)
                        written += len(take)
                    elif not truncated:
                        log.write(b"\n[build.log truncated at 16 MiB]\n")
                        truncated = True
                rc = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                timed_out[0] = True
                rc = -1
            finally:
                timer.cancel()
            if timed_out[0]:
                ok, why = False, "compile.sh timed out"
            else:
                ok, why = rc == 0, f"compile.sh exit {rc}"
        except OSError as e:
            ok, why = False, f"compile.sh launch error: {e}"
    kill_user(uid)
    # Screen $TMPDIR for unpacked upstream source before deleting it, then wipe world-writable dirs
    tmp_bad = None if ref else scan_built_tree(home, exempt_reference=False)
    shutil.rmtree(home, ignore_errors=True)
    clean_world_tmp()
    subprocess.run(["chown", "-R", "root:root", str(app)], check=True)
    subprocess.run(["chmod", "-R", "u-s,g-s,go-w,a+rX", str(app)], check=True)
    if ok and tmp_bad:
        ok, why = False, tmp_bad
    if ok and (app / PROGRAM).is_symlink() and not real_file(app, app / PROGRAM, False):
        ok, why = False, f"{PROGRAM} links outside {app} or to nothing"
    prog = real_file(app, app / PROGRAM, True)
    if ok and not prog:
        ok, why = False, f"compile.sh did not build executable {PROGRAM}"
    if ok:
        try:
            bad = scan_built_tree(app) or check_binaries(app, elf_files(app))
        except Uninspectable as e:
            bad = f"uninspectable binary: {e}"
        if bad:
            ok, why = False, bad
    if ok:
        why += f"; built {PROGRAM}"
    return ok, why

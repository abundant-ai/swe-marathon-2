"""Build check: screens submitted source, runs compile.sh as uid 10001 without network, screens binaries."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import threading
import time
from pathlib import Path

from ..contracts import CheckResult, EvaluationError, VerificationContext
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
    eff_build_timeout = context.build_timeout
    if context.overall_deadline is not None:
        rem = context.overall_deadline - time.monotonic()
        if rem <= 1.0:
            raise EvaluationError("verifier overall deadline exceeded before build stage")
        eff_build_timeout = min(eff_build_timeout, rem)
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
            assert proc.stdout is not None

            def _drain_log() -> None:
                written = 0
                truncated = False
                try:
                    while True:
                        chunk = proc.stdout.read(65536)  # type: ignore[union-attr]
                        if not chunk:
                            break
                        if written < MAX_BUILD_LOG:
                            take = chunk[: MAX_BUILD_LOG - written]
                            log.write(take)
                            written += len(take)
                        elif not truncated:
                            log.write(b"\n[build.log truncated at 16 MiB]\n")
                            truncated = True
                except OSError:
                    pass

            reader = threading.Thread(target=_drain_log, daemon=True)
            reader.start()
            timed_out = False
            try:
                rc = proc.wait(timeout=eff_build_timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                try:
                    proc.kill()
                except OSError:
                    pass
                kill_user(uid)
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    pass
                rc = -1
            finally:
                kill_user(uid)
                reader.join(timeout=2.0)
            if timed_out:
                if context.overall_deadline is not None and eff_build_timeout < context.build_timeout:
                    raise EvaluationError("verifier overall deadline exceeded during build stage")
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

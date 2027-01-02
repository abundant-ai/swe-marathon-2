"""Build check: screen source, run compile.sh as uid 10001 without network, screen built artifacts."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

from ..contracts import CheckResult, VerificationContext
from ..harness import NETNS, kill_user, netns_works
from ..source import check_binaries, elf_files, prepare_source, scan_built_tree

PROGRAM = "bin/blender"


def real_file(app: Path, p: Path, executable: bool) -> bool:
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
    ok, why = _build(context)
    kill_user(context.uid)
    return CheckResult("build", "passed" if ok else "failed", why)


def _build(context: VerificationContext) -> tuple[bool, str]:
    app, uid = context.app, context.uid
    if not (app / "compile.sh").is_file():
        return False, "compile.sh missing"
    if (app / "bin").is_symlink() or (app / "bin").is_file():
        (app / "bin").unlink()
    elif (app / "bin").is_dir():
        shutil.rmtree(app / "bin")
    rejection, deleted = prepare_source(app)
    if deleted:
        print(f"deleted {deleted} prebuilt artifacts from the submission", flush=True)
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
    with (context.output / "build.log").open("w") as log:
        try:
            p = subprocess.run(
                [*(NETNS if netns_works(uid) else []), "bash", "compile.sh"],
                check=False,
                cwd=app,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=context.build_timeout,
                user=uid,
                group=uid,
                extra_groups=[],
            )
            ok, why = p.returncode == 0, f"compile.sh exit {p.returncode}"
        except subprocess.TimeoutExpired:
            ok, why = False, "compile.sh timed out"

    kill_user(uid)
    shutil.rmtree(home, ignore_errors=True)
    subprocess.run(["chown", "-R", "root:root", str(app)], check=True)
    subprocess.run(["chmod", "-R", "go-w,a+rX", str(app)], check=True)

    prog = real_file(app, app / PROGRAM, True)
    if ok and (app / PROGRAM).is_symlink() and not prog:
        ok, why = False, f"{PROGRAM} links outside {app} or is not executable"
    if ok and not prog:
        ok, why = False, f"compile.sh did not build executable {PROGRAM}"
    if ok:
        bad = scan_built_tree(app) or check_binaries(app, elf_files(app))
        if bad:
            ok, why = False, bad
    if ok:
        why += f"; built {PROGRAM}"
    return ok, why

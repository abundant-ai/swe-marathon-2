"""compile.sh builds the program and the API library from the screened, submitted source."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from ..contracts import CheckResult, VerificationContext
from ..harness import NETNS, kill_user, netns_works, nonet_works, stage_nonet
from ..source import (
    check_binaries,
    check_c_abi_client,
    check_c_abi_exports,
    elf_files,
    prepare_source,
    scan_built_tree,
    symbol_warnings,
)

PROGRAM, LIBRARY = "bin/gmsh", "lib/libgmsh.so.4.15"


def real_file(app: Path, p: Path, executable: bool) -> bool:
    """Resolves (links allowed) to a regular file inside the submission."""
    try:
        t = p.resolve(strict=True)
    except (FileNotFoundError, RuntimeError, OSError):
        return False
    return (t.is_relative_to(app.resolve()) and stat.S_ISREG(t.lstat().st_mode)
            and (not executable or os.access(t, os.X_OK)))


def test_build(context: VerificationContext) -> CheckResult:
    """compile.sh as the agent's user, without network, within two hours, after prebuilt native
    files are deleted and the source is screened; then the built tree is screened (the stock gmsh.py
    is staged separately for every case by grade.stage_api). Passes when bin/gmsh and
    lib/libgmsh.so.4.15 are built, as files or links resolving inside the submission."""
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
        print(f"deleted {deleted} prebuilt native files from the submission", flush=True)
    if rejection:
        return False, rejection
    subprocess.run(["chown", "-R", f"{uid}:{uid}", str(app)], check=True)
    home = Path("/tmp/build-home")
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir()
    os.chown(home, uid, uid)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home),
           "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}
    nonet_script = None
    if netns_works(uid):
        net_prefix = list(NETNS)
    elif nonet_works(uid):
        nonet_script = stage_nonet()
        net_prefix = [sys.executable, "-I", str(nonet_script)]
    else:
        net_prefix = []
    try:
        with open(context.output / "build.log", "w") as log:
            try:
                p = subprocess.run([*net_prefix, "bash", "compile.sh"], cwd=app, env=env,
                                   stdout=log, stderr=subprocess.STDOUT,
                                   timeout=context.build_timeout, user=uid, group=uid, extra_groups=[])
                ok, why = p.returncode == 0, f"compile.sh exit {p.returncode}"
            except subprocess.TimeoutExpired:
                ok, why = False, "compile.sh timed out"
        kill_user(uid)   # nothing compile.sh started may keep running while the build is screened
        shutil.rmtree(home, ignore_errors=True)
        subprocess.run(["chown", "-R", "root:root", str(app)], check=True)
        subprocess.run(["chmod", "-R", "go-w,a+rX", str(app)], check=True)
        prog, lib = real_file(app, app / PROGRAM, True), real_file(app, app / LIBRARY, False)
        for rel in (PROGRAM, LIBRARY):
            if ok and (app / rel).is_symlink() and not real_file(app, app / rel, False):
                ok, why = False, f"{rel} links outside {app} or to nothing"
        if ok and not (prog and lib):
            missing = " and ".join(r for r, b in ((PROGRAM, prog), (LIBRARY, lib)) if not b)
            ok, why = False, f"compile.sh did not build {missing}"
        if ok:
            elfs = elf_files(app)
            bad = scan_built_tree(app) or check_binaries(app, elfs)
            if bad:
                ok, why = False, bad
            else:
                warns = symbol_warnings(app, elfs)
                if warns:
                    context.report["binary_symbol_warnings"] = warns
                    print(f"diagnostic symbol warnings (not a rejection): {warns}", flush=True)
        if ok:
            header_p = context.data / "api/gmshc.h"
            gold_lib = context.gold / LIBRARY
            abi_err = check_c_abi_exports(
                (app / LIBRARY).resolve(),
                header_path=header_p if header_p.is_file() else None,
                gold_lib=gold_lib if gold_lib.is_file() else None,
            )
            if abi_err is None:
                abi_err = check_c_abi_client(
                    app,
                    header_path=header_p if header_p.is_file() else None,
                    uid=uid,
                    net_prefix=net_prefix,
                )
            if abi_err:
                ok, why = False, abi_err
        if ok:
            why += "; built " + ", ".join(r for r, b in ((PROGRAM, prog), (LIBRARY, lib)) if b)
        return ok, why
    finally:
        if nonet_script is not None:
            shutil.rmtree(nonet_script.parent, ignore_errors=True)

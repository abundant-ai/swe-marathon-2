"""The submitted C library: compile.sh leaves include/proj.h and lib/libproj.so, and a C program
written against PROJ's API compiles against that header and links with that library."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

from ..contracts import CheckResult, VerificationContext

COMPILE_TIMEOUT = 600


def test_library(context: VerificationContext) -> CheckResult:
    """Compiles the API driver against the submission as the unprivileged user and records its
    path for the replays of the C API tests. Until it passes, those replays run a path that does
    not exist, so a program the submission puts in bin/ under the driver's name never counts."""
    context.executables["proj-api"] = "/nonexistent/proj-api"
    app = context.app
    header, lib = app / "include" / "proj.h", app / "lib" / "libproj.so"
    missing = [str(p.relative_to(app)) for p in (header, lib) if not p.is_file()]
    if missing:
        return CheckResult("library", "failed", "compile.sh did not build " + ", ".join(missing))
    out = tempfile.mkdtemp(prefix="api-", dir=context.work)
    os.chown(out, context.uid, context.gid)
    os.chmod(out, 0o755)
    exe = os.path.join(out, "proj-api")
    # The driver's source is private to the verifier: a copy readable by the build user exists
    # only while it compiles.
    src = os.path.join(out, "driver.c")
    shutil.copy(context.api_driver, src)
    os.chown(src, context.uid, context.gid)
    cmd = ["cc", "-O1", "-w", "-x", "c", src, "-x", "none", "-o", exe,
           f"-I{app / 'include'}", f"-L{app / 'lib'}", "-lproj", f"-Wl,-rpath,{app / 'lib'}", "-lm"]
    log = context.output / "library.log"
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": out, "TMPDIR": out, "LANG": "C.UTF-8"}
    with open(log, "wb") as f:
        try:
            p = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=env, cwd=out,
                               timeout=COMPILE_TIMEOUT, user=context.uid, group=context.gid,
                               extra_groups=[])
            rc = p.returncode
        except subprocess.TimeoutExpired:
            rc = None
        finally:
            os.unlink(src)
    if rc != 0 or not os.access(exe, os.X_OK):
        return CheckResult("library", "failed",
                           "a program written against proj.h did not compile and link with the "
                           "submitted header and library; see library.log")
    context.executables["proj-api"] = exe
    return CheckResult("library", "passed", "proj.h and libproj.so build a C API program")

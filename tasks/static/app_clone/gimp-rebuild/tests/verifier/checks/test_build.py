"""Build stage: screens submission source, runs compile.sh offline as uid 10001, screens binaries."""

from __future__ import annotations

import errno
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..harness import (
    NETNS,
    SYSTEM_PYTHON,
    chown_tree,
    clean_user_temp,
    kill_user,
    netns_works,
    nonet_works,
    stage_nonet,
)
from ..source import prepare_source, screen_built_artifacts

BIN_GIMP = "bin/gimp"
BIN_CONSOLE = "bin/gimp-console"
CANDIDATE_EXEC_ERRNOS = frozenset(
    {
        errno.ENOEXEC,
        errno.ENOENT,
        errno.EACCES,
        errno.EISDIR,
        errno.ENOTDIR,
        errno.ELOOP,
        errno.ENAMETOOLONG,
        errno.ETXTBSY,
    }
)


def _real_executable(app: Path, p: Path) -> bool:
    """Return True if `p` resolves inside `app` to an executable regular file."""
    try:
        target = p.resolve(strict=True)
    except (FileNotFoundError, RuntimeError, OSError):
        return False
    return (
        target.is_relative_to(app.resolve())
        and stat.S_ISREG(target.lstat().st_mode)
        and bool(target.stat().st_mode & 0o001)
    )


def _valid_compile_script(app: Path, script: Path) -> bool:
    try:
        target = script.resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    return target.is_relative_to(app.resolve()) and stat.S_ISREG(target.lstat().st_mode)


def test_build(context: VerificationContext) -> CheckResult:
    """Screen submitted source, execute compile.sh offline as uid 10001, and screen outputs."""
    ok, why, metrics = _build(context)
    if os.geteuid() == 0:
        kill_user(context.uid)
        clean_user_temp(context.uid)
    return CheckResult("build", "passed" if ok else "failed", why, metrics)


def _build(context: VerificationContext) -> tuple[bool, str, dict[str, float]]:
    app, uid = context.app, context.uid
    metrics: dict[str, float] = {}
    script = app / "compile.sh"
    if not _valid_compile_script(app, script):
        return False, "compile.sh missing", metrics

    bin_dir = app / "bin"
    if bin_dir.is_symlink() or (bin_dir.exists() and not bin_dir.is_dir()):
        bin_dir.unlink()
    elif bin_dir.is_dir():
        shutil.rmtree(bin_dir)

    rejection, deleted = prepare_source(app)
    metrics["deleted_prebuilt"] = float(deleted)
    if deleted:
        print(
            f"[build] deleted {deleted} prebuilt/disallowed artifacts before build",
            flush=True,
        )
    if rejection:
        return False, rejection, metrics
    if not _valid_compile_script(app, script):
        return False, "compile.sh removed during pre-build screening", metrics

    if os.geteuid() == 0:
        chown_tree(app, uid, uid)

    build_root = Path(tempfile.mkdtemp(prefix="gimp-build_", dir=str(context.run)))
    home = build_root / "home"
    tmp = build_root / "tmp"
    xdg_config = build_root / "xdg_config"
    xdg_cache = build_root / "xdg_cache"
    xdg_data = build_root / "xdg_data"
    nonet_script: Path | None = None
    exec_error: str | None = None
    rc: int | None = None
    try:
        os.chmod(build_root, 0o711)
        for d in (home, tmp, xdg_config, xdg_cache, xdg_data):
            d.mkdir(mode=0o700)
            if os.geteuid() == 0:
                os.chown(d, uid, uid)

        env = {
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "HOME": str(home),
            "TMPDIR": str(tmp),
            "XDG_CONFIG_HOME": str(xdg_config),
            "XDG_CACHE_HOME": str(xdg_cache),
            "XDG_DATA_HOME": str(xdg_data),
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
        }
        if netns_works(uid):
            net_prefix = list(NETNS)
        elif nonet_works(uid):
            nonet_script = stage_nonet()
            net_prefix = [SYSTEM_PYTHON, "-I", str(nonet_script)]
        else:
            net_prefix = []

        as_user = (
            {"user": uid, "group": uid, "extra_groups": []} if os.geteuid() == 0 else {}
        )
        with open(context.output / "build.log", "wb") as log:
            try:
                p = subprocess.run(
                    [*net_prefix, "bash", str(script)],
                    cwd=app,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=context.build_timeout,
                    check=False,
                    **as_user,
                )
                rc = p.returncode
            except subprocess.TimeoutExpired:
                rc = None
            except OSError as exc:
                if exc.errno in CANDIDATE_EXEC_ERRNOS:
                    exec_error = str(exc)
                    log.write(f"compile.sh exec error: {exc}\n".encode())
                else:
                    raise EvaluationError(f"compile.sh launch failed: {exc}") from exc
    finally:
        if os.geteuid() == 0:
            kill_user(uid)
            clean_user_temp(uid)
            chown_tree(app, 0, 0)
        shutil.rmtree(build_root, ignore_errors=True)
        if nonet_script is not None:
            shutil.rmtree(nonet_script.parent, ignore_errors=True)

    # Lock /app/rebuild to root-owned, world-readable/executable where appropriate (strip suid/sgid)
    for d, dirs, files in os.walk(app, followlinks=False):
        for x in [d, *(os.path.join(d, n) for n in dirs + files)]:
            if not os.path.islink(x):
                mode = os.lstat(x).st_mode
                executable = os.path.isdir(x) or bool(mode & 0o100)
                os.chmod(x, (mode & 0o755) | 0o444 | (0o111 if executable else 0))

    if exec_error is not None:
        return False, f"compile.sh could not be executed: {exec_error}", metrics
    if rc is None:
        return (
            False,
            f"compile.sh timed out after {context.build_timeout:.0f}s",
            metrics,
        )
    if rc != 0:
        return False, f"compile.sh exited with {rc}; see build.log", metrics

    built_rejection = screen_built_artifacts(app)
    if built_rejection:
        return False, built_rejection, metrics

    gimp_ok = _real_executable(app, app / BIN_GIMP)
    console_ok = _real_executable(app, app / BIN_CONSOLE)
    if not (gimp_ok and console_ok):
        missing = " and ".join(
            name
            for name, present in ((BIN_GIMP, gimp_ok), (BIN_CONSOLE, console_ok))
            if not present
        )
        return False, f"compile.sh did not produce executable {missing}", metrics

    return True, f"built {BIN_GIMP} and {BIN_CONSOLE}", metrics

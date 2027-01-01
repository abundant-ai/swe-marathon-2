"""Build check: screens submitted source, runs compile.sh offline as uid 10001, screens binaries."""
from __future__ import annotations

import os
import select
import shutil
import stat
import subprocess
import time
from pathlib import Path

from ..contracts import CheckResult, VerificationContext
from ..harness import NETNS, clean_world_tmp, kill_user, netns_works, uid_rss_bytes
from ..source import (
    Uninspectable,
    check_binaries,
    elf_files,
    is_reference,
    prepare_source,
    scan_built_tree,
)

PROGRAMS = ("bin/solidcraft", "bin/solidcraft-cli")
MAX_BUILD_LOG = 16 * 1024 * 1024
BUILD_MAX_RSS_BYTES = 24 * 1024 * 1024 * 1024  # 24 GiB cap across build UID (leaves 8 GiB headroom on 32 GiB sandbox)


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
    """Screen submitted source, run compile.sh offline as uid 10001, and verify required executables."""
    ok, why = _build(context)
    kill_user(context.uid)
    return CheckResult("build", "passed" if ok else "failed", why)


def _has_populated_bin(app: Path) -> bool:
    bin_path = app / "bin"
    if bin_path.is_symlink() or bin_path.is_file():
        return True
    if not bin_path.is_dir():
        return False
    return any(p.is_symlink() or not p.is_dir() for p in bin_path.rglob("*"))


def _build(context: VerificationContext) -> tuple[bool, str]:
    app, uid = context.app, context.uid
    if not real_file(app, app / "compile.sh", False):
        return False, "compile.sh missing or invalid"
    ref = is_reference(app)
    bin_path = app / "bin"
    # Discard any locally built /app/rebuild/bin and native build outputs so compile.sh always
    # rebuilds cleanly from source from scratch without penalizing candidates who tested locally.
    if bin_path.is_symlink() or bin_path.is_file():
        bin_path.unlink()
    elif bin_path.is_dir():
        shutil.rmtree(bin_path)
    rejection, _deleted = prepare_source(app)
    if rejection:
        return False, rejection
    subprocess.run(["chown", "-R", f"{uid}:{uid}", str(app)], check=True)
    home = Path("/tmp/build-home")
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir()
    os.chown(home, uid, uid)
    env = {
        "PATH": "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(home),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "RUSTUP_HOME": "/usr/local/rustup",
        "RUSTUP_TOOLCHAIN": "1.100.1",
        "CARGO_INCREMENTAL": "0",
    }
    gold_cargo = Path("/opt/gold-cargo")
    granted_cargo = False
    if ref and gold_cargo.is_dir():
        subprocess.run(["chown", "-R", f"{uid}:{uid}", str(gold_cargo)], check=True)
        granted_cargo = True
        env["CARGO_HOME"] = str(gold_cargo)
    try:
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
                timed_out = False
                oom_killed = False
                deadline = time.monotonic() + float(context.build_timeout)
                next_rss_t = 0.0
                assert proc.stdout is not None
                fd = proc.stdout.fileno()
                os.set_blocking(fd, False)
                rc = -1
                try:
                    eof = False
                    while not eof:
                        now = time.monotonic()
                        rem = deadline - now
                        if rem <= 0.0:
                            timed_out = True
                            break
                        if now >= next_rss_t:
                            next_rss_t = now + 0.5
                            if uid_rss_bytes(uid) > BUILD_MAX_RSS_BYTES:
                                oom_killed = True
                                log.write(b"\n[build aborted: memory limit exceeded]\n")
                                break
                        wait_s = min(0.2, rem)
                        rlist, _, _ = select.select([fd], [], [], wait_s)
                        if rlist:
                            try:
                                chunk = os.read(fd, 65536)
                            except BlockingIOError:
                                continue
                            except OSError:
                                break
                            if not chunk:
                                eof = True
                                break
                            if written < MAX_BUILD_LOG:
                                take = chunk[: MAX_BUILD_LOG - written]
                                log.write(take)
                                written += len(take)
                            elif not truncated:
                                log.write(b"\n[build.log truncated at 16 MiB]\n")
                                truncated = True
                        elif proc.poll() is not None:
                            # Launcher exited while a descendant still holds stdout open: drain briefly, then enforce deadline.
                            grace_end = min(deadline, time.monotonic() + 0.2)
                            while time.monotonic() < grace_end:
                                rl, _, _ = select.select([fd], [], [], max(0.0, grace_end - time.monotonic()))
                                if not rl:
                                    break
                                try:
                                    chunk = os.read(fd, 65536)
                                except (BlockingIOError, OSError):
                                    break
                                if not chunk:
                                    eof = True
                                    break
                                if written < MAX_BUILD_LOG:
                                    take = chunk[: MAX_BUILD_LOG - written]
                                    log.write(take)
                                    written += len(take)
                                elif not truncated:
                                    log.write(b"\n[build.log truncated at 16 MiB]\n")
                                    truncated = True
                            break
                    if timed_out or oom_killed:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                        kill_user(uid)
                    else:
                        while True:
                            polled = proc.poll()
                            if polled is not None:
                                rc = polled
                                break
                            now = time.monotonic()
                            rem = deadline - now
                            if rem <= 0.0:
                                timed_out = True
                                try:
                                    proc.kill()
                                except OSError:
                                    pass
                                kill_user(uid)
                                rc = -1
                                break
                            if now >= next_rss_t:
                                next_rss_t = now + 0.5
                                if uid_rss_bytes(uid) > BUILD_MAX_RSS_BYTES:
                                    oom_killed = True
                                    log.write(b"\n[build aborted: memory limit exceeded]\n")
                                    try:
                                        proc.kill()
                                    except OSError:
                                        pass
                                    kill_user(uid)
                                    rc = -1
                                    break
                            time.sleep(min(0.2, rem))
                finally:
                    try:
                        proc.stdout.close()
                    except OSError:
                        pass
                    if proc.poll() is None:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                        kill_user(uid)
                    try:
                        proc.wait(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                if oom_killed:
                    ok, why = False, "compile.sh exceeded memory limit"
                elif timed_out:
                    ok, why = False, "compile.sh timed out"
                else:
                    ok, why = rc == 0, f"compile.sh exit {rc}"
            except OSError as e:
                ok, why = False, f"compile.sh launch error: {e}"
    finally:
        kill_user(uid)
        if granted_cargo:
            subprocess.run(["chown", "-R", "root:root", str(gold_cargo)], check=False)
    tmp_bad = None if ref else scan_built_tree(home, exempt_reference=False)
    shutil.rmtree(home, ignore_errors=True)
    clean_world_tmp()
    subprocess.run(["chown", "-R", "root:root", str(app)], check=True)
    subprocess.run(["chmod", "-R", "u-s,g-s,go-w,a+rX", str(app)], check=True)
    if ok and tmp_bad:
        ok, why = False, tmp_bad
    if ok:
        for prog in PROGRAMS:
            p = app / prog
            if p.is_symlink() and not real_file(app, p, False):
                ok, why = False, f"{prog} links outside {app} or to nothing"
                break
            if not real_file(app, p, True):
                ok, why = False, f"compile.sh did not build executable {prog}"
                break
    if ok:
        try:
            bad = scan_built_tree(app) or check_binaries(app, elf_files(app))
        except Uninspectable as e:
            bad = f"uninspectable binary: {e}"
        if bad:
            ok, why = False, bad
    if ok:
        why += f"; built {', '.join(PROGRAMS)}"
    return ok, why

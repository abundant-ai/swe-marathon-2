"""Deterministic verification of SVG background transparency (`--no-background-color`
vs default opaque background) by rendering SVGs with preserved RGBA alpha and comparing
both white and contrasting dark composites against KiCad-rendered RGBA reference pages,
alongside full CLI stdout/stderr and project file delta parity."""

from __future__ import annotations

import functools
import os
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import recorded as R
from .. import render as REN
from ..contracts import CheckResult, EvaluationError, Test, VerificationContext
from .test_pdf_semantics import (
    PER_RUN_TIMEOUT,
    _check_export_streams,
    _check_project_tree_delta,
    _worker_name,
    _write_fixture,
)

SVG_ALPHA_FAMILY = "sch-svg-alpha"
MAX_SVG_BYTES = 16 << 20
_FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
_EXPECTED_SVGS = ("pdf_sem.svg", "pdf_sem-SubSheet.svg")
_EXPECTED_REL_PATHS = frozenset(f"svg_out/{name}" for name in _EXPECTED_SVGS)
EXPECTED_SVG_STDOUT = (
    "Plotted to '/ref/svg_out/pdf_sem.svg'.\n"
    "Plotted to '/ref/svg_out/pdf_sem-SubSheet.svg'.\n"
    "Done.\n"
)
EXPECTED_SVG_STDERR = ""


@dataclass(frozen=True)
class SvgAlphaCase:
    record: str
    extra_flags: tuple[str, ...]
    ref_prefix: str


SVG_ALPHA_CASES: tuple[SvgAlphaCase, ...] = (
    SvgAlphaCase(
        record="svg_alpha/default_background",
        extra_flags=(),
        ref_prefix="svg_bg",
    ),
    SvgAlphaCase(
        record="svg_alpha/no_background_color",
        extra_flags=("--no-background-color",),
        ref_prefix="svg_nobg",
    ),
)

SVG_ALPHA_TESTS: tuple[Test, ...] = tuple(
    Test(
        record=c.record,
        family=SVG_ALPHA_FAMILY,
        checks=("exit", "stdout", "stderr", "files", "render"),
        seconds=1.0,
    )
    for c in SVG_ALPHA_CASES
)


@functools.lru_cache(maxsize=4)
def _load_svg_reference_pages(ref_prefix: str) -> tuple[np.ndarray, ...]:
    """Load the KiCad-rendered RGBA reference pages for `ref_prefix` (`svg_bg` or `svg_nobg`)."""
    pages: list[np.ndarray] = []
    for idx in (1, 2):
        path = _FIXTURES_DIR / f"{ref_prefix}_page{idx}.png"
        try:
            img = REN.load_png(path.read_bytes())
        except Exception as exc:
            raise EvaluationError(
                f"SVG alpha reference fixture {path.name} unreadable: {exc}"
            ) from exc
        if img.ndim != 3 or img.shape[-1] != 4:
            raise EvaluationError(
                f"SVG alpha reference fixture {path.name} is not RGBA"
            )
        pages.append(img)
    return tuple(pages)


@dataclass(frozen=True)
class _SvgExportRun:
    rc: int | None
    timed_out: bool
    exec_err: str | None
    stdout: bytes
    stderr: bytes
    out_truncated: bool
    err_truncated: bool
    root: str
    home: str
    files_err: str | None
    svgs: dict[str, bytes] | None


def _run_svg_export(
    program: str,
    argv: list[str],
    work_parent: Path,
    uid: int | None,
    gid: int | None,
    deadline: float,
) -> _SvgExportRun:
    """Run one `sch export svg` invocation in an isolated directory and return full
    status, captured streams, project file delta, and exported SVG payloads."""
    left = deadline - time.time()
    if left <= 0:
        return _SvgExportRun(
            None, True, "not run in time", b"", b"", False, False, "", "", None, None
        )

    work = tempfile.mkdtemp(prefix="svgalpha_", dir=work_parent)
    root = os.path.join(work, "p")
    out_dir = os.path.join(root, "svg_out")
    home = os.path.join(work, "home")
    tmp = os.path.join(work, "tmp")
    try:
        os.makedirs(out_dir)
        os.makedirs(home)
        os.makedirs(tmp)
        _write_fixture(Path(root))
        before = R.tree(root, ignore_transient=False)
        for sub in (root, out_dir, home, tmp):
            os.chmod(sub, 0o700)
        if uid is not None and gid is not None:
            os.chmod(work, 0o711)
            for sub in (root, home, tmp):
                R._chown_tree(sub, uid, gid)

        user = _worker_name(uid)
        env = {
            "PATH": f"{os.path.dirname(program)}:/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "USER": user,
            "LOGNAME": user,
            "HOME": home,
            "TMPDIR": tmp,
            "PWD": root,
        }
        p: subprocess.Popen | None = None
        exec_err: str | None = None
        for attempt in range(R.LAUNCH_MAX_RETRIES + 1):
            try:
                p = subprocess.Popen(
                    [program, *argv],
                    cwd=root,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    user=uid,
                    group=gid,
                    extra_groups=[] if uid is not None else None,
                    start_new_session=True,
                )
                break
            except OSError as e:
                if e.errno in R.CANDIDATE_EXEC_ERRNOS:
                    exec_err = str(e)
                    break
                if (
                    e.errno in R.TRANSIENT_LAUNCH_ERRNOS
                    and attempt < R.LAUNCH_MAX_RETRIES
                ):
                    time.sleep(R.LAUNCH_BACKOFF_BASE * (2**attempt))
                    continue
                raise EvaluationError(f"svg_alpha launch failed: {e}") from e

        if p is None:
            return _SvgExportRun(
                None,
                False,
                exec_err or "could not launch candidate",
                b"",
                b"",
                False,
                False,
                root,
                home,
                None,
                None,
            )

        rc: int | None = None
        timed_out = False
        leftover_procs = False
        out_b = b""
        err_b = b""
        out_trunc = False
        err_trunc = False
        try:
            out_b, err_b, out_trunc, err_trunc = R._communicate_bounded(
                p, min(PER_RUN_TIMEOUT, left), R.MAX_STREAM_BYTES
            )
            rc = p.returncode if p.returncode >= 0 else 128 - p.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            if not timed_out and uid is not None and os.geteuid() == 0:
                p.wait()
                if R.detect_leftover_user_procs(uid):
                    leftover_procs = True
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            if uid is not None and os.geteuid() == 0:
                R.kill_user(uid)
                R.clean_user_temp(uid)
                for sub in (root, home, tmp):
                    R._chown_tree(sub, 0, 0)
                os.chmod(work, 0o700)

        if timed_out:
            return _SvgExportRun(
                None, True, "timed out", b"", b"", False, False, root, home, None, None
            )
        if leftover_procs:
            return _SvgExportRun(
                rc,
                False,
                "background process left running",
                out_b,
                err_b,
                out_trunc,
                err_trunc,
                root,
                home,
                None,
                None,
            )
        if rc != 0:
            stderr_tail = err_b.decode("utf-8", errors="replace").strip()[:200]
            return _SvgExportRun(
                rc,
                False,
                f"exit {rc}: {stderr_tail}" if stderr_tail else f"exit {rc}",
                out_b,
                err_b,
                out_trunc,
                err_trunc,
                root,
                home,
                None,
                None,
            )

        if os.path.islink(root) or not os.path.isdir(root):
            return _SvgExportRun(
                rc,
                False,
                "run directory missing or replaced with symlink",
                out_b,
                err_b,
                out_trunc,
                err_trunc,
                root,
                home,
                "run directory missing or replaced with symlink",
                None,
            )

        after = R.tree(root, ignore_transient=False)
        files_err = _check_project_tree_delta(before, after, _EXPECTED_REL_PATHS)
        root_res = Path(root).resolve()
        svgs: dict[str, bytes] = {}
        for name in _EXPECTED_SVGS:
            out_path = Path(out_dir) / name
            try:
                st = os.lstat(out_path)
                resolved = out_path.resolve(strict=True)
                inside = resolved.is_relative_to(root_res)
            except (OSError, RuntimeError):
                return _SvgExportRun(
                    rc,
                    False,
                    f"expected output svg_out/{name} not created",
                    out_b,
                    err_b,
                    out_trunc,
                    err_trunc,
                    root,
                    home,
                    files_err or f"svg_out/{name}: missing",
                    None,
                )
            if not (inside and stat.S_ISREG(st.st_mode)):
                return _SvgExportRun(
                    rc,
                    False,
                    f"output svg_out/{name} is not a regular file",
                    out_b,
                    err_b,
                    out_trunc,
                    err_trunc,
                    root,
                    home,
                    files_err or f"svg_out/{name}: not a regular file",
                    None,
                )
            if st.st_size > MAX_SVG_BYTES:
                return _SvgExportRun(
                    rc,
                    False,
                    f"output svg_out/{name} exceeds {MAX_SVG_BYTES} bytes",
                    out_b,
                    err_b,
                    out_trunc,
                    err_trunc,
                    root,
                    home,
                    files_err,
                    None,
                )
            svgs[name] = resolved.read_bytes()
        return _SvgExportRun(
            rc,
            False,
            None,
            out_b,
            err_b,
            out_trunc,
            err_trunc,
            root,
            home,
            files_err,
            svgs,
        )
    finally:
        if uid is not None and os.geteuid() == 0:
            try:
                R.kill_user(uid)
                R.clean_user_temp(uid)
            except EvaluationError:
                pass
        shutil.rmtree(work, ignore_errors=True)


def test_svg_alpha(context: VerificationContext) -> CheckResult:
    """Run paired `sch export svg` (default opaque background vs `--no-background-color`
    transparent canvas) and compare exit status, streams, project file changes, and RGBA
    renders on both white and contrasting dark backgrounds against KiCad references."""
    program = str(context.app / "bin" / "kicad-cli")
    uid = context.uid if os.geteuid() == 0 else None
    gid = context.gid if os.geteuid() == 0 else None
    passed_cases = 0

    for case in SVG_ALPHA_CASES:
        ref_pages = _load_svg_reference_pages(case.ref_prefix)
        argv = [
            "sch",
            "export",
            "svg",
            *case.extra_flags,
            "-o",
            "svg_out",
            "pdf_sem.kicad_sch",
        ]
        run = _run_svg_export(program, argv, context.work, uid, gid, context.deadline)
        if run.timed_out or run.exec_err is not None or run.svgs is None or run.rc != 0:
            msg = run.exec_err or ("timed out" if run.timed_out else f"exit {run.rc}")
            context.outcomes[case.record] = {
                "exit": (False, msg),
                "stdout": (False, msg),
                "stderr": (False, msg),
                "files": (False, msg),
                "render": (False, msg),
            }
            continue

        stdout_err, stderr_err = _check_export_streams(
            EXPECTED_SVG_STDOUT,
            EXPECTED_SVG_STDERR,
            run.stdout,
            run.stderr,
            run.out_truncated,
            run.err_truncated,
            run.root,
            run.home,
            argv,
        )

        ren_err: str | None = None
        tmp_dir = tempfile.mkdtemp(prefix="svgren_", dir=context.work)
        try:
            for idx, name in enumerate(_EXPECTED_SVGS):
                svg_path = os.path.join(tmp_dir, name)
                with open(svg_path, "wb") as f:
                    f.write(run.svgs[name])
                diff = REN.compare_pages([ref_pages[idx]], svg_path, "svg")
                if diff is not None:
                    ren_err = f"{name}: {diff}"
                    break
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        out = {
            "exit": (True, ""),
            "stdout": (stdout_err is None, stdout_err or ""),
            "stderr": (stderr_err is None, stderr_err or ""),
            "files": (run.files_err is None, run.files_err or ""),
            "render": (ren_err is None, ren_err or ""),
        }
        context.outcomes[case.record] = out
        if all(ok for ok, _ in out.values()):
            passed_cases += 1

    total = len(SVG_ALPHA_CASES)
    return CheckResult(
        "svg_alpha",
        "passed" if passed_cases == total else "failed",
        f"{passed_cases} of {total} schematic SVG background/transparency checks pass",
        {
            "tests": float(total),
            "tests_passed": float(passed_cases),
        },
    )

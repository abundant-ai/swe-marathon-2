#!/usr/bin/env python3
"""Run every case with the gold (twice) and with the submission, and grade the submission.

  grade.py CASES TREE OUT --cand ROOT --gold ROOT --uid UID --jobs N --excluded FILE

CASES holds <family>/<id>/ folders (gen_cases.py): input files, `cmd` (one bash command, run in the
case's working folder with `gmsh` and python3's `gmsh` module from the program under test), `kind`
(cli, py or gui: gui cases get an X display) and, for upstream's own material, `tree` (a folder of
TREE copied into the working folder first). Each run gets the same working folder path
(/work/<id>), a new empty HOME and TMPDIR and one thread.

Phases: gold A (root, `setarch -R` where the sandbox allows `personality(2)`), gold B (root,
address randomization on, so outputs that depend on memory layout show up as unstable), then the
submission (UID, `setarch -R` when enabled). Gold B and
the submission skip cases gold A already rules out (listed, crashing or timing out). A phase's outputs are kept under OUT,
which only root can enter; working folders are removed after each case. Grading (per case):
  - not graded: excluded cases listed in FILE, cases where the gold crashes, times out or exits
    differently in A and B, cases left with no output to compare, and cases that wrote files or
    screenshots of which none is left to compare (never graded on their terminal output alone);
    more than 5 % of a family's gradable cases dropped live voids the grading;
  - the exit code is a gate: a case whose exit code differs from the gold's scores 0;
  - components: the terminal output and every file the gold wrote, minus components listed in FILE
    as excluded for the case and those that differ between A and B (counted as unstable);
  - a component passes when the submission's output matches gold A's or gold B's (compare.py);
    with the exit code right, the case's score is the share of its components that pass.
Family share = mean case score; written to OUT/summary.json with per-case results.jsonl.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing
import os
import platform
import queue
import re
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import INSPECT_UID, NUMERIC_MAX, mask, same_file, same_mesh_render_image  # noqa: E402
from mesh_equiv import (  # noqa: E402
    MESH_EQUIV_EXTS,
    allows_mesh_equivalence,
    allows_mesh_log_equivalence,
    allows_mesh_render_equivalence,
    allows_statreport_equivalence,
    mesh_equivalent,
    mesh_gen_log_equivalent,
    mesh_statreport_equivalent,
    parse_mesh,
)

WORK, HOMES, CTRL, PROBES = (
    Path("/work"), Path("/tmp/case-homes"), Path("/tmp/gmsh-ctrl"), Path("/tmp/gmsh-probes"),
)
_CAND_UID_BASE = 10100         # distinct per-slot candidate UIDs (disjoint from 0, 10001, and INSPECT_UID=10002)
_PY_INVOCATION_RX = re.compile(r"\b(python3(?:\s+-[uEIOsSBb]+)*)\s+([A-Za-z0-9_./-]+\.py)(?=[\s;&|<>)]|$)")
_TREE_PY_CMD_RX = re.compile(
    r"^cd\s+(?P<subpath>\S+)\s+&&\s+(?P<py>python3(?:\s+-[uEIOsSBb]+)*)\s+(?P<script>[A-Za-z0-9_.-]+\.py)(?P<rest>.*)$"
)
_TREE_PROBE_BOOT = (
    "import sys; "
    "pd=sys.argv.pop(1); pp=sys.argv.pop(1); vf=sys.argv.pop(1); "
    "sys.path.insert(0, pd); sys.argv[0]=vf; "
    "exec(compile(open(pp,'rb').read(), vf, 'exec'), {'__name__':'__main__','__file__':vf})"
)
GOLD_TIMEOUT = 300
COMPARE_TIMEOUT = 120          # cap any single candidate file/mesh/image comparison (seconds)
GRADE_MAX_WORKERS = 4          # bound ProcessPoolExecutor RAM on large oracle meshes (64 GB sandbox)
GRADE_BATCH_SIZE = 128         # recycle whole pools between batches (avoids Python 3.13 max_tasks_per_child hang)
CRASH = {"124", "134", "137", "139", "-9", "-6", "-11"}
MAX_UNSTABLE = 0.03            # more unstable components than this voids the grading
MAX_UNSTABLE_NO_SETARCH = 0.15 # allowance when sandbox blocks setarch -R (ASLR across gold A/B/C)
MAX_DROPPED = 0.05             # nor more than this share of a family's cases dropped live
FAMILY_ALIAS = {}              # family name in CASES -> reported family
CAND_FSIZE = 4 * 2**30         # largest file the submission may write
NETNS = ["unshare", "--user", "--map-current-user", "--net", "--"]   # as harness.NETNS
NETNS_ON = False                # set by --netns
NONET_ON = False                # set by --nonet (seccomp fallback when unshare --net unavailable)
SETARCH_ON = True               # probed in main(): disabled when the sandbox refuses setarch -R
CAND_CASE_BYTES = 6 * 2**30    # outputs kept per submission case
DISPLAYS = 110
CASE_DISPLAY_MIN = DISPLAYS + 100
CASE_DISPLAY_MAX = 30000
XVFB_RETRIES = 5
_DISPLAY_LOCK = threading.Lock()
_NEXT_DISPLAY = CASE_DISPLAY_MIN
_GUI_SESSION_PREFIX = "python3 gui_session.py steps.json -- "
_MAX_RC_LOG_BYTES = 65536
_MAX_DIFF_BYTES = 256 * 1024
_SPLIT_PART_RX = re.compile(r"^(?P<stem>.+)_(?P<pid>\d+)(?P<ext>\.[^./]+)$")
_MAX_SPLIT_PARTS = 32


class GradingError(Exception):
    pass


class _CompareTimeout(Exception):
    pass


_WORKER_OUT: Path | None = None
_WORKER_EXCLUDED: dict | None = None


def _run_with_alarm(seconds: int, fn: Callable[[], bool]) -> bool:
    """Run a comparison with a per-call SIGALRM guard (no-op off the main thread)."""
    if (
        seconds <= 0
        or threading.current_thread() is not threading.main_thread()
        or not hasattr(signal, "SIGALRM")
    ):
        return fn()

    def _on_alarm(_signum: int, _frame: object) -> None:
        raise _CompareTimeout

    prev_handler = signal.signal(signal.SIGALRM, _on_alarm)
    prev_alarm = signal.alarm(seconds)
    try:
        return fn()
    except _CompareTimeout:
        return False
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)
        if prev_alarm > 0:
            signal.alarm(prev_alarm)


def _file_sha256(path: Path) -> bytes | None:
    try:
        h = hashlib.sha256()
        with path.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                h.update(chunk)
        return h.digest()
    except OSError:
        return None


def _unique_gold_paths(paths: list[Path]) -> list[Path]:
    """Deduplicate byte-identical gold outputs (goldA/goldB/goldC) before slow comparisons."""
    if len(paths) <= 1:
        return list(paths)
    unique: list[Path] = []
    seen: set[bytes] = set()
    for p in paths:
        digest = _file_sha256(p)
        if digest is None:
            unique.append(p)
        elif digest not in seen:
            seen.add(digest)
            unique.append(p)
    return unique


def _init_grade_worker(out: Path, excluded: dict) -> None:
    global _WORKER_OUT, _WORKER_EXCLUDED
    _WORKER_OUT = out
    _WORKER_EXCLUDED = excluded


def _grade_case_worker(c: Path) -> dict:
    assert _WORKER_OUT is not None and _WORKER_EXCLUDED is not None
    return grade_case(c, _WORKER_OUT, _WORKER_EXCLUDED)


def _grade_all_cases(todo: list[Path], out: Path, excluded: dict, jobs: int) -> list[dict]:
    """Grade all cases across worker processes (pure-Python comparisons are CPU/GIL-bound)."""
    t0 = time.monotonic()
    workers = min(jobs, GRADE_MAX_WORKERS)
    if workers > 1 and len(todo) > 1:
        mp_ctx = multiprocessing.get_context("spawn")
        results: list[dict] = []
        for start in range(0, len(todo), GRADE_BATCH_SIZE):
            batch = todo[start : start + GRADE_BATCH_SIZE]
            with ProcessPoolExecutor(
                max_workers=workers,
                mp_context=mp_ctx,
                initializer=_init_grade_worker,
                initargs=(out, excluded),
            ) as ex:
                results.extend(ex.map(_grade_case_worker, batch, chunksize=1))
    else:
        results = [grade_case(c, out, excluded) for c in todo]
    print(f"grading: {len(todo)} cases in {time.monotonic() - t0:.0f} s (workers={workers})", flush=True)
    return results


def _next_display() -> int:
    """Allocate a fresh X display number, wrapping cleanly without immediate reuse."""
    global _NEXT_DISPLAY
    with _DISPLAY_LOCK:
        disp = _NEXT_DISPLAY
        _NEXT_DISPLAY = CASE_DISPLAY_MIN if disp >= CASE_DISPLAY_MAX else disp + 1
        return disp


def _read_tail(path: Path, limit: int = 1000) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return text[-limit:] if len(text) > limit else text


def _write_xauth(path: Path, disp: int, cookie: str, uid: int | None = None) -> None:
    """Write a single-display MIT-MAGIC-COOKIE-1 Xauthority file without following symlinks."""
    path.unlink(missing_ok=True)
    r = subprocess.run(["xauth", "-q", "-f", str(path), "add", f":{disp}", ".", cookie],
                       capture_output=True, text=True, timeout=15)
    if r.returncode != 0:
        raise GradingError(f"xauth failed for :{disp}: {r.stderr.strip()}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fchmod(fd, 0o600)
        if uid is not None:
            os.fchown(fd, uid, uid)
    finally:
        os.close(fd)


def _start_xvfb(disp: int, auth_file: Path) -> subprocess.Popen:
    """Start one authenticated Xvfb display (no -ac) and wait until it answers."""
    Path(f"/tmp/.X{disp}-lock").unlink(missing_ok=True)
    Path(f"/tmp/.X11-unix/X{disp}").unlink(missing_ok=True)
    err_path = auth_file.parent / f"{auth_file.name}.stderr"
    err_path.unlink(missing_ok=True)
    p: subprocess.Popen | None = None
    try:
        with open(err_path, "wb") as err_f:
            p = subprocess.Popen(
                ["Xvfb", f":{disp}", "-screen", "0", "1600x1000x24", "-nolisten", "tcp",
                 "-noreset", "-auth", str(auth_file)],
                stdout=subprocess.DEVNULL, stderr=err_f,
            )
        deadline = time.monotonic() + 60
        xenv = {"PATH": "/usr/bin:/bin", "XAUTHORITY": str(auth_file)}
        while True:
            if p.poll() is not None:
                raise GradingError(f"Xvfb :{disp} exited with {p.returncode}")
            if Path(f"/tmp/.X11-unix/X{disp}").exists() and subprocess.run(
                    ["xdpyinfo", "-display", f":{disp}"], env=xenv,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=20, check=False).returncode == 0:
                return p
            if time.monotonic() > deadline:
                raise GradingError(f"Xvfb :{disp} did not answer within 60 s")
            time.sleep(0.15)
    except (GradingError, subprocess.TimeoutExpired) as e:
        if p is not None:
            _stop_xvfb(p, disp)
        detail = _read_tail(err_path)
        msg = f"{e} (stderr: {detail})" if detail else str(e)
        raise GradingError(msg) from e
    finally:
        err_path.unlink(missing_ok=True)


def _stop_xvfb(p: subprocess.Popen, disp: int) -> None:
    if p.poll() is None:
        try:
            p.terminate()
        except ProcessLookupError:
            pass
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                p.kill()
            except ProcessLookupError:
                pass
            p.wait()
    Path(f"/tmp/.X{disp}-lock").unlink(missing_ok=True)
    Path(f"/tmp/.X11-unix/X{disp}").unlink(missing_ok=True)


def _kill_all_xvfb(timeout: float = 5.0) -> None:
    """Kill all running Xvfb processes and wait until none remain."""
    subprocess.run(["pkill", "-KILL", "-x", "Xvfb"], check=False)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if subprocess.run(["pgrep", "-x", "Xvfb"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, check=False).returncode != 0:
            break
        time.sleep(0.05)


def _start_xvfb_with_retry(
    auth_dir: Path,
    cand_auth: Path | None = None,
    prefix: str = "srv",
    retries: int = XVFB_RETRIES,
    alloc_display: Callable[[], int] | None = None,
    ctrl_auth: Path | None = None,
    ctrl_uid: int | None = None,
) -> tuple[subprocess.Popen, int, Path]:
    """Start an authenticated Xvfb on a fresh display, retrying with new display numbers on transient failure."""
    pick = alloc_display or _next_display
    last_err: GradingError | None = None
    attempts = max(1, retries)
    for attempt in range(attempts):
        disp = pick()
        cookie = secrets.token_hex(16)
        server_auth = auth_dir / f"{prefix}_{disp}.xauth"
        try:
            _write_xauth(server_auth, disp, cookie)
            if cand_auth is not None:
                _write_xauth(cand_auth, disp, cookie)
            if ctrl_auth is not None:
                _write_xauth(ctrl_auth, disp, cookie, uid=ctrl_uid)
            proc = _start_xvfb(disp, server_auth)
            return proc, disp, server_auth
        except GradingError as e:
            server_auth.unlink(missing_ok=True)
            last_err = e
            if attempt + 1 < attempts:
                time.sleep(0.3 * (attempt + 1))
    if cand_auth is not None:
        cand_auth.unlink(missing_ok=True)
    if ctrl_auth is not None:
        ctrl_auth.unlink(missing_ok=True)
    assert last_err is not None
    raise last_err


def cases(root: Path) -> list[Path]:
    return sorted(p for f in sorted(root.iterdir()) if f.is_dir() for p in f.iterdir() if (p / "cmd").is_file())


def cid(c: Path) -> str:
    return f"{c.parent.name}__{c.name}"


def start_displays(n: int, auth_dir: Path) -> tuple[list[tuple[subprocess.Popen, int]], dict[int, Path]]:
    """Start n pooled authenticated Xvfb displays (used for trusted gold phases)."""
    _kill_all_xvfb()
    procs: list[tuple[subprocess.Popen, int]] = []
    auths: dict[int, Path] = {}
    try:
        for _ in range(n):
            proc, d, af = _start_xvfb_with_retry(auth_dir, prefix="gold")
            auths[d] = af
            procs.append((proc, d))
    except Exception:
        stop_displays(procs)
        raise
    return procs, auths


def stop_displays(procs: list[tuple[subprocess.Popen, int]]) -> None:
    for p, d in procs:
        _stop_xvfb(p, d)


def chown_tree(root: Path, uid: int, gid: int | None = None) -> None:
    """Give a freshly copied, root-owned tree to uid: bottom-up through directory descriptors, the
    top last, so no path root follows ever passes through a directory uid already owns."""
    for _, dirnames, filenames, dfd in os.fwalk(root, topdown=False, follow_symlinks=False):
        for n in dirnames + filenames:
            os.chown(n, uid, uid if gid is None else gid, dir_fd=dfd, follow_symlinks=False)
    os.chown(root, uid, uid if gid is None else gid, follow_symlinks=False)


def _snapshot_files(w: Path) -> set[str]:
    """Record relative paths of all regular files under w without following symlinks."""
    found: set[str] = set()
    for dirpath, _, filenames, dfd in os.fwalk(w, follow_symlinks=False):
        for n in filenames:
            try:
                st = os.lstat(n, dir_fd=dfd)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                found.add(str(Path(dirpath).relative_to(w) / n))
    return found


def collect(w: Path, since: float, dst: Path, limit: int | None,
            initial_files: set[str] | None = None) -> None:
    """Copy every regular file under w changed since `since`, and record deleted/renamed-away
    staged input files. Walked through directory descriptors without following symlinks."""
    total = 0
    present_entries: set[str] = set()
    truncated = False
    for dirpath, dirnames, filenames, dfd in os.fwalk(w, follow_symlinks=False):   # lazily: dfd lives one step
        rel_dir = Path(dirpath).relative_to(w)
        for d in dirnames:
            present_entries.add(str(rel_dir / d))
        for n in sorted(filenames):
            rel_s = str(rel_dir / n)
            present_entries.add(rel_s)
            if truncated:
                continue
            try:
                fd = os.open(n, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
            except OSError:
                continue
            with os.fdopen(fd, "rb") as fi:
                st = os.fstat(fi.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_mtime < since or n.endswith(".gcda"):
                    continue
                total += st.st_size
                if limit is not None and total > limit:
                    (dst / "TRUNCATED").write_text("outputs over the size limit\n")
                    truncated = True
                    continue
                rel = rel_dir / n
                (dst / "files" / rel.parent).mkdir(parents=True, exist_ok=True)
                with open(dst / "files" / rel, "wb") as fo:
                    shutil.copyfileobj(fi, fo)
    if initial_files is not None and not truncated:
        deleted = sorted(initial_files - present_entries)
        if deleted:
            (dst / "deleted").write_text("\n".join(deleted) + "\n", encoding="utf-8", errors="replace")


def stage_gmsh_wrapper() -> Path:
    """Create a root-owned wrapper for $GMSH that records every invocation's exit code in
    $GMSH_RC_LOG without altering argv[0], environment, stdout, stderr, or exit status."""
    d = Path(tempfile.mkdtemp(prefix="gmsh-wrap_", dir="/tmp"))
    os.chmod(d, 0o755)
    p = d / "gmsh"
    p.write_text(
        "#!/bin/sh\n"
        "_r=\"$GMSH_REAL\"\n"
        "_l=\"$GMSH_RC_LOG\"\n"
        "(unset GMSH_REAL GMSH_RC_LOG; exec \"$_r\" \"$@\")\n"
        "_rc=$?\n"
        "[ -n \"$_l\" ] && printf '%s\\n' \"$_rc\" >> \"$_l\" 2>/dev/null || true\n"
        "exit \"$_rc\"\n"
    )
    os.chmod(p, 0o755)
    return p


def _collect_rc_log(rc_log: Path, dst: Path) -> None:
    """Safely read a per-case multi-invocation exit-code log (without following symlinks)."""
    try:
        fd = os.open(rc_log, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return
    try:
        with os.fdopen(fd, "rb") as fi:
            st = os.fstat(fi.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_RC_LOG_BYTES:
                return
            lines = [ln.strip() for ln in fi.read().decode("utf-8", "replace").splitlines() if ln.strip()]
    except OSError:
        return
    if len(lines) >= 2:
        (dst / "gmsh_rcs").write_text("\n".join(lines) + "\n")


def stage_api(tag: str, prog: Path, stock_py: Path) -> Path:
    """A root-owned folder with only the stock gmsh.py and a link to the program's API library:
    the PYTHONPATH of every case, so nothing else of the program's lib/ shadows Python modules."""
    d = Path(tempfile.mkdtemp(prefix=f"gmsh-api-{tag}_", dir="/tmp"))   # a new, unguessable name: nothing planted
    os.chmod(d, 0o755)                                       # in /tmp can stand in its way
    shutil.copy(stock_py, d / "gmsh.py")
    os.chmod(d / "gmsh.py", 0o644)
    (d / "libgmsh.so.4.15").symlink_to(prog / "lib/libgmsh.so.4.15")
    return d


def stage_nonet_script() -> Path:
    """Copy nonet.py into a root-owned, world-readable temp folder so uid 10001 can run it."""
    d = Path(tempfile.mkdtemp(prefix="gmsh-nonet_", dir="/tmp"))
    os.chmod(d, 0o755)
    p = d / "nonet.py"
    shutil.copyfile(Path(__file__).with_name("nonet.py"), p)
    os.chmod(p, 0o644)
    return p


def case_cmd(script: str, uid: int | None, aslr: bool, netns: bool | None = None,
             setarch: bool | None = None, nonet_script: Path | None = None) -> list[str]:
    cmd = ["/bin/bash", "-c", script]
    if not aslr and (SETARCH_ON if setarch is None else setarch):
        cmd = ["/usr/bin/setarch", platform.machine(), "-R", *cmd]
    if uid is not None:
        if NETNS_ON if netns is None else netns:   # no network: a namespace of its own (harness.NETNS)
            cmd = [*NETNS, *cmd]
        elif nonet_script is not None:             # seccomp fallback when unshare --net is unavailable
            cmd = [sys.executable, "-I", str(nonet_script), *cmd]
        # file size and core limits (prlimit: no preexec_fn in a threaded grader)
        cmd = ["/usr/bin/prlimit", f"--fsize={CAND_FSIZE}", "--core=0", "--", *cmd]
    return cmd


def setarch_works(uid: int | None = None, netns: bool = False, nonet_script: Path | None = None) -> bool:
    """Whether `setarch -R` succeeds under the phase's wrappers (some sandboxes block personality(2))."""
    cmd = case_cmd("true", uid, aslr=False, netns=netns, setarch=True, nonet_script=nonet_script)
    kw = dict(user=uid, group=uid, extra_groups=[]) if uid is not None else {}
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=15, **kw)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _chmod_ro_tree(root: Path, case_uid: int | None) -> None:
    """Lock down a staged verifier-probe tree so it is owned by root and read-only to the candidate
    (0550/0440 root:case_uid when running as root; 0555/0444 when non-root)."""
    is_root = os.geteuid() == 0
    for dp, dns, fns in os.walk(root, topdown=False):
        p = Path(dp)
        for fn in fns:
            fp = p / fn
            if is_root and case_uid is not None:
                os.lchown(fp, 0, case_uid)
                os.chmod(fp, 0o440)
            else:
                os.chmod(fp, 0o444)
        if is_root and case_uid is not None:
            os.lchown(p, 0, case_uid)
            os.chmod(p, 0o550)
        else:
            os.chmod(p, 0o555)


def _cleanup_probe_dir(probe_dir: Path | None) -> None:
    if probe_dir is None or not probe_dir.exists():
        return
    for dp, _, _ in os.walk(probe_dir, topdown=True):
        try:
            os.chmod(dp, 0o700)
        except OSError:
            pass
    shutil.rmtree(probe_dir, ignore_errors=True)


def _stage_probes(
    c: Path, tree: Path, i: str, suffix: str, w: Path, script: str, case_uid: int | None,
) -> tuple[Path | None, str, set[str]]:
    """Stage shipped verifier `.py` probe scripts outside candidate-owned `w` inside a root-owned
    read-only directory (`PROBES/<case>`), returning `(probe_dir, rewritten_script, excluded_rel_paths)`.
    Applies identically to gold and candidate so working-directory contents stay identical."""
    # Case A: tree-backed upstream Python script (`cd <subpath> && python3 <script.py> ...`)
    m_tree = _TREE_PY_CMD_RX.match(script)
    if m_tree and (c / "tree").is_file():
        subpath = m_tree.group("subpath")
        script_name = m_tree.group("script")
        src_dir = tree / subpath
        if (src_dir / script_name).is_file():
            PROBES.mkdir(parents=True, exist_ok=True)
            if os.geteuid() == 0:
                os.chown(PROBES, 0, 0)
            os.chmod(PROBES, 0o711)
            probe_dir = PROBES / f"{i}{suffix}"
            _cleanup_probe_dir(probe_dir)
            dst_sub = probe_dir / subpath
            dst_sub.mkdir(parents=True, exist_ok=True)
            excluded: set[str] = set()
            for pf in sorted(src_dir.glob("*.py")):
                if pf.is_file() and not pf.is_symlink():
                    shutil.copyfile(pf, dst_sub / pf.name)
                    excluded.add(f"{subpath}/{pf.name}")
            _chmod_ro_tree(probe_dir, case_uid)
            vf = str(w / subpath / script_name)
            rewritten = (
                f"cd {shlex.quote(subpath)} && {m_tree.group('py')} -c {shlex.quote(_TREE_PROBE_BOOT)} "
                f"{shlex.quote(str(dst_sub))} {shlex.quote(str(dst_sub / script_name))} "
                f"{shlex.quote(vf)}{m_tree.group('rest')}"
            )
            return probe_dir, rewritten, excluded

    # Case B: shipped `.py` probe(s) directly inside case directory `c`
    matches = list(_PY_INVOCATION_RX.finditer(script))
    case_py_targets = [m.group(2) for m in matches if (c / m.group(2)).is_file()]
    if not case_py_targets:
        return None, script, set()
    PROBES.mkdir(parents=True, exist_ok=True)
    if os.geteuid() == 0:
        os.chown(PROBES, 0, 0)
    os.chmod(PROBES, 0o711)
    probe_dir = PROBES / f"{i}{suffix}"
    _cleanup_probe_dir(probe_dir)
    probe_dir.mkdir(parents=True, exist_ok=True)
    excluded = set()
    for pf in sorted(c.rglob("*.py")):
        if pf.is_file() and not pf.is_symlink():
            rel = pf.relative_to(c)
            dst_p = probe_dir / rel
            dst_p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(pf, dst_p)
            excluded.add(rel.as_posix())
    _chmod_ro_tree(probe_dir, case_uid)

    def _sub_py(m: re.Match[str]) -> str:
        rel_s = m.group(2)
        if (probe_dir / rel_s).is_file():
            return f"{m.group(1)} {shlex.quote(str(probe_dir / rel_s))}"
        return m.group(0)

    return probe_dir, _PY_INVOCATION_RX.sub(_sub_py, script), excluded


def run_case(c: Path, tree: Path, out: Path, prog: Path, uid: int | None, timeout: float,
             displays: queue.Queue, aslr: bool = False, pydir: Path | None = None,
             gold_auths: dict[int, Path] | None = None, auth_dir: Path | None = None,
             nonet_script: Path | None = None, gmsh_wrapper: Path | None = None,
             uid_slots: queue.Queue | None = None) -> None:
    i = cid(c)
    case_uid = uid_slots.get() if uid_slots is not None else uid
    suffix = f"_{secrets.token_hex(6)}" if case_uid is not None else ""
    w, home = WORK / f"{i}{suffix}", HOMES / f"{i}{suffix}"
    probe_dir: Path | None = None
    try:
        for d in (w, home):
            shutil.rmtree(d, ignore_errors=True)
        kind = (c / "kind").read_text().strip()
        script = (c / "cmd").read_text().strip()
        # Exclude gui_session.py and steps.json from w for BOTH gold and candidate runs so FLTK's
        # File Chooser sees the exact same file list on both sides. When running as root for an
        # unprivileged submission, also isolate driver credentials and shots under 0711 CTRL.
        is_gui_session = (
            kind == "gui"
            and script.startswith(_GUI_SESSION_PREFIX)
            and (c / "gui_session.py").is_file()
            and (c / "steps.json").is_file()
        )
        isolated_gui = is_gui_session and case_uid is not None and os.geteuid() == 0
        ignore_pats = ["cmd", "kind", "tree"]
        if is_gui_session:
            ignore_pats.extend(["gui_session.py", "steps.json"])
        exec_script = script
        excluded_probes: set[str] = set()
        if not is_gui_session:
            probe_dir, exec_script, excluded_probes = _stage_probes(c, tree, i, suffix, w, script, case_uid)
        shutil.copytree(c, w, symlinks=True, ignore=shutil.ignore_patterns(*ignore_pats))
        if (c / "tree").is_file():
            b = (c / "tree").read_text().strip()
            shutil.copytree(tree / b, w / b, symlinks=True, dirs_exist_ok=True)
        for rel_p in excluded_probes:
            (w / rel_p).unlink(missing_ok=True)
        initial_files = _snapshot_files(w)
        (home / "tmp").mkdir(parents=True)
        if case_uid is not None:
            # Keep home and w owned by root:root 0700 while waiting for displays and writing .Xauthority
            # so no lingering candidate process can swap .Xauthority for a symlink before chown.
            os.chmod(w, 0o700)
            os.chmod(home, 0o700)
        dst = out / i
        dst.mkdir(parents=True)
        rc_log: Path | None = None
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "GMSH": str(prog / "bin/gmsh"), "HOME": str(home),
               "TMPDIR": str(home / "tmp"), "OMP_NUM_THREADS": "1", "PYTHONPATH": str(pydir or prog / "lib"),
               "LIBGL_ALWAYS_SOFTWARE": "1", "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}
        if kind == "cli" and gmsh_wrapper is not None:
            rc_log = home / ".gmsh_rc_log"
            env["GMSH"] = str(gmsh_wrapper)
            env["GMSH_REAL"] = str(prog / "bin/gmsh")
            env["GMSH_RC_LOG"] = str(rc_log)
        slot = displays.get() if kind == "gui" else None
        case_xvfb: subprocess.Popen | None = None
        actual_disp: int | None = None
        server_auth: Path | None = None
        ctrl_dir: Path | None = None
        shot_dir: Path | None = None
        try:
            try:
                if slot is not None:
                    if case_uid is not None:
                        # Per-case authenticated Xvfb (no -ac, fresh MIT-MAGIC-COOKIE-1) on a fresh display
                        # number so concurrent candidate cases cannot access each other's displays and
                        # teardown never races with immediate display-number reuse.
                        cand_auth = home / ".Xauthority"
                        ctrl_auth: Path | None = None
                        if isolated_gui:
                            CTRL.mkdir(parents=True, exist_ok=True)
                            if os.geteuid() == 0:
                                os.chown(CTRL, 0, 0)
                            os.chmod(CTRL, 0o711)
                            ctrl_dir = Path(tempfile.mkdtemp(prefix=f"{i}_", dir=CTRL))
                            os.chmod(ctrl_dir, 0o700)
                            shot_dir = ctrl_dir / "shots"
                            shot_dir.mkdir(mode=0o700)
                            driver_home = ctrl_dir / "home"
                            driver_home.mkdir(mode=0o700)
                            ctrl_auth = ctrl_dir / "ctrl.xauth"
                        elif is_gui_session:
                            shot_dir = dst / "_shots"
                            shot_dir.mkdir(mode=0o700)
                        xvfb_kw: dict = {"cand_auth": cand_auth, "prefix": "srv"}
                        if ctrl_auth is not None:
                            xvfb_kw["ctrl_auth"] = ctrl_auth
                            xvfb_kw["ctrl_uid"] = INSPECT_UID
                        case_xvfb, actual_disp, server_auth = _start_xvfb_with_retry(
                            auth_dir or dst, **xvfb_kw,
                        )
                        if isolated_gui and ctrl_dir is not None:
                            chown_tree(ctrl_dir, INSPECT_UID)
                        env["DISPLAY"] = f":{actual_disp}"
                        env["XAUTHORITY"] = str(cand_auth)
                    else:
                        if gold_auths and slot in gold_auths:
                            actual_disp = slot
                            env["DISPLAY"] = f":{actual_disp}"
                            env["XAUTHORITY"] = str(gold_auths[actual_disp])
                        else:
                            # Fresh per-case authenticated Xvfb for gold too so a dead Xvfb or stuck
                            # modifier/window from one GUI session can never poison subsequent cases.
                            case_xvfb, actual_disp, server_auth = _start_xvfb_with_retry(
                                auth_dir or dst, prefix="gold",
                            )
                            env["DISPLAY"] = f":{actual_disp}"
                            env["XAUTHORITY"] = str(server_auth)
                        if is_gui_session:
                            shot_dir = dst / "_shots"
                            shot_dir.mkdir(mode=0o700)
                if case_uid is not None:
                    chown_tree(w, case_uid)
                    chown_tree(home, case_uid)
                if is_gui_session and shot_dir is not None:
                    child_script = script[len(_GUI_SESSION_PREFIX):]
                    child_argv = case_cmd(child_script, case_uid, aslr, nonet_script=nonet_script)
                    if isolated_gui and ctrl_dir is not None:
                        cmd = [
                            sys.executable, "-I", str(c / "gui_session.py"),
                            "--child-uid", str(case_uid),
                            "--driver-uid", str(INSPECT_UID),
                            "--shot-dir", str(shot_dir),
                            "--ctrl-xauth", str(ctrl_dir / "ctrl.xauth"),
                            "--driver-log", str(dst / "driver.log"),
                            str(c / "steps.json"), "--", *child_argv,
                        ]
                        kw = {}
                    else:
                        cmd = [
                            sys.executable, "-I", str(c / "gui_session.py"),
                            "--shot-dir", str(shot_dir),
                            *(["--driver-log", str(dst / "driver.log")] if case_uid is None else []),
                            str(c / "steps.json"), "--", *child_argv,
                        ]
                        kw = dict(user=case_uid, group=case_uid, extra_groups=[]) if case_uid is not None else {}
                else:
                    cmd = case_cmd(exec_script, case_uid, aslr, nonet_script=nonet_script)
                    kw = dict(user=case_uid, group=case_uid, extra_groups=[]) if case_uid is not None else {}
                since = time.time() - 1
                t0 = time.time()
                with open(dst / "log", "wb") as log:
                    p = subprocess.Popen(cmd, cwd=w, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                         start_new_session=True, **kw)
                    try:
                        rc = p.wait(timeout=timeout)
                    except subprocess.TimeoutExpired:
                        rc = 124
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    p.wait()
            finally:
                if uid_slots is not None and case_uid is not None and os.geteuid() == 0:
                    subprocess.run(["pkill", "-KILL", "-u", str(case_uid)], check=False)
                if case_xvfb is not None and actual_disp is not None:
                    _stop_xvfb(case_xvfb, actual_disp)
                if server_auth is not None:
                    server_auth.unlink(missing_ok=True)
                if slot is not None:
                    displays.put(slot)
            (dst / "rc").write_text(f"{rc}\n")
            (dst / "time").write_text(f"{time.time() - t0:.3f}\n")
            if rc_log is not None:
                _collect_rc_log(rc_log, dst)
            collect(w, since, dst, CAND_CASE_BYTES if case_uid is not None else None, initial_files=initial_files)
            if shot_dir is not None and shot_dir.is_dir():
                (dst / "files").mkdir(parents=True, exist_ok=True)
                for sf in sorted(shot_dir.iterdir()):
                    if sf.is_file() and not sf.is_symlink():
                        shutil.copyfile(sf, dst / "files" / sf.name)
        finally:
            if ctrl_dir is not None:
                shutil.rmtree(ctrl_dir, ignore_errors=True)
            elif shot_dir is not None:
                shutil.rmtree(shot_dir, ignore_errors=True)
            _cleanup_probe_dir(probe_dir)
            shutil.rmtree(w, ignore_errors=True)
            shutil.rmtree(home, ignore_errors=True)
    finally:
        if uid_slots is not None and case_uid is not None:
            uid_slots.put(case_uid)


def _allocate_candidate_uids(base_uid: int, jobs: int) -> list[int]:
    """Allocate `jobs` distinct candidate UIDs disjoint from root (0) and `INSPECT_UID` (10002)."""
    start = max(_CAND_UID_BASE, base_uid + 100)
    uids: list[int] = []
    u = start
    while len(uids) < max(1, jobs):
        if u not in (0, INSPECT_UID):
            uids.append(u)
        u += 1
    return uids


def phase(tag: str, todo: list[Path], tree: Path, out: Path, prog: Path, uid: int | None, jobs: int,
          timeouts: dict[str, float], aslr: bool = False, stock_py: Path = Path("/data/api/gmsh.py"),
          nonet_script: Path | None = None) -> None:
    out.mkdir(parents=True, exist_ok=False)
    os.chmod(out, 0o700)
    WORK.mkdir(exist_ok=True)
    os.chmod(WORK, 0o711)
    HOMES.mkdir(exist_ok=True)
    os.chmod(HOMES, 0o711)
    CTRL.mkdir(exist_ok=True)
    os.chmod(CTRL, 0o711)
    PROBES.mkdir(exist_ok=True)
    os.chmod(PROBES, 0o711)
    pydir = stage_api(out.name, prog, stock_py)
    gmsh_wrapper = stage_gmsh_wrapper()
    auth_dir = Path(tempfile.mkdtemp(prefix=f"gmsh-xauth-{out.name}_", dir="/run" if Path("/run").is_dir() else "/tmp"))
    os.chmod(auth_dir, 0o700)
    xs: list[tuple[subprocess.Popen, int]] = []
    gold_auths: dict[int, Path] = {}
    displays: queue.Queue = queue.Queue()
    _kill_all_xvfb()
    for i in range(jobs):
        displays.put(i)
    slot_uids: list[int] = []
    uid_slots: queue.Queue | None = None
    if uid is not None and os.geteuid() == 0:
        slot_uids = _allocate_candidate_uids(uid, jobs)
        for su in slot_uids:
            ok_v4 = ok_v6 = False
            for tool in ("iptables", "ip6tables"):
                try:
                    r = subprocess.run(
                        [tool, "-A", "OUTPUT", "!", "-o", "lo", "-m", "owner", "--uid-owner", str(su), "-j", "REJECT"],
                        capture_output=True, text=True,
                    )
                    if tool == "iptables":
                        ok_v4 = r.returncode == 0
                    else:
                        ok_v6 = r.returncode == 0
                except FileNotFoundError:
                    pass
            if not (NETNS_ON or NONET_ON or (ok_v4 and ok_v6)):
                raise GradingError(f"cannot cut network for candidate slot uid {su}")
        uid_slots = queue.Queue()
        for su in slot_uids:
            uid_slots.put(su)
    t0 = time.time()
    try:
        ex = ThreadPoolExecutor(jobs)
        try:
            futs = [ex.submit(run_case, c, tree, out, prog, uid, timeouts[cid(c)], displays, aslr, pydir,
                              gold_auths, auth_dir, nonet_script, gmsh_wrapper, uid_slots) for c in todo]
            for f in futs:
                f.result()
        except BaseException:
            ex.shutdown(wait=True, cancel_futures=True)
            raise
        else:
            ex.shutdown(wait=True)
    finally:
        if uid is not None and os.geteuid() == 0:
            for su in ({uid, *slot_uids}):
                subprocess.run(["pkill", "-KILL", "-u", str(su)], check=False)
        stop_displays(xs)
        shutil.rmtree(auth_dir, ignore_errors=True)
        shutil.rmtree(pydir, ignore_errors=True)
        shutil.rmtree(gmsh_wrapper.parent, ignore_errors=True)
    print(f"{tag}: {len(todo)} cases in {time.time() - t0:.0f} s", flush=True)


def outputs(run: Path) -> dict[str, Path]:
    d = run / "files"
    out = {str(p.relative_to(d)): p for p in d.rglob("*") if p.is_file() and not p.is_symlink()} if d.is_dir() else {}
    out["<log>"] = run / "log"
    if (run / "deleted").is_file():
        out["<deleted>"] = run / "deleted"
    if (run / "gmsh_rcs").is_file():
        out["<gmsh_rcs>"] = run / "gmsh_rcs"
    return out


def read(p: Path) -> str:
    try:
        return p.read_text().strip()
    except OSError:
        return ""


_DRIVER_LOG_LINE = re.compile(
    r"^(?:"
    r"window (?:found|missing)|"
    r"geometry \d+ \d+|"
    r"\d+ \{.*\}|"
    r"\d+ gmsh exited rc=-?\d+|"
    r"\d+ shot failed \(.*\): rc=-?\d+|"
    r"xdotool err \(.*\): rc=-?\d+|"
    r"gmsh rc -?\d+|"
    r"teardown (?:clean|exited|forced_sigterm|forced_sigkill)|"
    r"early_exit \d+"
    r")$"
)


def _is_log_component(name: str) -> bool:
    """True for terminal, driver, and redirected log outputs (never substantive file-gate artifacts)."""
    return name in ("<log>", "<gmsh_rcs>") or Path(name).suffix.lower() == ".log"


def _is_gui_session_case(c: Path) -> bool:
    cmd_p = c / "cmd"
    if not cmd_p.is_file():
        return False
    try:
        return cmd_p.read_text(encoding="utf-8", errors="replace").strip().startswith(_GUI_SESSION_PREFIX)
    except OSError:
        return False


def _is_driver_bookkeeping_log(path: Path) -> bool:
    """True iff `path` consists solely of gui_session.py driver bookkeeping lines."""
    try:
        if not path.is_file() or path.stat().st_size > _MAX_DIFF_BYTES:
            return False
        data = path.read_bytes()
    except OSError:
        return False
    lines = [ln.strip() for ln in data.decode("utf-8", "replace").splitlines() if ln.strip()]
    return bool(lines) and all(_DRIVER_LOG_LINE.fullmatch(ln) is not None for ln in lines)


def grade_case(c: Path, out: Path, excluded: dict) -> dict:
    i = cid(c)
    fam = FAMILY_ALIAS.get(c.parent.name, c.parent.name)
    a, b, s = out / "goldA" / i, out / "goldB" / i, out / "cand" / i
    has_c = (out / "goldC").is_dir()
    gc = out / "goldC" / i
    ra, rb, rs = read(a / "rc"), read(b / "rc"), read(s / "rc")
    rc_c = read(gc / "rc") if has_c else ra
    res = {"case": i, "family": fam, "rc": [ra, rb, rs], "gold_time": float(read(a / "time") or 0),
           "cand_time": float(read(s / "time") or 0)}
    if i in excluded["cases"]:
        return res | {"status": "excluded"}
    if ra in CRASH or ra != rb or (has_c and rc_c != ra) or not ra:
        return res | {"status": "gold-unstable"}
    fa, fb, fs = outputs(a), outputs(b), outputs(s)
    fc = outputs(gc) if has_c else fb
    skip = set(excluded["components"].get(i, [])) | set(excluded.get("layout_components", {}).get(i, []))
    is_gui_sess = _is_gui_session_case(c)
    if (
        "<log>" in fa
        and len(fa) > 1
        and (
            (is_gui_sess and ("gmsh.log" in fa or fa["<log>"].stat().st_size == 0))
            or _is_driver_bookkeeping_log(fa["<log>"])
        )
    ):
        skip.add("<log>")
    comps, unstable, failed = [], [], []
    eligible_mesh_names: list[str] = []
    cand_mesh_counts: tuple[int, int] | None = None
    gold_mesh_counts: tuple[int, int] | None = None
    gold_log_hint = fa.get("gmsh.log") if (is_gui_sess and "gmsh.log" in fa) else fa.get("<log>")

    def _cand_same(comp_name: str, gold_path: Path, cand_path: Path) -> bool:
        try:
            return _run_with_alarm(COMPARE_TIMEOUT, lambda: same_file(comp_name, gold_path, cand_path))
        except (ValueError, OverflowError, UnicodeError, OSError):
            return False

    def _cand_mesh_equiv(
        comp_name: str,
        gold_path: Path,
        cand_path: Path,
        *,
        gold_split_pid: int | None = None,
        cand_split_pid: int | None = None,
    ) -> bool:
        try:
            if gold_path.stat().st_size > NUMERIC_MAX or cand_path.stat().st_size > NUMERIC_MAX:
                return False
            if gold_split_pid is None and cand_split_pid is None:
                return _run_with_alarm(COMPARE_TIMEOUT, lambda: mesh_equivalent(comp_name, gold_path, cand_path))
            return _run_with_alarm(
                COMPARE_TIMEOUT,
                lambda: mesh_equivalent(
                    comp_name,
                    gold_path,
                    cand_path,
                    gold_split_pid=gold_split_pid,
                    cand_split_pid=cand_split_pid,
                ),
            )
        except (ValueError, OverflowError, UnicodeError, OSError):
            return False

    def _cand_mesh_render(comp_name: str, gold_path: Path, cand_path: Path) -> bool:
        try:
            ext = Path(comp_name).suffix.lower()
            return _run_with_alarm(COMPARE_TIMEOUT, lambda: same_mesh_render_image(gold_path, cand_path, ext=ext))
        except (ValueError, OverflowError, UnicodeError, OSError):
            return False

    def _cand_mesh_log(gold_path: Path, cand_path: Path) -> bool:
        try:
            return _run_with_alarm(
                COMPARE_TIMEOUT,
                lambda: mesh_gen_log_equivalent(
                    gold_path, cand_path, mask,
                    cand_mesh_counts=cand_mesh_counts, gold_mesh_counts=gold_mesh_counts,
                ),
            )
        except (ValueError, OverflowError, UnicodeError, OSError):
            return False

    truncated = (s / "TRUNCATED").exists()
    for name in sorted(fa):
        if name in skip:
            continue
        if (
            name not in fb
            or not same_file(name, fa[name], fb[name])
            or (has_c and (name not in fc or not same_file(name, fa[name], fc[name])))
        ):
            unstable.append(name)
            continue
        comps.append(name)
        ok = False
        mesh_ok = False
        if name in fs and not truncated:
            gold_paths = _unique_gold_paths(
                [fa[name], fb[name]] + ([fc[name]] if has_c else [])
            )
            ok = any(_cand_same(name, gp, fs[name]) for gp in gold_paths)
            mesh_ok = ok and (
                allows_mesh_equivalence(c, name, gold_log=gold_log_hint)
                or allows_mesh_render_equivalence(c, name, gold_log=gold_log_hint)
            )
            if not ok:
                if allows_mesh_equivalence(c, name, gold_log=gold_log_hint):
                    ok = any(_cand_mesh_equiv(name, gp, fs[name]) for gp in gold_paths)
                    if ok:
                        mesh_ok = True
                elif allows_mesh_render_equivalence(c, name, gold_log=gold_log_hint):
                    ok = any(_cand_mesh_render(name, gp, fs[name]) for gp in gold_paths)
                    if ok:
                        mesh_ok = True
        if mesh_ok:
            eligible_mesh_names.append(name)
        if not ok:
            failed.append(name)
    # Split-partition bijection matching: allow arbitrary 1-to-1 permutation of partition IDs across
    # `stem_<pid>.ext` split mesh files (e.g. `Mesh.PartitionSplitMeshFiles = 1`) when every file
    # is a valid single-partition mesh and a full bijection exists between gold and candidate files.
    if failed and not truncated:
        split_groups: dict[tuple[str, str], list[tuple[str, int]]] = {}
        for name in comps:
            sm = _SPLIT_PART_RX.match(name)
            if sm and sm.group("ext").lower() in MESH_EQUIV_EXTS:
                pid_val = int(sm.group("pid"))
                if pid_val >= 1:
                    split_groups.setdefault((sm.group("stem"), sm.group("ext").lower()), []).append((name, pid_val))
        for group in split_groups.values():
            k = len(group)
            if k < 2 or k > _MAX_SPLIT_PARTS:
                continue
            g_names = [n for n, _ in group]
            g_pids = [p for _, p in group]
            if not any(n in failed for n in g_names):
                continue
            if not all(n in fs and allows_mesh_equivalence(c, n, gold_log=gold_log_hint) for n in g_names):
                continue
            # Require every gold file in the group to actually be a valid partitioned split mesh
            gold_is_split_part = True
            for gn, gp_id in group:
                try:
                    pm_g = parse_mesh(gn, fa[gn], split_partition_pid=gp_id)
                except (ValueError, OverflowError, UnicodeError, OSError):
                    pm_g = None
                if pm_g is None or not pm_g.valid or pm_g.n_partitions <= 0:
                    gold_is_split_part = False
                    break
            if not gold_is_split_part:
                continue
            gold_paths_by_idx = [
                _unique_gold_paths([fa[gn], fb[gn]] + ([fc[gn]] if has_c else []))
                for gn in g_names
            ]
            edge_cache: dict[tuple[int, int], bool] = {}

            def _edge(gi: int, ci: int) -> bool:
                key = (gi, ci)
                if key in edge_cache:
                    return edge_cache[key]
                gn, gp_id = g_names[gi], g_pids[gi]
                cn, cp_id = g_names[ci], g_pids[ci]
                if gi == ci and gn not in failed:
                    res_e = True
                else:
                    gpaths = gold_paths_by_idx[gi]
                    res_e = (gi == ci and any(_cand_same(gn, gp, fs[cn]) for gp in gpaths)) or any(
                        _cand_mesh_equiv(gn, gp, fs[cn], gold_split_pid=gp_id, cand_split_pid=cp_id)
                        for gp in gpaths
                    )
                edge_cache[key] = res_e
                return res_e

            match_c: dict[int, int] = {}

            def _augment(gi: int, seen: set[int]) -> bool:
                order = [gi, *(ci for ci in range(k) if ci != gi)]
                for ci in order:
                    if ci in seen:
                        continue
                    if _edge(gi, ci):
                        seen.add(ci)
                        if ci not in match_c or _augment(match_c[ci], seen):
                            match_c[ci] = gi
                            return True
                return False

            if all(_augment(gi, set()) for gi in range(k)):
                for gn in g_names:
                    if gn in failed:
                        failed.remove(gn)
                    if gn not in eligible_mesh_names:
                        eligible_mesh_names.append(gn)
    if (
        not truncated
        and rs == ra
        and (
            (eligible_mesh_names and rs == "0")
            or allows_mesh_log_equivalence(c, gold_log=gold_log_hint)
        )
    ):
        failed_logs = [
            ln for ln in failed
            if ln != "<gmsh_rcs>" and _is_log_component(ln) and ln in fa and ln in fs
        ]
        if failed_logs:
            for mname in eligible_mesh_names:
                if cand_mesh_counts is None and mname in fs:
                    try:
                        pm_c = parse_mesh(mname, fs[mname])
                        if pm_c is not None and pm_c.valid:
                            cand_mesh_counts = (pm_c.n_nodes, sum(pm_c.elem_counts.values()))
                    except (ValueError, OSError):
                        pass
                if gold_mesh_counts is None and mname in fa:
                    try:
                        pm_g = parse_mesh(mname, fa[mname])
                        if pm_g is not None and pm_g.valid:
                            gold_mesh_counts = (pm_g.n_nodes, sum(pm_g.elem_counts.values()))
                    except (ValueError, OSError):
                        pass
                if cand_mesh_counts is not None and gold_mesh_counts is not None:
                    break
            for log_name in failed_logs:
                log_golds = _unique_gold_paths(
                    [fa[log_name]]
                    + ([fb[log_name]] if log_name in fb else [])
                    + ([fc[log_name]] if has_c and log_name in fc else [])
                )
                if any(_cand_mesh_log(gp, fs[log_name]) for gp in log_golds):
                    failed.remove(log_name)
    if not truncated and rs == ra == "0" and eligible_mesh_names:
        failed_stats = [
            sn for sn in failed
            if sn in fa and sn in fs and allows_statreport_equivalence(c, sn)
        ]
        for stat_name in failed_stats:
            stat_golds = _unique_gold_paths(
                [fa[stat_name]]
                + ([fb[stat_name]] if stat_name in fb else [])
                + ([fc[stat_name]] if has_c and stat_name in fc else [])
            )
            if any(
                _run_with_alarm(COMPARE_TIMEOUT, lambda gp=gp: mesh_statreport_equivalent(gp, fs[stat_name]))
                for gp in stat_golds
            ):
                failed.remove(stat_name)
    # "The same files": a file only the submission wrote is a difference too. Each counts as one
    # failed component against the case's fixed number of components (those of the gold). Only
    # where all gold runs wrote the same set of files, so the set itself is stable.
    extra = []
    if set(fa) == set(fb) and (not has_c or set(fa) == set(fc)) and not (s / "TRUNCATED").exists():
        extra = [f"extra:{name}" for name in sorted(set(fs) - set(fa) - skip)]
    files = [n for n in fa if not _is_log_component(n)]
    graded_files = [n for n in comps if not _is_log_component(n)]
    # A shortcut-key GUI session (`guix__key_*`) whose post-action screenshot/artifact was excluded
    # or unstable (leaving only the pre-action `shot_before.png`) does not test the shortcut action.
    only_pre_shot = (
        c.parent.name == "guix"
        and c.name.startswith("key_")
        and "shot_before.png" in fa
        and set(graded_files) == {"shot_before.png"}
    )
    if not comps or (files and not graded_files) or only_pre_shot:
        # nothing left to compare, or only logs/driver bookkeeping (or pre-action shot only):
        # the case is not graded without a substantive post-action output
        return res | {"status": "no-output", "unstable": unstable}
    no_file = bool(graded_files) and all(n in failed for n in graded_files)
    failed += extra
    if rs != ra:
        failed = ["rc", *failed]
    # The exit code and the substantive files are gates: a case made to write files or screenshots
    # earns nothing from terminal/redirected logs alone.
    return res | {"status": "graded", "components": len(comps), "unstable": unstable, "failed": failed,
                  "score": 0.0 if rs != ra or no_file else max(0.0, 1 - len(failed) / len(comps))}


def write_diffs(results: list[dict], out: Path, dst: Path, per_family: int = 4, lines: int = 30) -> None:
    """For authors: the first failing outputs of each family, as masked diffs (gold A vs submission)."""
    import difflib
    from compare import BINARY, HDF5_EXT, hdf5_dumps, is_text, mask
    seen: dict[str, int] = {}
    with open(dst, "w", encoding="utf-8", errors="replace") as fo:
        for r in results:
            if r["status"] != "graded" or not r["failed"] or seen.get(r["family"], 0) >= per_family:
                continue
            seen[r["family"]] = seen.get(r["family"], 0) + 1
            for name in r["failed"][:3]:
                fo.write(f"=== {r['case']} :: {name} (rc gold {r['rc'][0]}, submission {r['rc'][2]})\n")
                if name == "rc":
                    continue
                if name.startswith("extra:"):
                    fo.write("(written only by the submission)\n"); continue
                if name == "<log>":
                    sub_rel = "log"
                elif name == "<deleted>":
                    sub_rel = "deleted"
                elif name == "<gmsh_rcs>":
                    sub_rel = "gmsh_rcs"
                else:
                    sub_rel = f"files/{name}"
                pa = out / "goldA" / r["case"] / sub_rel
                ps = out / "cand" / r["case"] / sub_rel
                if not ps.is_file():
                    fo.write("(missing in the submission's outputs)\n"); continue
                if Path(name).suffix.lower() in HDF5_EXT:
                    try:
                        rcs, (a, b) = hdf5_dumps(pa, ps)
                    except (subprocess.SubprocessError, OSError) as e:
                        fo.write(f"(h5dump failed: {e})\n"); continue
                    fo.write(f"(HDF5: h5dump exit {rcs[0]} / {rcs[1]}; masked dumps below)\n")
                    a, b = a[:_MAX_DIFF_BYTES], b[:_MAX_DIFF_BYTES]
                else:
                    sa, sb = pa.stat().st_size, ps.stat().st_size
                    with pa.open("rb") as fa:
                        a = fa.read(_MAX_DIFF_BYTES)
                    with ps.open("rb") as fs:
                        b = fs.read(_MAX_DIFF_BYTES)
                    if name != "<log>" and (not is_text(name, a) or BINARY.search(a) or BINARY.search(b)):
                        at = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), min(len(a), len(b)))
                        fo.write(f"(binary or image: {sa} vs {sb} bytes; first difference at byte {at})\n")
                        continue
                d = difflib.unified_diff(mask(a).decode("utf-8", "replace").splitlines(),
                                         mask(b).decode("utf-8", "replace").splitlines(), "gold", "submission", n=1, lineterm="")
                for k, line in enumerate(d):
                    if k >= lines:
                        fo.write("...\n"); break
                    fo.write(line[:300] + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", type=Path); ap.add_argument("tree", type=Path); ap.add_argument("out", type=Path)
    ap.add_argument("--cand", type=Path, required=True); ap.add_argument("--gold", type=Path, required=True)
    ap.add_argument("--uid", type=int, required=True); ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--excluded", type=Path, required=True)
    ap.add_argument("--netns", action="store_true", help="run the submission's cases in a network namespace")
    ap.add_argument("--nonet", action="store_true", help="run the submission's cases under seccomp nonet.py")
    ap.add_argument("--families", nargs="*", help="authoring: grade only these families")
    a = ap.parse_args()
    global NETNS_ON, NONET_ON, SETARCH_ON
    NETNS_ON = a.netns
    NONET_ON = a.nonet and not a.netns
    nonet_script = stage_nonet_script() if NONET_ON else None
    try:
        SETARCH_ON = setarch_works(None, False) and setarch_works(a.uid, NETNS_ON, nonet_script)
        if not SETARCH_ON:
            print("setarch -R unavailable in this sandbox; running gold A and submission with ASLR", flush=True)
        a.out.mkdir(parents=True, exist_ok=True); os.chmod(a.out, 0o700)
        excluded = json.loads(a.excluded.read_text())
        excluded["cases"] = set(excluded["cases"])
        todo = [c for c in cases(a.cases) if not a.families or c.parent.name in a.families]
        if not todo:
            raise GradingError("no cases")
        slow_first = sorted(todo, key=lambda c: (not c.parent.name == "suite", "benchmarks" not in c.name, cid(c)))
        gold_t = {cid(c): GOLD_TIMEOUT for c in todo}
        phase("gold A", slow_first, a.tree, a.out / "goldA", a.gold, None, a.jobs, gold_t)
        t = {cid(c): float(read(a.out / "goldA" / cid(c) / "time") or GOLD_TIMEOUT) for c in todo}
        live = [c for c in sorted(todo, key=lambda c: -t[cid(c)])
                if cid(c) not in excluded["cases"] and read(a.out / "goldA" / cid(c) / "rc") not in CRASH]
        phase("gold B", live, a.tree, a.out / "goldB", a.gold, None, a.jobs, gold_t, aslr=True)
        live = [c for c in live if read(a.out / "goldA" / cid(c) / "rc") == read(a.out / "goldB" / cid(c) / "rc")]
        if not SETARCH_ON:
            phase("gold C", live, a.tree, a.out / "goldC", a.gold, None, a.jobs, gold_t, aslr=True)
            live = [c for c in live if read(a.out / "goldA" / cid(c) / "rc") == read(a.out / "goldC" / cid(c) / "rc")]
        cand_t = {k: min(10 * GOLD_TIMEOUT, max(10.0, 10 * v)) for k, v in t.items()}
        phase("submission", live, a.tree, a.out / "cand", a.cand, a.uid, a.jobs, cand_t, nonet_script=nonet_script)
    finally:
        if nonet_script is not None:
            shutil.rmtree(nonet_script.parent, ignore_errors=True)
    results = _grade_all_cases(todo, a.out, excluded, a.jobs)
    graded = [r for r in results if r["status"] == "graded"]
    n_comp = sum(r["components"] for r in graded)
    n_unst = sum(len(r.get("unstable", [])) for r in results if r["status"] in ("graded", "no-output"))
    max_unstable = MAX_UNSTABLE if SETARCH_ON else MAX_UNSTABLE_NO_SETARCH
    if not graded or n_unst > max_unstable * (n_comp + n_unst):
        raise GradingError(f"gold not reproducible: {n_unst} of {n_comp + n_unst} components differ between A and B")
    fams: dict[str, dict] = {}
    for r in results:
        f = fams.setdefault(r["family"], {"cases": 0, "graded": 0, "not_graded": 0, "full": 0, "sum": 0.0})
        f["cases"] += 1
        if r["status"] == "graded":
            f["graded"] += 1; f["sum"] += r["score"]; f["full"] += r["score"] == 1.0
        else:
            f["not_graded"] += 1
    for name, f in fams.items():
        listed = sum(1 for r in results if r["family"] == name and r["status"] != "excluded")
        dropped_cases = [
            r for r in results if r["family"] == name and (
                r["status"] == "gold-unstable" or (r["status"] == "no-output" and r.get("unstable"))
            )
        ]
        dropped = len(dropped_cases)
        if dropped > MAX_DROPPED * listed:
            sample = ", ".join(
                f"{r['case']}({r['status']}, rc={r.get('rc')}, rcC={read(a.out / 'goldC' / r['case'] / 'rc')})"
                for r in dropped_cases[:10]
            )
            print(f"dropped in {name} (showing {min(10, dropped)}/{dropped}): {sample}", flush=True)
            for r in dropped_cases[:3]:
                for phase_dir in ("goldA", "goldB", "goldC"):
                    dl = a.out / phase_dir / r["case"] / "driver.log"
                    if dl.is_file():
                        tail = " | ".join(dl.read_text(encoding="utf-8", errors="replace").splitlines()[-3:])
                        print(f"  {r['case']} {phase_dir} driver.log: {tail}", flush=True)
            raise GradingError(f"family {name}: the gold dropped {dropped} of {listed} cases live")
        if not f["graded"]:
            raise GradingError(f"family {name} has no gradable case")
        f["share"] = f.pop("sum") / f["graded"]
    summary = {"families": fams, "score": sum(f["share"] for f in fams.values()) / len(fams),
               "components": n_comp, "unstable_components": n_unst, "setarch_no_aslr": SETARCH_ON}
    write_diffs(results, a.out, a.out / "diffs.txt")
    with open(a.out / "results.jsonl", "w") as fo:
        for r in results:
            fo.write(json.dumps(r) + "\n")
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1))
    for name, f in sorted(fams.items()):
        print(f"{name:10s} {f['share']:.4f}  graded {f['graded']:5d}  full {f['full']:5d}  not graded {f['not_graded']}")
    print(f"score {summary['score']:.4f}; components {n_comp}, unstable {n_unst}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except GradingError as e:
        print(f"grading error: {e}", file=sys.stderr)
        raise SystemExit(2)

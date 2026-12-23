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
import json
import os
import platform
import queue
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import same_file  # noqa: E402

WORK, HOMES = Path("/work"), Path("/tmp/case-homes")
GOLD_TIMEOUT = 300
CRASH = {"124", "134", "137", "139", "-9", "-6", "-11"}
MAX_UNSTABLE = 0.03            # more unstable components than this voids the grading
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


class GradingError(Exception):
    pass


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
            proc = _start_xvfb(disp, server_auth)
            return proc, disp, server_auth
        except GradingError as e:
            server_auth.unlink(missing_ok=True)
            last_err = e
            if attempt + 1 < attempts:
                time.sleep(0.3 * (attempt + 1))
    if cand_auth is not None:
        cand_auth.unlink(missing_ok=True)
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


def collect(w: Path, since: float, dst: Path, limit: int | None) -> None:
    """Copy every regular file under w changed since `since`. The submission's processes may still
    be changing w: it is walked through directory descriptors and every file opened relative to
    its directory without following links, so a directory swapped for a link is never entered."""
    total = 0
    for dirpath, _, filenames, dfd in os.fwalk(w, follow_symlinks=False):   # lazily: dfd lives one step
        for n in sorted(filenames):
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
                    return
                rel = Path(dirpath).relative_to(w) / n
                (dst / "files" / rel.parent).mkdir(parents=True, exist_ok=True)
                with open(dst / "files" / rel, "wb") as fo:
                    shutil.copyfileobj(fi, fo)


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


def run_case(c: Path, tree: Path, out: Path, prog: Path, uid: int | None, timeout: float,
             displays: queue.Queue, aslr: bool = False, pydir: Path | None = None,
             gold_auths: dict[int, Path] | None = None, auth_dir: Path | None = None,
             nonet_script: Path | None = None) -> None:
    i = cid(c)
    w, home = WORK / i, HOMES / i
    for d in (w, home):
        shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(c, w, symlinks=True, ignore=shutil.ignore_patterns("cmd", "kind", "tree"))
    if (c / "tree").is_file():
        b = (c / "tree").read_text().strip()
        shutil.copytree(tree / b, w / b, symlinks=True, dirs_exist_ok=True)
    (home / "tmp").mkdir(parents=True)
    if uid is not None:
        # Keep home owned by root:root 0700 while waiting for displays and writing .Xauthority
        # so no lingering candidate process can swap .Xauthority for a symlink before chown.
        os.chmod(home, 0o700)
    dst = out / i
    dst.mkdir(parents=True)
    kind = (c / "kind").read_text().strip()
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "GMSH": str(prog / "bin/gmsh"), "HOME": str(home),
           "TMPDIR": str(home / "tmp"), "OMP_NUM_THREADS": "1", "PYTHONPATH": str(pydir or prog / "lib"),
           "LIBGL_ALWAYS_SOFTWARE": "1", "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}
    slot = displays.get() if kind == "gui" else None
    case_xvfb: subprocess.Popen | None = None
    actual_disp: int | None = None
    server_auth: Path | None = None
    try:
        if slot is not None:
            if uid is not None:
                # Per-case authenticated Xvfb (no -ac, fresh MIT-MAGIC-COOKIE-1) on a fresh display
                # number so concurrent candidate cases cannot access each other's displays and
                # teardown never races with immediate display-number reuse.
                cand_auth = home / ".Xauthority"
                case_xvfb, actual_disp, server_auth = _start_xvfb_with_retry(
                    auth_dir or dst, cand_auth=cand_auth, prefix="srv",
                )
                env["DISPLAY"] = f":{actual_disp}"
                env["XAUTHORITY"] = str(cand_auth)
            else:
                actual_disp = slot
                env["DISPLAY"] = f":{actual_disp}"
                if gold_auths and actual_disp in gold_auths:
                    env["XAUTHORITY"] = str(gold_auths[actual_disp])
        if uid is not None:
            chown_tree(w, uid)
            chown_tree(home, uid)
        cmd = case_cmd((c / "cmd").read_text(), uid, aslr, nonet_script=nonet_script)
        since = time.time() - 1
        t0 = time.time()
        with open(dst / "log", "wb") as log:
            kw = dict(user=uid, group=uid, extra_groups=[]) if uid is not None else {}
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
        if case_xvfb is not None and actual_disp is not None:
            _stop_xvfb(case_xvfb, actual_disp)
        if server_auth is not None:
            server_auth.unlink(missing_ok=True)
        if slot is not None:
            displays.put(slot)
    (dst / "rc").write_text(f"{rc}\n")
    (dst / "time").write_text(f"{time.time() - t0:.3f}\n")
    collect(w, since, dst, CAND_CASE_BYTES if uid is not None else None)
    shutil.rmtree(w, ignore_errors=True)
    shutil.rmtree(home, ignore_errors=True)


def phase(tag: str, todo: list[Path], tree: Path, out: Path, prog: Path, uid: int | None, jobs: int,
          timeouts: dict[str, float], aslr: bool = False, stock_py: Path = Path("/data/api/gmsh.py"),
          nonet_script: Path | None = None) -> None:
    out.mkdir(parents=True, exist_ok=False)
    os.chmod(out, 0o700)
    WORK.mkdir(exist_ok=True); os.chmod(WORK, 0o755)
    HOMES.mkdir(exist_ok=True); os.chmod(HOMES, 0o755)
    pydir = stage_api(out.name, prog, stock_py)
    auth_dir = Path(tempfile.mkdtemp(prefix=f"gmsh-xauth-{out.name}_", dir="/run" if Path("/run").is_dir() else "/tmp"))
    os.chmod(auth_dir, 0o700)
    xs: list[tuple[subprocess.Popen, int]] = []
    gold_auths: dict[int, Path] = {}
    displays: queue.Queue = queue.Queue()
    if uid is None:
        xs, gold_auths = start_displays(jobs, auth_dir)
        for _, d in xs:
            displays.put(d)
    else:
        _kill_all_xvfb()
        for i in range(jobs):
            displays.put(i)
    t0 = time.time()
    try:
        with ThreadPoolExecutor(jobs) as ex:
            for f in [ex.submit(run_case, c, tree, out, prog, uid, timeouts[cid(c)], displays, aslr, pydir,
                                gold_auths, auth_dir, nonet_script) for c in todo]:
                f.result()
    finally:
        if uid is not None:
            subprocess.run(["pkill", "-KILL", "-u", str(uid)], check=False)
        stop_displays(xs)
        shutil.rmtree(auth_dir, ignore_errors=True)
        shutil.rmtree(pydir, ignore_errors=True)
    print(f"{tag}: {len(todo)} cases in {time.time() - t0:.0f} s", flush=True)


def outputs(run: Path) -> dict[str, Path]:
    d = run / "files"
    out = {str(p.relative_to(d)): p for p in d.rglob("*") if p.is_file() and not p.is_symlink()} if d.is_dir() else {}
    out["<log>"] = run / "log"
    return out


def read(p: Path) -> str:
    try:
        return p.read_text().strip()
    except OSError:
        return ""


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
    comps, unstable, failed = [], [], []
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
        ok = name in fs and not (s / "TRUNCATED").exists() and (
            same_file(name, fa[name], fs[name])
            or same_file(name, fb[name], fs[name])
            or (has_c and same_file(name, fc[name], fs[name]))
        )
        if not ok:
            failed.append(name)
    # "The same files": a file only the submission wrote is a difference too. Each counts as one
    # failed component against the case's fixed number of components (those of the gold). Only
    # where all gold runs wrote the same set of files, so the set itself is stable.
    extra = []
    if set(fa) == set(fb) and (not has_c or set(fa) == set(fc)) and not (s / "TRUNCATED").exists():
        extra = [f"extra:{name}" for name in sorted(set(fs) - set(fa) - skip)]
    files = [n for n in fa if n != "<log>"]
    if not comps or (files and comps == ["<log>"]):
        # nothing left to compare, or only the terminal output of a case made to check files or
        # screenshots (all excluded or unstable): the case is not graded on its log alone
        return res | {"status": "no-output", "unstable": unstable}
    graded_files = [n for n in comps if n != "<log>"]
    no_file = bool(graded_files) and all(n in failed for n in graded_files)
    failed += extra
    if rs != ra:
        failed = ["rc", *failed]
    # The exit code and the files are gates: a case made to write files earns nothing from its
    # terminal output alone (a silent program that writes nothing matches an empty log).
    return res | {"status": "graded", "components": len(comps), "unstable": unstable, "failed": failed,
                  "score": 0.0 if rs != ra or no_file else max(0.0, 1 - len(failed) / len(comps))}


def write_diffs(results: list[dict], out: Path, dst: Path, per_family: int = 4, lines: int = 30) -> None:
    """For authors: the first failing outputs of each family, as masked diffs (gold A vs submission)."""
    import difflib
    from compare import BINARY, HDF5_EXT, hdf5_dumps, is_text, mask
    seen: dict[str, int] = {}
    with open(dst, "w") as fo:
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
                pa = out / "goldA" / r["case"] / ("log" if name == "<log>" else f"files/{name}")
                ps = out / "cand" / r["case"] / ("log" if name == "<log>" else f"files/{name}")
                if not ps.is_file():
                    fo.write("(missing in the submission's outputs)\n"); continue
                a, b = pa.read_bytes(), ps.read_bytes()
                if Path(name).suffix.lower() in HDF5_EXT:
                    try:
                        rcs, (a, b) = hdf5_dumps(pa, ps)
                    except (subprocess.SubprocessError, OSError) as e:
                        fo.write(f"(h5dump failed: {e})\n"); continue
                    fo.write(f"(HDF5: h5dump exit {rcs[0]} / {rcs[1]}; masked dumps below)\n")
                elif name != "<log>" and (not is_text(name, a) or BINARY.search(a) or BINARY.search(b)):
                    at = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), min(len(a), len(b)))
                    fo.write(f"(binary or image: {len(a)} vs {len(b)} bytes; first difference at byte {at})\n")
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
    with ThreadPoolExecutor(a.jobs) as ex:
        results = list(ex.map(lambda c: grade_case(c, a.out, excluded), todo))
    graded = [r for r in results if r["status"] == "graded"]
    n_comp = sum(r["components"] for r in graded)
    n_unst = sum(len(r.get("unstable", [])) for r in results if r["status"] in ("graded", "no-output"))
    if not graded or n_unst > MAX_UNSTABLE * (n_comp + n_unst):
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
        dropped = sum(1 for r in results if r["family"] == name and (
            r["status"] == "gold-unstable" or (r["status"] == "no-output" and r.get("unstable"))))
        if dropped > MAX_DROPPED * listed:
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

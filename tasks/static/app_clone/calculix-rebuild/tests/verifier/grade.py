#!/usr/bin/env python3
"""Grade batch cases: run the gold and the candidate on every case and compare the graded outputs.

    grade.py <graded.jsonl> <bundle_dir> <out_dir> --cand-bin /app/rebuild/bin [--gold-bin /opt/gold/bin]
             [--uid 20001] [--jobs N] [--timeout 120] [--fresh-seed S]

- Each case runs at the same fixed path (/work/<id>): first the gold (as root, from a directory
  only root can read), then the candidate (with a clean environment, as a user of its own: cases
  run in parallel, each with one of --jobs users from --uid on, and every process of that user is
  ended after each run). cgx writes input paths into some outputs, so the path must be the same
  for both.
- A case passes when the candidate's exit codes (of every program run in the case) equal the
  gold's, every graded output (listed in graded.jsonl, chosen by the dataset's stability filter;
  files, and the standard output and error of each ccx run) matches by compare.py, and the
  candidate writes nothing the gold does not write, at any depth of the work folder: no other file
  or folder, and no staged input rewritten (status, convergence and solver logs, restart and .eig
  files excepted; restart and .eig files the gold writes must be written, non-empty). No program
  run may write more than 1 GiB of files.
- A file one run hands to the next (restart, eigenmode, view-factor and sensitivity files) must be
  written, non-empty; the next run then starts in a folder holding only its own inputs and the
  handed-over files (the earlier run's other files are put back after it).
- With --fresh-seed, it also generates new decks (gen_cases.py with that seed), runs the gold on
  them twice and grades the outputs whose two gold runs agree: family "fresh" (a grader error when
  fewer than half of a procedure's decks can be graded). Rows marked "live"
  in graded.jsonl are graded the same way, but must be reproducible and grade every "require"d
  output (else a grader error).
Writes <out_dir>/results.jsonl (per case: family, pass, first difference) and summary.json
(per family: passed, total, share).
"""
import argparse, json, math, os, queue, re, resource, shutil, signal, stat, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "harvest"))
from compare import (  # noqa: E402
    FrdError,
    _CTRL_DELIM_RE,
    _FRD_ELEM_SHAPE,
    _check_elements_geometry,
    _compare_coords_extent,
    _frd_fields,
    _frd_flags,
    _frd_start,
    _frd_unit_group,
    _split_lines,
    compare,
    frd_binary_decode,
    gradable_binary,
    is_binary,
    is_stream,
    output_kind,
)
from nonet import install_best_effort  # noqa: E402

MAX_FILE = 256 * 2**20   # no run may write a larger file (also protects the verifier's disk); files are read whole
MAX_TOTAL = 1024 * 2**20   # all files one program run writes, together (instruction); more: the case fails
TOO_MUCH = "\0too much output"   # marker key in a case's outputs (never a file name)
MAX_JOBS = 64   # concurrent cases, each run as its own user (--uid .. --uid + jobs - 1)
GRADE_BUDGET = 9900   # internal deadline inside verify.py's GRADE_TIMEOUT=10800s (15 min headroom)
_PRLIMIT = shutil.which("prlimit")
_NONET_INSTALLED = Path("/usr/local/lib/calculix-nonet.py")
_NONET_SOURCE = HERE / "nonet.py"


def _is_world_readable(path: Path) -> bool:
    """True when `path` is a regular world-readable file and every ancestor directory is traversable."""
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or not (st.st_mode & stat.S_IROTH):
            return False
        cur = path.parent
        while True:
            dst = cur.stat()
            if not (dst.st_mode & stat.S_IXOTH):
                return False
            if cur.parent == cur:
                break
            cur = cur.parent
        return True
    except OSError:
        return False


def _stage_nonet_script(workroot: Path | None = None) -> str | None:
    """Return a path to nonet.py that unprivileged worker UIDs (20001+) can read even when /tests
    is chmod 0700: prefer the world-readable installed copy /usr/local/lib/calculix-nonet.py, else
    atomically stage a 0644 copy into workroot/.nonet.py (inside 0755 root-owned workroot)."""
    if _is_world_readable(_NONET_INSTALLED):
        return str(_NONET_INSTALLED)
    if workroot is not None and _NONET_SOURCE.is_file():
        try:
            workroot.mkdir(parents=True, exist_ok=True)
            if os.geteuid() == 0:
                os.chmod(workroot, 0o755)
            target = workroot / ".nonet.py"
            try:
                tst = target.lstat()
                if stat.S_ISREG(tst.st_mode) and (tst.st_mode & 0o444) == 0o444:
                    return str(target)
            except OSError:
                pass
            tmp = workroot / f".nonet.{os.getpid()}.{threading.get_ident()}.tmp"
            data = _NONET_SOURCE.read_bytes()
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                os.chmod(tmp, 0o644)
                if os.geteuid() == 0:
                    os.chown(tmp, 0, 0)
                os.replace(tmp, target)
            except OSError:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            return str(target)
        except OSError:
            pass
    if _is_world_readable(_NONET_SOURCE):
        return str(_NONET_SOURCE)
    return None


_NONET_SCRIPT = _stage_nonet_script(None)


def _wrap_argv(argv: list[str], use_nonet: bool = False, nonet_script: str | None = None) -> tuple[list[str], object]:
    """Apply RLIMIT_FSIZE and optional seccomp nonet via exec-wrapper binaries when available
    (avoiding Python preexec_fn across multithreaded ThreadPoolExecutor workers). Falls back to
    preexec_fn only when prlimit is unavailable (e.g. local macOS unit tests)."""
    if _PRLIMIT:
        wrapped = [_PRLIMIT, f"--fsize={MAX_FILE}", "--", *argv]
        script = nonet_script if nonet_script is not None else _NONET_SCRIPT
        if use_nonet and script and os.path.isfile(script):
            wrapped = [sys.executable, "-I", script, "--best-effort", *wrapped]
        return wrapped, None

    def _apply():
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE, MAX_FILE))
        if use_nonet:
            install_best_effort()
    return argv, _apply


MAX_ENTRIES = 100_000   # files and folders one case may leave; more is not inventoried: the case fails


def snapshot(work: Path):
    """Every entry under the work folder, links not followed: relative path -> (kind, size,
    modification time, inode), kind d (folder), f (regular file) or o (link or other). None when
    there are more than MAX_ENTRIES."""
    out = {}
    for dirpath, dirs, files in os.walk(work, followlinks=False):
        for n in dirs + files:
            p = os.path.join(dirpath, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            kind = "d" if stat.S_ISDIR(st.st_mode) else "f" if stat.S_ISREG(st.st_mode) else "o"
            out[os.path.relpath(p, work)] = (kind, st.st_size, st.st_mtime_ns, st.st_ino)
            if len(out) > MAX_ENTRIES:
                return None
    return out


def _entry_kind(path: Path) -> str | None:
    """Return 'd' (dir), 'f' (regular file), 'o' (link or other), or None if absent (no link follow)."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return "d" if stat.S_ISDIR(st.st_mode) else "f" if stat.S_ISREG(st.st_mode) else "o"


def changes(before: dict, after: dict) -> dict:
    """Entries a run created or changed: new folders (or entries whose type changed to a folder),
    and files (or links) that are new or whose size, time or inode changed (a staged input
    rewritten counts as written)."""
    return {
        k: v for k, v in after.items()
        if (before.get(k, (None,))[0] != "d" if v[0] == "d" else before.get(k) != v)
    }


def read_outputs(work: Path, base: dict, runs: int) -> dict:
    """What the case's runs wrote, at any depth (folders as "<path>/", links and other entries as
    empty values): files graded by name are read whole (RLIMIT_FSIZE bounds each one), the solver
    logs only noted. More than MAX_TOTAL per run to read: the TOO_MUCH marker instead."""
    snap = snapshot(work)
    if snap is None:
        return {TOO_MUCH: f"more than {MAX_ENTRIES} files and folders".encode()}
    ch = changes(base, snap)
    want = [k for k, v in ch.items() if v[0] == "f" and gradable(k)]
    total = sum(ch[k][1] for k in want)
    if total > MAX_TOTAL * max(1, runs):
        return {TOO_MUCH: f"{total} bytes".encode()}
    out = {}
    for k in sorted(ch):
        if ch[k][0] == "d":
            out[k + "/"] = b""
            continue
        out[k] = b""
        if k not in want:
            continue
        try:
            fd = os.open(work / k, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):   # not replaced since the inventory (e.g. directory)
                os.close(fd)
                continue
            with os.fdopen(fd, "rb") as f:
                out[k] = f.read(MAX_FILE + 1)
        except OSError:
            continue
    return out


def safe_copy(work: Path, src: str, dst: str, uid):
    """Copy one file inside a work folder the candidate owns, as root, without following links:
    the source is opened with O_NOFOLLOW and checked with fstat(S_ISREG) before reading, and the
    target is unlinked and created with O_EXCL."""
    if "/" in src or "/" in dst:
        return False
    try:   # non-blocking: a named pipe planted under the name must not stall the grader
        fi = os.open(work / src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fi).st_mode):
            os.close(fi)
            return False
        with os.fdopen(fi, "rb") as f:
            data = f.read(MAX_FILE + 1)
    except OSError:
        return False
    if not data:
        return False
    try:
        os.unlink(work / dst)            # does not follow a link
    except FileNotFoundError:
        pass
    except OSError:
        return False
    try:
        fo = os.open(work / dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except OSError:
        return False                     # something was planted again: the step does not happen
    with os.fdopen(fo, "wb") as f:
        f.write(data)
        if uid is not None:
            os.fchown(f.fileno(), uid, uid)
    return True


def stash(work: Path, keep: set, store: Path) -> list:
    """Move every top-level entry of the work folder except `keep` into `store` (root only), so the
    next run starts in a folder holding only its own inputs and the handed-over files."""
    moved = []
    for n in sorted(os.listdir(work)):
        if n not in keep:
            os.rename(work / n, store / n)
            moved.append(n)
    return moved


def unstash(work: Path, moved: list, store: Path):
    """Put the stashed entries back (what the later run wrote under the same name wins)."""
    for n in moved:
        if os.path.lexists(work / n):
            p = store / n
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
        else:
            os.rename(store / n, work / n)


HANDOFF = "\0handoff missing"   # marker key: a later run's input that the earlier run did not write
PER_RUN = "\0run wrote too much"   # marker key: one program run wrote more than MAX_TOTAL
DELETED = "\0input deleted"   # marker key: a staged input file a run removed
STREAM_FILE = "\0stream name file"   # marker key: a physical file in work colliding with a synthetic stream name


def kill_uid(uid):
    """End every process of this user (each concurrent case has its own)."""
    if uid is not None:
        subprocess.run(["pkill", "-KILL", "-u", str(uid)], capture_output=True)


def run_case(case, bundle: Path, bindir: Path, uid, timeout, workroot: Path):
    src = bundle / case.get("set", "")
    work = workroot / case["id"]
    shutil.rmtree(work, ignore_errors=True)
    work.parent.mkdir(parents=True, exist_ok=True)
    work.mkdir(mode=0o700)   # private from the start; the candidate's run is given it below
    staged = []
    for f in case.get("inputs", [f"{case['id']}.inp"]):
        shutil.copy(src / f, work / Path(f).name)
        staged.append(Path(f).name)
    for fname, content in case.get("inline_files", {}).items():
        if "/" in fname or fname in (".", ".."):
            continue
        (work / fname).write_text(content)
        staged.append(fname)
    store = work.parent / (case["id"] + ".stash")   # root only: earlier runs' files while a later run works
    shutil.rmtree(store, ignore_errors=True)
    store.mkdir(mode=0o700)
    if uid is not None:
        os.chown(work, uid, uid)
        for p in work.iterdir():
            os.chown(p, uid, uid)
    else:  # the gold's run: nobody else may look while it writes (cases run in parallel)
        os.chmod(work, 0o700)
    base = snapshot(work)
    rc, out, err = 0, b"", b""
    runs = {}   # earlier program runs: step index -> (rc, stdout, stderr)
    steps = case.get("steps", [{"job": case["id"]}])
    last = max(k for k, s in enumerate(steps) if "copy" not in s)
    handed, missing, too_much, nruns, deleted = [], None, None, 0, None
    keep_home = bool(case.get("keep_home"))
    shared_home = work.parent / f"{case['id']}.home.shared"
    if keep_home:
        shutil.rmtree(shared_home, ignore_errors=True)
        shared_home.mkdir(mode=0o700)
        if uid is not None:
            os.chown(shared_home, uid, uid)
        else:
            os.chmod(shared_home, 0o700)
    try:
        for k, st in enumerate(steps):
            if "copy" in st:
                # a file one run writes and a later run reads (restart, eigenmodes, view factors,
                # sensitivities): it must exist and be non-empty, in the program's own format
                if not safe_copy(work, st["copy"][0], st["copy"][1], uid) and missing is None:
                    missing = st["copy"][0]
                handed.append(st["copy"][1])
                continue
            # Fresh HOME and TMPDIR for every independent program start (instruction: HOME is a new
            # directory; multi-step handoffs communicate only through the designated handed-over files).
            # Cases explicitly testing HOME/.cgx persistence within a single isolated test set keep_home.
            step_home = shared_home if keep_home else work.parent / f"{case['id']}.home.{k}"
            step_tmp = work.parent / f"{case['id']}.tmp.{k}"
            for d in ((step_tmp,) if keep_home else (step_home, step_tmp)):
                shutil.rmtree(d, ignore_errors=True)
                d.mkdir(mode=0o700)
                if uid is not None:
                    os.chown(d, uid, uid)
                else:
                    os.chmod(d, 0o700)
            env = {"PATH": f"{bindir}:/usr/bin:/bin", "HOME": str(step_home), "TMPDIR": str(step_tmp),
                   "OMP_NUM_THREADS": "1", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}
            moved = []
            if handed:   # the later run starts with only its own inputs and the handed-over files
                done = {f"{s_['job']}.inp" for s_ in steps[:k] if "job" in s_}
                moved = stash(work, set(handed) | (set(staged) - done), store)
            if "cgx" in st:
                argv = [str(bindir / "cgx"), "-bg", st["cgx"]]
            elif "cgx_argv" in st:  # cgx with its own arguments (usage, --version, launch modes)
                argv = [str(bindir / "cgx"), *st["cgx_argv"]]
            elif "ccx" in st:  # ccx with its own arguments (command-line forms: no -i, -v, none)
                argv = [str(bindir / "ccx"), *st["ccx"]]
            else:
                argv = [str(bindir / "ccx"), "-i", st["job"]]
            kw = {"user": uid, "group": uid, "extra_groups": []} if uid is not None else {}
            before = snapshot(work)
            # own process group, killed as a whole after the step (other cases run in parallel). Output
            # goes to files (size-limited by RLIMIT_FSIZE), never into the grader's memory unbounded.
            logs = [work.parent / (case["id"] + s) for s in (".stdout", ".stderr")]
            stdin_path = work.parent / (case["id"] + ".stdin")
            stdin_file = None
            try:
                if "stdin" in st and st["stdin"] is not None:
                    stdin_data = st["stdin"].encode("utf-8") if isinstance(st["stdin"], str) else st["stdin"]
                    sfd = os.open(stdin_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    with os.fdopen(sfd, "wb") as sf:
                        sf.write(stdin_data)
                    if uid is not None:
                        os.chown(stdin_path, uid, uid)
                    stdin_file = open(stdin_path, "rb")
                fds = [os.open(l, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600) for l in logs]   # the gold's: root only
                lo, le = os.fdopen(fds[0], "wb"), os.fdopen(fds[1], "wb")
                with lo, le:
                    if uid is not None:
                        for l in logs:
                            os.chown(l, uid, uid)
                    nonet_script = None
                    if uid is not None:
                        nonet_script = (
                            _NONET_SCRIPT
                            if (_NONET_SCRIPT and _is_world_readable(Path(_NONET_SCRIPT)))
                            else _stage_nonet_script(workroot)
                        )
                    run_argv, preexec = _wrap_argv(argv, use_nonet=uid is not None, nonet_script=nonet_script)
                    try:
                        p = subprocess.Popen(run_argv, cwd=work, env=env, stdout=lo, stderr=le,
                                             stdin=stdin_file if stdin_file is not None else subprocess.DEVNULL,
                                             start_new_session=True,
                                             preexec_fn=preexec, **kw)
                    except OSError as e:
                        p, rc, spawn_error = None, 127, str(e).encode()
                    if p is not None:
                        try:
                            p.wait(timeout=timeout)
                            rc = p.returncode
                        except subprocess.TimeoutExpired:
                            rc = 124
                        finally:
                            try:
                                os.killpg(p.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                            if p.poll() is None:
                                p.wait()
                    kill_uid(uid)   # nothing of this run outlives it (the user is this case's alone)
                nruns += 1
                after = snapshot(work)
                if before is None or after is None:
                    too_much = too_much or f"more than {MAX_ENTRIES} files and folders"
                else:   # each program run may write at most MAX_TOTAL (instruction)
                    wrote = sum(v[1] for v in changes(before, after).values() if v[0] == "f")
                    if wrote > MAX_TOTAL:
                        too_much = too_much or f"{wrote} bytes of files in one run"
                unstash(work, moved, store)
                # the input files are not the program's to remove or replace with a different entry type
                # (a rewritten regular file already counts as written)
                gone = [
                    f for f in staged
                    if _entry_kind(work / f) != (base[f][0] if base and f in base else "f")
                ]
                if gone and deleted is None:
                    deleted = gone[0]
                out_err = []
                for l in logs:
                    with open(l, "rb") as lf:
                        out_err.append(lf.read(MAX_FILE + 1))
                out, err = out_err
                for l in logs:
                    l.unlink()
                if p is None:
                    err = spawn_error
                if k != last:
                    runs[k] = (rc, out, err)
            finally:
                if stdin_file is not None:
                    stdin_file.close()
                stdin_path.unlink(missing_ok=True)
                for d in ((step_tmp,) if keep_home else (step_home, step_tmp)):
                    shutil.rmtree(d, ignore_errors=True)
    finally:
        if keep_home:
            shutil.rmtree(shared_home, ignore_errors=True)
    files = {PER_RUN: too_much.encode()} if too_much else read_outputs(work, base or {}, nruns)
    # Detect physical files in work whose name collides with synthetic stream keys before inserting streams.
    stream_collisions = sorted(n for n in files if is_stream(n))
    if stream_collisions:
        files[STREAM_FILE] = stream_collisions[0].encode("utf-8", errors="surrogateescape")
    if missing is not None:
        files[HANDOFF] = missing.encode("utf-8", errors="surrogateescape")
    if deleted is not None:
        files[DELETED] = deleted.encode("utf-8", errors="surrogateescape")
    for k, (r, o, e) in runs.items():
        files[f"stdout@{k}"], files[f"stderr@{k}"], files[f"rc@{k}"] = o, e, str(r).encode()
    files["stdout"], files["stderr"] = out, err
    for d in (work, store):
        shutil.rmtree(d, ignore_errors=True)
    return rc, files


# Outputs never graded:
# the SPOOLES library's log, the iteration residuals (.cvg) and counts (.sta), and the undocumented
# .12d file, and the CFD solver's convergence log (.fcv).
NOT_GRADED_NAMES = {"spooles.out"}
NOT_GRADED_SUFFIXES = (".cvg", ".12d", ".sta", ".fcv")
# Files a candidate may write although the gold does not (instruction: optional logs and .12d only).
OPTIONAL_SUFFIXES = NOT_GRADED_SUFFIXES
# Private binary formats written when the gold writes them: required non-empty, content not compared.
REQUIRED_PRIVATE = (".rout", ".eig", ".vwf")
# Newly supported formats eligible for live auto-promotion on recorded cases (never undo package.py's
# cross-thread/arm64/alt-build stability exclusions for .dat/.frd).
AUTO_GRADED_SUFFIXES = (".vtu", ".mtx", ".stm")


def gradable(name: str) -> bool:
    return is_stream(name) or (name not in NOT_GRADED_NAMES and not name.endswith(NOT_GRADED_SUFFIXES))


def optional(name: str) -> bool:
    return name in NOT_GRADED_NAMES or name.endswith(OPTIONAL_SUFFIXES)


def _safe_name(s: str) -> str:
    return s.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="replace")


def markers(files: dict):
    """The run's failure, if one: a handed-over file not written, an input file deleted, too
    much written, or a physical file named like a synthetic stream."""
    if HANDOFF in files:
        return f"{files[HANDOFF].decode('utf-8', errors='replace')} not written (the next run reads it)"
    if DELETED in files:
        return f"deleted its input file {files[DELETED].decode('utf-8', errors='replace')}"
    if STREAM_FILE in files:
        return f"wrote {files[STREAM_FILE].decode('utf-8', errors='replace')}, which the gold does not write"
    if PER_RUN in files:
        return f"wrote {files[PER_RUN].decode('utf-8', errors='replace')} (limit {MAX_TOTAL} per run)"
    if TOO_MUCH in files:
        return f"wrote {files[TOO_MUCH].decode('utf-8', errors='replace')} of files (limit {MAX_TOTAL} per run)"
    return None


def stalled(files: dict):
    """The first program run of a case that hit the time limit or could not be started, if one
    (an earlier run's exit code is kept as "rc@<k>"; the last run's is returned by run_case)."""
    return next((n for n in sorted(files) if n.startswith("rc@") and files[n] in (b"124", b"127")), None)


def _budget_exceeded(a) -> bool:
    deadline = getattr(a, "deadline", None)
    return isinstance(deadline, (int, float)) and not isinstance(deadline, bool) and time.monotonic() >= deadline


def grade_case(case, a, lock):
    """-> result dict; None for a fresh case the gold does not reproduce (not graded); a result with
    "gold_error" when the live gold run disagrees with the recording (a grader failure)."""
    if _budget_exceeded(a):
        return {"id": case["id"], "family": case.get("family"), "pass": False, "detail": "budget exceeded"}
    uid = a.uids.get()   # this case's own user: no other case's process can touch its files
    try:
        if _budget_exceeded(a):
            return {"id": case["id"], "family": case.get("family"), "pass": False, "detail": "budget exceeded"}
        return _grade_case(case, a, uid)
    finally:
        kill_uid(uid)
        a.uids.put(uid)


MAX_DETAIL_CHARS = 512

_DAT_NUM_RE = re.compile(r"^[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][-+]?\d+)?$")
_DAT_NUM_SUB_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][-+]?\d+)?")
_DAT_NAN_RE = re.compile(r"(?:^|[\s,])(?:[-+]?nan|[-+]?inf(?:inity)?)(?:$|[\s,])", re.I)
_DAT_STEP_RE = re.compile(r"^\s*(?:S\s+T\s+E\s+P|STEP)\s+(\d+)\b", re.I)
_DAT_INC_RE = re.compile(r"^\s*INCREMENT\s+(\d+)\b", re.I)
_DAT_HDR_TIME_RE = re.compile(
    r"\b(?:and|for|at)\s+(?:time|frequency)\s+([-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][-+]?\d+)?)",
    re.I,
)


def _excluded_time_close(g_t: float, c_t: float) -> bool:
    """Compare step/table endpoint times in excluded solver results with 5% relative tolerance."""
    if not (math.isfinite(g_t) and math.isfinite(c_t)):
        return False
    return abs(c_t - g_t) <= max(1e-9, 0.05 * abs(g_t))


def _ordered_endpoints_covered(g_ends: list[float], c_vals: list[float]) -> bool:
    """Verify candidate's ordered output times cover every gold step endpoint in order and end
    at gold's final endpoint (allowing adaptive intermediate increment counts)."""
    if not g_ends:
        return True
    if not c_vals:
        return False
    if not _excluded_time_close(g_ends[-1], c_vals[-1]):
        return False
    if len(g_ends) == 1:
        return True
    pos = 0
    limit = len(c_vals) - 1
    for target in g_ends[:-1]:
        found = False
        while pos < limit:
            if _excluded_time_close(target, c_vals[pos]):
                pos += 1
                found = True
                break
            pos += 1
        if not found:
            return False
    return True


def _frd_structural_summary(text: str, exact_vals: dict[int, tuple[str, list[float]]] | None = None):
    """Extract cross-build-invariant FRD structure and physical invariants: header/terminator,
    mesh node IDs & coordinates, exact 3C element IDs/types/connectivity, step & terminal-time
    coverage, distinct -4/-5 field definitions with entity sets, stored component widths, value
    finiteness, magnitude, spatial variation, and per-entity terminal checkpoint values."""
    lines = _split_lines(text)
    if not lines:
        return None, "empty .frd"
    has_1c = any(ln.lstrip().startswith("1C") for ln in lines[:10])
    has_9999 = any(ln.strip() == "9999" for ln in lines[-5:])
    in_block: str | None = None
    cur_field: str | None = None
    cur_comps: list[str] = []
    cur_stored_comps: list[str] = []
    cur_recs = 0
    cur_max = 0.0
    cur_min = float("inf")
    cur_max_v = float("-inf")
    cur_sum = 0.0
    cur_sum_sq = 0.0
    cur_cnt = 0
    cur_col_stats: dict[int, dict] = {}
    cur_comp_idx = 0
    cur_ent_id: int | None = None
    cur_ent_vals = 0
    cur_ent_vals_list: list[float] = []
    cur_blk_vals: dict[int, tuple[float, ...]] = {}
    cur_blk_eids: list[int] = []
    cur_blk_widths: set[int] = set()
    cur_elem_id: int | None = None
    cur_elem_type: int | None = None
    cur_elem_nodes: list[int] = []
    cur_step_no: int | None = None
    cur_hid: str | None = None
    cur_mode: str | None = None
    cur_100c_val: float | None = None
    cur_is_modal = False
    cur_is_complex_or_cyc = False
    node_ids: set[int] = set()
    nodes: dict[int, tuple[float, float, float]] = {}
    node_repr_mode = "frd5"
    elems: dict[int, tuple[int, tuple[int, ...]]] = {}
    elem_count = 0
    step_count = 0
    fields: dict[str, dict] = {}
    unclosed = 0

    def _flush_elem():
        nonlocal cur_elem_id, cur_elem_type, cur_elem_nodes
        if cur_elem_id is not None and cur_elem_type is not None:
            elems[cur_elem_id] = (cur_elem_type, tuple(cur_elem_nodes))
        cur_elem_id = None
        cur_elem_type = None
        cur_elem_nodes = []

    def _flush_res_ent():
        nonlocal cur_ent_id, cur_ent_vals, cur_ent_vals_list
        if cur_ent_id is not None:
            cur_blk_eids.append(cur_ent_id)
            cur_blk_widths.add(cur_ent_vals)
            cur_blk_vals[cur_ent_id] = tuple(cur_ent_vals_list)
        cur_ent_id = None
        cur_ent_vals = 0
        cur_ent_vals_list = []

    for ln_idx, ln in enumerate(lines):
        c3 = ln[:3].strip()
        ls = ln.lstrip()
        if c3 == "-4":
            _flush_elem()
            _flush_res_ent()
            toks = ln[3:].split()
            cur_field = toks[0] if toks else ""
            cur_comps = []
            cur_stored_comps = []
            cur_recs = 0
            cur_max = 0.0
            cur_min = float("inf")
            cur_max_v = float("-inf")
            cur_sum = 0.0
            cur_sum_sq = 0.0
            cur_cnt = 0
            cur_col_stats = {}
            cur_comp_idx = 0
            cur_blk_vals = {}
            cur_blk_eids = []
            cur_blk_widths = set()
            cur_nonfinite = 0
            cur_first_nonfinite = None
            in_block = "-4"
            unclosed += 1
        elif c3 == "-5" and in_block == "-4":
            toks = ln[3:].split()
            if toks:
                cur_comps.append(toks[0])
                exist = ln[33:38].strip() if len(ln) >= 38 else ""
                if exist != "1":
                    cur_stored_comps.append(toks[0])
        elif c3 == "-1":
            if in_block == "2C":
                start = _frd_start(ln)
                nid_s = ln[3:start].strip()
                vals = _frd_fields(ln, start=start, width=12)
                if not nid_s or len(vals) < 3:
                    return None, "malformed 2C node record"
                try:
                    nid = int(nid_s)
                    if exact_vals is not None and ln_idx in exact_vals:
                        node_repr_mode, ev = exact_vals[ln_idx]
                        coords = list(ev[:3])
                    else:
                        coords = [float(t.replace("D", "E").replace("d", "e")) for t in vals[:3]]
                except ValueError:
                    return None, "non-numeric 2C node record"
                if len(coords) < 3 or not all(math.isfinite(v) for v in coords):
                    return None, "non-finite 2C node coordinate"
                node_ids.add(nid)
                nodes[nid] = (coords[0], coords[1], coords[2])
            elif in_block == "3C":
                _flush_elem()
                etoks = ln[3:].split()
                if len(etoks) < 2:
                    return None, "malformed 3C element header"
                try:
                    cur_elem_id = int(etoks[0])
                    cur_elem_type = int(etoks[1])
                except ValueError:
                    return None, "non-numeric 3C element header"
                cur_elem_nodes = []
                elem_count += 1
            elif in_block == "-4":
                _flush_res_ent()
                start = _frd_start(ln)
                eid_s = ln[3:start].strip()
                try:
                    cur_ent_id = int(eid_s)
                except ValueError:
                    return None, f"malformed -1 entity id in {cur_field}"
                cur_comp_idx = 0
                if exact_vals is not None and ln_idx in exact_vals:
                    _, num_vals = exact_vals[ln_idx]
                    if not num_vals:
                        return None, f"empty -1 record in {cur_field}"
                    for v in num_vals:
                        if not math.isfinite(v):
                            cur_nonfinite += 1
                            if cur_first_nonfinite is None:
                                cur_first_nonfinite = v
                            cur_ent_vals_list.append(v)
                            cur_comp_idx += 1
                            continue
                        av = abs(v)
                        if av > cur_max:
                            cur_max = av
                        if v < cur_min:
                            cur_min = v
                        if v > cur_max_v:
                            cur_max_v = v
                        cur_sum += v
                        cur_sum_sq += v * v
                        cur_cnt += 1
                        cs_k = cur_col_stats.get(cur_comp_idx)
                        if cs_k is None:
                            cur_col_stats[cur_comp_idx] = {
                                "min_val": v, "max_val": v, "max_abs": av,
                                "sum_v": v, "sum_sq": v * v, "count": 1,
                            }
                        else:
                            if v < cs_k["min_val"]:
                                cs_k["min_val"] = v
                            if v > cs_k["max_val"]:
                                cs_k["max_val"] = v
                            if av > cs_k["max_abs"]:
                                cs_k["max_abs"] = av
                            cs_k["sum_v"] += v
                            cs_k["sum_sq"] += v * v
                            cs_k["count"] += 1
                        cur_ent_vals_list.append(v)
                        cur_comp_idx += 1
                    cur_ent_vals = len(num_vals)
                else:
                    toks = _frd_fields(ln, start=start, width=12)
                    if not toks:
                        toks = ln[start:].split()
                    if not toks:
                        return None, f"empty -1 record in {cur_field}"
                    for t in toks:
                        try:
                            v = float(t.replace("D", "E").replace("d", "e"))
                        except ValueError:
                            return None, f"non-numeric value {t!r} in {cur_field}"
                        if not math.isfinite(v):
                            cur_nonfinite += 1
                            if cur_first_nonfinite is None:
                                cur_first_nonfinite = t
                            cur_ent_vals_list.append(v)
                            cur_comp_idx += 1
                            continue
                        av = abs(v)
                        if av > cur_max:
                            cur_max = av
                        if v < cur_min:
                            cur_min = v
                        if v > cur_max_v:
                            cur_max_v = v
                        cur_sum += v
                        cur_sum_sq += v * v
                        cur_cnt += 1
                        cs_k = cur_col_stats.get(cur_comp_idx)
                        if cs_k is None:
                            cur_col_stats[cur_comp_idx] = {
                                "min_val": v, "max_val": v, "max_abs": av,
                                "sum_v": v, "sum_sq": v * v, "count": 1,
                            }
                        else:
                            if v < cs_k["min_val"]:
                                cs_k["min_val"] = v
                            if v > cs_k["max_val"]:
                                cs_k["max_val"] = v
                            if av > cs_k["max_abs"]:
                                cs_k["max_abs"] = av
                            cs_k["sum_v"] += v
                            cs_k["sum_sq"] += v * v
                            cs_k["count"] += 1
                        cur_ent_vals_list.append(v)
                        cur_comp_idx += 1
                    cur_ent_vals = len(toks)
                cur_recs += 1
        elif c3 == "-2":
            if in_block == "3C":
                if cur_elem_id is None:
                    return None, "stray -2 connectivity record without -1 element header"
                for t in ln[3:].split():
                    try:
                        cur_elem_nodes.append(int(t))
                    except ValueError:
                        return None, "non-numeric 3C connectivity node id"
            elif in_block == "-4":
                if cur_ent_id is None:
                    return None, f"stray -2 continuation in {cur_field}"
                start = _frd_start(ln)
                toks = _frd_fields(ln, start=start, width=12)
                if not toks:
                    toks = ln[start:].split()
                for t in toks:
                    try:
                        v = float(t.replace("D", "E").replace("d", "e"))
                    except ValueError:
                        return None, f"non-numeric continuation value {t!r} in {cur_field}"
                    if not math.isfinite(v):
                        cur_nonfinite += 1
                        if cur_first_nonfinite is None:
                            cur_first_nonfinite = t
                        cur_ent_vals_list.append(v)
                        cur_comp_idx += 1
                        continue
                    av = abs(v)
                    if av > cur_max:
                        cur_max = av
                    if v < cur_min:
                        cur_min = v
                    if v > cur_max_v:
                        cur_max_v = v
                    cur_sum += v
                    cur_sum_sq += v * v
                    cur_cnt += 1
                    cs_k = cur_col_stats.get(cur_comp_idx)
                    if cs_k is None:
                        cur_col_stats[cur_comp_idx] = {
                            "min_val": v, "max_val": v, "max_abs": av,
                            "sum_v": v, "sum_sq": v * v, "count": 1,
                        }
                    else:
                        if v < cs_k["min_val"]:
                            cs_k["min_val"] = v
                        if v > cs_k["max_val"]:
                            cs_k["max_val"] = v
                        if av > cs_k["max_abs"]:
                            cs_k["max_abs"] = av
                        cs_k["sum_v"] += v
                        cs_k["sum_sq"] += v * v
                        cs_k["count"] += 1
                    cur_ent_vals_list.append(v)
                    cur_comp_idx += 1
                cur_ent_vals += len(toks)
        elif c3 == "-3":
            _flush_elem()
            _flush_res_ent()
            if in_block == "-4" and cur_field is not None:
                unclosed = max(0, unclosed - 1)
                info = fields.setdefault(cur_field, {
                    "comps": set(),
                    "max_abs": 0.0,
                    "min_val": float("inf"),
                    "max_val": float("-inf"),
                    "sum_v": 0.0,
                    "sum_sq": 0.0,
                    "val_count": 0,
                    "col_stats": {},
                    "non_const_blocks": 0,
                    "recs": 0,
                    "blocks": 0,
                    "val_widths": set(),
                    "eid_sets": set(),
                    "has_dup_eids": False,
                    "step_order": [],
                    "step_times": {},
                    "step_modal": {},
                    "step_last": {},
                    "all_times": [],
                    "nonfinite_count": 0,
                    "first_nonfinite": None,
                })
                if cur_nonfinite > 0:
                    info["nonfinite_count"] += cur_nonfinite
                    if info["first_nonfinite"] is None:
                        info["first_nonfinite"] = cur_first_nonfinite
                if cur_comps:
                    info["comps"].add(tuple(cur_comps))
                if cur_max > info["max_abs"]:
                    info["max_abs"] = cur_max
                if cur_cnt > 0:
                    if cur_min < info["min_val"]:
                        info["min_val"] = cur_min
                    if cur_max_v > info["max_val"]:
                        info["max_val"] = cur_max_v
                    info["sum_v"] += cur_sum
                    info["sum_sq"] += cur_sum_sq
                    info["val_count"] += cur_cnt
                    blk_col_varies = any(
                        cs_k["count"] >= 2
                        and (cs_k["max_val"] - cs_k["min_val"]) > 1e-9 * max(1.0, cs_k["max_abs"])
                        for cs_k in cur_col_stats.values()
                    )
                    if blk_col_varies:
                        info["non_const_blocks"] += 1
                    for k_c, cs_k in cur_col_stats.items():
                        dst = info["col_stats"].get(k_c)
                        if dst is None:
                            info["col_stats"][k_c] = dict(cs_k)
                        else:
                            if cs_k["min_val"] < dst["min_val"]:
                                dst["min_val"] = cs_k["min_val"]
                            if cs_k["max_val"] > dst["max_val"]:
                                dst["max_val"] = cs_k["max_val"]
                            if cs_k["max_abs"] > dst["max_abs"]:
                                dst["max_abs"] = cs_k["max_abs"]
                            dst["sum_v"] += cs_k["sum_v"]
                            dst["sum_sq"] += cs_k["sum_sq"]
                            dst["count"] += cs_k["count"]
                info["recs"] += cur_recs
                info["blocks"] += 1
                info["val_widths"].update(cur_blk_widths)
                if cur_blk_eids:
                    if len(cur_blk_eids) != len(set(cur_blk_eids)):
                        info["has_dup_eids"] = True
                    info["eid_sets"].add(frozenset(cur_blk_eids))
                sk = cur_step_no
                if sk not in info["step_order"]:
                    info["step_order"].append(sk)
                if cur_100c_val is not None and math.isfinite(cur_100c_val):
                    info["step_times"].setdefault(sk, []).append(cur_100c_val)
                    info["all_times"].append((sk, cur_100c_val, cur_is_modal))
                if cur_is_modal:
                    info["step_modal"][sk] = True
                if cur_blk_vals:
                    info["step_last"][sk] = {
                        "vals": cur_blk_vals,
                        "comps": list(cur_stored_comps),
                        "modal": cur_is_modal,
                        "complex_or_cyc": cur_is_complex_or_cyc,
                        "val": cur_100c_val,
                    }
                cur_field = None
                cur_step_no = None
                cur_hid = None
                cur_mode = None
                cur_100c_val = None
                cur_is_modal = False
                cur_is_complex_or_cyc = False
            in_block = None
        elif ls.startswith("1PSTEP"):
            ptoks = ls.split()
            if len(ptoks) >= 4 and ptoks[3].isdigit():
                cur_step_no = int(ptoks[3])
        elif ls.startswith("1PHID"):
            ptoks = ls.split()
            cur_hid = ptoks[-1] if len(ptoks) >= 2 else None
        elif ls.startswith("1PMODE"):
            ptoks = ls.split()
            cur_mode = ptoks[-1] if len(ptoks) >= 2 else None
        elif ls.startswith("2C"):
            _flush_elem()
            _flush_res_ent()
            in_block = "2C"
        elif ls.startswith("3C"):
            _flush_elem()
            _flush_res_ent()
            in_block = "3C"
        elif ls.startswith("100C"):
            _flush_elem()
            _flush_res_ent()
            step_count += 1
            val_s = ln[12:24].strip() if len(ln) >= 24 else ""
            val_f = None
            if val_s and _DAT_NUM_RE.match(val_s):
                try:
                    val_f = float(val_s.replace("D", "E").replace("d", "e"))
                except ValueError:
                    val_f = None
            if val_f is None:
                htoks = ls.split()
                if len(htoks) > 2 and _DAT_NUM_RE.match(htoks[2]):
                    try:
                        val_f = float(htoks[2].replace("D", "E").replace("d", "e"))
                    except ValueError:
                        val_f = None
            ictype = ln[56:58].strip() if len(ln) >= 58 else ""
            cur_100c_val = val_f
            cur_is_modal = ("MODAL" in ln) or (ictype in ("2", "3", "4")) or (cur_mode is not None)
            cur_is_complex_or_cyc = (ictype == "3") or (cur_hid is not None)
            in_block = "100C"
    _flush_elem()
    _flush_res_ent()
    return {
        "has_1c": has_1c,
        "has_9999": has_9999,
        "node_ids": node_ids,
        "nodes": nodes,
        "node_repr_mode": node_repr_mode,
        "elems": elems,
        "elem_count": elem_count,
        "step_count": step_count,
        "fields": fields,
        "unclosed": unclosed,
    }, None


_DAT_FIXED_SET_HDR_PREFIXES = (
    "displacements",
    "velocities",
    "accelerations",
    "stresses",
    "strains",
    "mechanical strains",
    "elastic strains",
    "thermal strains",
    "forces",
    "temperatures",
    "heat flux",
)


def _dat_structural_summary(text: str):
    """Extract cross-build-invariant .dat structure: table headers preceding numeric rows,
    numeric row column widths, fixed-set entity IDs, numeric value ranges/variation, non-empty
    text lines, and NaN/Inf presence."""
    lines = _split_lines(text)
    nonempty = [ln.strip() for ln in lines if ln.strip()]
    if not nonempty:
        return None
    is_num_row = []
    row_widths: set[int] = set()
    first_ints: list[int | None] = []
    row_reals: list[list[float]] = []

    def _new_stat() -> dict:
        return {
            "min_val": float("inf"),
            "max_val": float("-inf"),
            "max_abs": 0.0,
            "sum_v": 0.0,
            "sum_sq": 0.0,
            "count": 0,
            "col_stats": {},
        }

    def _acc_stat(st: dict, vals: list[float]) -> None:
        cols = st["col_stats"]
        for k, v in enumerate(vals):
            if not math.isfinite(v):
                continue
            av = abs(v)
            if av > st["max_abs"]:
                st["max_abs"] = av
            if v < st["min_val"]:
                st["min_val"] = v
            if v > st["max_val"]:
                st["max_val"] = v
            st["sum_v"] += v
            st["sum_sq"] += v * v
            st["count"] += 1
            ck = cols.get(k)
            if ck is None:
                cols[k] = {
                    "min_val": v, "max_val": v, "max_abs": av,
                    "sum_v": v, "sum_sq": v * v, "count": 1,
                }
            else:
                if v < ck["min_val"]:
                    ck["min_val"] = v
                if v > ck["max_val"]:
                    ck["max_val"] = v
                if av > ck["max_abs"]:
                    ck["max_abs"] = av
                ck["sum_v"] += v
                ck["sum_sq"] += v * v
                ck["count"] += 1

    all_stat = _new_stat()
    for ln in nonempty:
        toks = ln.split()
        if len(toks) >= 2 and all(_DAT_NUM_RE.match(t) for t in toks):
            is_num_row.append(True)
            row_widths.add(len(toks))
            first_ints.append(int(toks[0]) if re.match(r"^\d+$", toks[0]) else None)
            reals = [
                float(t.replace("D", "E").replace("d", "e"))
                for t in toks[1:]
                if ("." in t or "e" in t or "E" in t or "d" in t or "D" in t)
            ]
            row_reals.append(reals)
            _acc_stat(all_stat, reals)
        else:
            is_num_row.append(False)
            first_ints.append(None)
            row_reals.append([])

    def _norm_hdr(s: str) -> str:
        return re.sub(r"\s+", " ", _DAT_NUM_SUB_RE.sub("#", s.lower())).strip()

    headers: set[str] = set()
    hdr_eids: dict[str, list[frozenset[int]]] = {}
    hdr_stats: dict[str, dict] = {}
    hdr_table_counts: dict[str, int] = {}
    hdr_times: dict[str, list[tuple[tuple[int, int], float]]] = {}
    hdr_step_order: dict[str, list[tuple[int, int]]] = {}
    hdr_step_last_time: dict[str, dict[tuple[int, int], float]] = {}
    hdr_notime_steps: dict[str, set[int]] = {}
    hdr_time_reset_step: dict[str, int] = {}
    hdr_prev_time: dict[str, float] = {}
    cur_step = 1
    prev_inc: int | None = None
    has_inc_markers = False
    for idx, ln in enumerate(nonempty):
        if is_num_row[idx] or not re.search(r"[A-Za-z]{3,}", ln):
            continue
        sm = _DAT_STEP_RE.match(ln)
        if sm is not None:
            cur_step = int(sm.group(1))
            prev_inc = None
            continue
        im = _DAT_INC_RE.match(ln)
        if im is not None:
            has_inc_markers = True
            inc_n = int(im.group(1))
            if prev_inc is not None and inc_n <= prev_inc:
                cur_step += 1
            prev_inc = inc_n
            continue
        first_num = next((j for j in range(idx + 1, min(len(nonempty), idx + 5)) if is_num_row[j]), None)
        if first_num is not None:
            nh = _norm_hdr(ln)
            headers.add(nh)
            hdr_table_counts[nh] = hdr_table_counts.get(nh, 0) + 1
            tm = _DAT_HDR_TIME_RE.search(ln)
            t_val = None
            if tm is not None:
                try:
                    t_val = float(tm.group(1).replace("D", "E").replace("d", "e"))
                except ValueError:
                    t_val = None
            if t_val is not None and math.isfinite(t_val):
                if not has_inc_markers and nh in hdr_prev_time and t_val < hdr_prev_time[nh] - 1e-12:
                    hdr_time_reset_step[nh] = hdr_time_reset_step.get(nh, 0) + 1
                hdr_prev_time[nh] = t_val
                sk = (cur_step, hdr_time_reset_step.get(nh, 0))
                hdr_times.setdefault(nh, []).append((sk, t_val))
                so = hdr_step_order.setdefault(nh, [])
                if sk not in so:
                    so.append(sk)
                hdr_step_last_time.setdefault(nh, {})[sk] = t_val
            else:
                hdr_notime_steps.setdefault(nh, set()).add(cur_step)
            st = hdr_stats.setdefault(nh, _new_stat())
            j = first_num
            eids = set()
            collect_eids = any(nh.startswith(pfx) for pfx in _DAT_FIXED_SET_HDR_PREFIXES) and " for set " in nh
            while j < len(nonempty) and is_num_row[j]:
                _acc_stat(st, row_reals[j])
                if collect_eids and first_ints[j] is not None:
                    eids.add(first_ints[j])
                j += 1
            if eids:
                hdr_eids.setdefault(nh, []).append(frozenset(eids))
    alpha_lines = {_norm_hdr(ln) for idx, ln in enumerate(nonempty)
                   if not is_num_row[idx] and re.search(r"[A-Za-z]{3,}", ln)}
    has_nan_inf = bool(_DAT_NAN_RE.search(text))
    return {
        "headers": headers,
        "hdr_eids": hdr_eids,
        "hdr_stats": hdr_stats,
        "hdr_table_counts": hdr_table_counts,
        "hdr_times": hdr_times,
        "hdr_step_order": hdr_step_order,
        "hdr_step_last_time": hdr_step_last_time,
        "hdr_notime_steps": hdr_notime_steps,
        "has_inc_markers": has_inc_markers,
        "all_stat": all_stat,
        "row_widths": row_widths,
        "num_rows": sum(is_num_row),
        "alpha_lines": alpha_lines,
        "has_nan_inf": has_nan_inf,
    }


def _check_excluded_field_invariants(label: str, g_st: dict, c_st: dict) -> str | None:
    """Verify robust physical invariants (plausible magnitude and non-collapsed spatial variation)
    for excluded solver result datasets while allowing generous cross-build numeric drift."""
    g_cnt = g_st.get("val_count", g_st.get("count", 0))
    c_cnt = c_st.get("val_count", c_st.get("count", 0))
    g_max = g_st["max_abs"]
    c_max = c_st["max_abs"]
    if g_max > 1e-9:
        if c_max == 0.0:
            return f"{label} is identically zero"
        if c_max < 1e-3 * g_max or c_max > 1e3 * g_max:
            return f"{label} magnitude ({c_max:.4g}) implausible vs gold ({g_max:.4g})"
    if g_cnt >= 2 and c_cnt >= 2:
        g_span = g_st["max_val"] - g_st["min_val"]
        c_span = c_st["max_val"] - c_st["min_val"]
        g_mean = g_st["sum_v"] / g_cnt
        g_std = math.sqrt(max(0.0, g_st["sum_sq"] / g_cnt - g_mean * g_mean))
        c_mean = c_st["sum_v"] / c_cnt
        c_std = math.sqrt(max(0.0, c_st["sum_sq"] / c_cnt - c_mean * c_mean))
        g_rel_span = g_span / max(g_max, 1e-30)
        c_rel_span = c_span / max(c_max, 1e-30)
        if g_span > 1e-9 * max(1.0, g_max) and g_std > 1e-9 * max(1.0, g_max) and g_rel_span >= 1e-3:
            if c_span == 0.0 or c_std == 0.0:
                return f"{label} has zero spatial variation (constant {c_st['min_val']:.6g})"
            if c_rel_span < min(1e-4, 0.01 * g_rel_span):
                return f"{label} spatial variation collapsed ({c_span:.4g} vs gold {g_span:.4g})"
            if ("blocks" in g_st and "non_const_blocks" in g_st
                    and g_st["blocks"] > 0 and g_st["non_const_blocks"] == g_st["blocks"]
                    and c_st.get("non_const_blocks", 0) < c_st.get("blocks", 0)):
                return (
                    f"{label} has constant-valued step block(s) "
                    f"({c_st['non_const_blocks']}/{c_st['blocks']} varying)"
                )
    # Per-component spatial variation check: pooling vector/tensor components into one flat list
    # would let a spatially constant vector [(1,0,0), (1,0,0), (1,0,0)] pass via max-min across
    # distinct components. Require at least one component column to vary spatially when gold has
    # spatially varying component columns (still allowing orthogonal modal basis rotations).
    g_cols = g_st.get("col_stats") or {}
    c_cols = c_st.get("col_stats") or {}
    g_varying_spans: list[float] = []
    g_varying_rels: list[float] = []
    for gc in g_cols.values():
        if gc["count"] < 2:
            continue
        gc_max = gc["max_abs"]
        gc_span = gc["max_val"] - gc["min_val"]
        gc_mean = gc["sum_v"] / gc["count"]
        gc_std = math.sqrt(max(0.0, gc["sum_sq"] / gc["count"] - gc_mean * gc_mean))
        gc_rel = gc_span / max(gc_max, 1e-30)
        if gc_span > 1e-9 * max(1.0, gc_max) and gc_std > 1e-9 * max(1.0, gc_max) and gc_rel >= 1e-3:
            g_varying_spans.append(gc_span)
            g_varying_rels.append(gc_rel)
    if g_varying_spans and c_cols:
        min_rel_req = min(1e-4, 0.01 * max(g_varying_rels))
        max_c_span = 0.0
        any_c_col_varies = False
        for cc in c_cols.values():
            if cc["count"] < 2:
                continue
            cc_max = cc["max_abs"]
            cc_span = cc["max_val"] - cc["min_val"]
            cc_mean = cc["sum_v"] / cc["count"]
            cc_std = math.sqrt(max(0.0, cc["sum_sq"] / cc["count"] - cc_mean * cc_mean))
            cc_rel = cc_span / max(cc_max, 1e-30)
            if cc_span > max_c_span:
                max_c_span = cc_span
            if cc_span > 0.0 and cc_std > 0.0 and cc_rel >= min_rel_req:
                any_c_col_varies = True
        if not any_c_col_varies or max_c_span < 1e-4 * max(g_varying_spans):
            return f"{label} is spatially constant across component columns"
    return None


def _check_excluded_spatial_pattern(label: str, fname: str, g_blk: dict, c_blk: dict) -> str | None:
    """Verify entity-ID-keyed spatial pattern agreement at a stable excluded-FRD checkpoint.
    Invariant to whole-record row reordering; allows generous cross-build solver drift and
    modal/sensitivity sign flips, while rejecting reversed or scrambled entity-to-value maps."""
    g_vals: dict[int, tuple[float, ...]] = g_blk["vals"]
    c_vals: dict[int, tuple[float, ...]] = c_blk["vals"]
    common_ids = sorted(set(g_vals) & set(c_vals))
    if len(common_ids) < 4:
        return None
    ncomp = len(g_vals[common_ids[0]])
    if ncomp <= 0:
        return None
    ids = [
        eid for eid in common_ids
        if len(g_vals[eid]) == ncomp and len(c_vals[eid]) == ncomp
        and all(math.isfinite(x) for x in g_vals[eid])
        and all(math.isfinite(x) for x in c_vals[eid])
    ]
    if len(ids) < 4:
        return None
    comps = g_blk.get("comps") or []
    unit_groups: dict[str, list[int]] = {}
    for k in range(ncomp):
        ug = _frd_unit_group(comps[k] if k < len(comps) else None)
        unit_groups.setdefault(ug, []).append(k)
    allow_sign_flip = bool(g_blk.get("modal")) or fname in ("SENS", "SENSI")
    n_ids = len(ids)
    for ug, comp_idxs in unit_groups.items():
        cov = 0.0
        vg = 0.0
        vc = 0.0
        ug_max = 0.0
        for k in comp_idxs:
            gx = [g_vals[eid][k] for eid in ids]
            cx = [c_vals[eid][k] for eid in ids]
            g_max_k = max(abs(x) for x in gx)
            if g_max_k > ug_max:
                ug_max = g_max_k
            g_span_k = max(gx) - min(gx)
            if g_span_k <= 1e-6 * max(1.0, g_max_k) or g_span_k / max(g_max_k, 1e-30) < 1e-2:
                continue
            mg = sum(gx) / n_ids
            mc = sum(cx) / n_ids
            for x, y in zip(gx, cx):
                dx = x - mg
                dy = y - mc
                cov += dx * dy
                vg += dx * dx
                vc += dy * dy
        if vg <= 0.0:
            continue
        if vc <= 0.0:
            return f"{label} ({ug}) is spatially constant across entities"
        corr = cov / math.sqrt(vg * vc)
        eff_corr = abs(corr) if allow_sign_flip else corr
        if eff_corr < 0.50:
            return f"{label} ({ug}) spatial pattern does not match gold (corr={corr:.3f})"
        if not allow_sign_flip and fname in ("DISP", "NDTEMP") and ug_max > 1e-9:
            zero_ids = [
                eid for eid in ids
                if max(abs(g_vals[eid][k]) for k in comp_idxs) <= 1e-9 * ug_max
            ]
            nz_ids = [
                eid for eid in ids
                if max(abs(g_vals[eid][k]) for k in comp_idxs) >= 0.1 * ug_max
            ]
            if len(zero_ids) >= max(2, n_ids // 10) and len(nz_ids) >= 2:
                c_zero_sq = sum(c_vals[eid][k] ** 2 for eid in zero_ids for k in comp_idxs)
                c_nz_sq = sum(c_vals[eid][k] ** 2 for eid in nz_ids for k in comp_idxs)
                c_zero_rms = math.sqrt(c_zero_sq / (len(zero_ids) * len(comp_idxs)))
                c_nz_rms = math.sqrt(c_nz_sq / (len(nz_ids) * len(comp_idxs)))
                if c_nz_rms > 0.0 and c_zero_rms > 0.5 * c_nz_rms:
                    return (
                        f"{label} ({ug}) violates zero-anchor spatial pattern "
                        f"(zero-entity RMS {c_zero_rms:.4g} vs active {c_nz_rms:.4g})"
                    )
    return None


def _check_excluded_result(name: str, gold: bytes, cand: bytes) -> tuple[bool, str]:
    """Structural & physical-integrity check for .frd/.dat outputs excluded from value grading
    for cross-build numeric stability: rejects 1-byte/dummy/truncated/corrupt outputs while
    preserving cross-build tolerance on unstable numeric values and increment counts."""
    if gold == cand:
        return True, "ok"
    if not cand or not cand.strip():
        return False, "empty output"
    if name.endswith(".frd"):
        g_bin, c_bin = is_binary(gold), is_binary(cand)
        if g_bin != c_bin:
            return False, "binary/text .frd format mismatch"
        g_exact = None
        c_exact = None
        if g_bin:
            if _frd_flags(gold) != _frd_flags(cand):
                return False, "binary .frd record format flags differ from gold"
            try:
                c_text_b, c_exact = frd_binary_decode(cand)
            except FrdError as e:
                return False, f"invalid binary .frd: {e}"
            try:
                g_text_b, g_exact = frd_binary_decode(gold)
            except FrdError:
                # Even if gold binary decode fails unexpectedly, require candidate to have valid
                # decoded FRD structure (header/terminator/records), never an unconditional pass.
                cs_fb, c_fb_err = _frd_structural_summary(c_text_b.decode("latin-1"), exact_vals=c_exact)
                if cs_fb is None or c_fb_err is not None or not cs_fb["has_9999"]:
                    return False, c_fb_err or "malformed binary .frd"
                for fname_fb, finfo_fb in cs_fb["fields"].items():
                    if finfo_fb["nonfinite_count"] > 0:
                        return False, f"non-finite value {finfo_fb['first_nonfinite']!r} in {fname_fb}"
                return True, "ok"
            g_text = g_text_b.decode("latin-1")
            c_text = c_text_b.decode("latin-1")
        else:
            g_text = gold.decode("latin-1")
            c_text = cand.decode("latin-1")
            if _CTRL_DELIM_RE.search(c_text) and not _CTRL_DELIM_RE.search(g_text):
                return False, "unexpected control delimiter character in .frd"
        cs, c_err = _frd_structural_summary(c_text, exact_vals=c_exact)
        if cs is None or c_err is not None:
            return False, c_err or "malformed .frd"
        gs, g_err = _frd_structural_summary(g_text, exact_vals=g_exact)
        if gs is None or g_err is not None:
            # Never bypass candidate validation on gold parse fallback: enforce basic FRD structure.
            g_lines = _split_lines(g_text)
            g_has_1c = any(ln.lstrip().startswith("1C") for ln in g_lines[:10])
            g_has_9999 = any(ln.strip() == "9999" for ln in g_lines[-5:])
            if g_has_1c and not cs["has_1c"]:
                return False, "missing 1C header record"
            if g_has_9999 and not cs["has_9999"]:
                return False, "missing 9999 terminator record"
            if not cs["node_ids"] and not cs["fields"]:
                return False, "empty FRD mesh and dataset records"
            for fname_fb, finfo_fb in cs["fields"].items():
                if finfo_fb["nonfinite_count"] > 0:
                    return False, f"non-finite value {finfo_fb['first_nonfinite']!r} in {fname_fb}"
            return True, "ok"
        if gs["has_1c"] and not cs["has_1c"]:
            return False, "missing 1C header record"
        if gs["has_9999"] and not cs["has_9999"]:
            return False, "missing 9999 terminator record"
        if cs["unclosed"] > 0 and gs["unclosed"] == 0:
            return False, "unclosed -4 dataset block (missing -3)"
        if cs["node_ids"] != gs["node_ids"]:
            return False, f"2C mesh node set mismatch (cand={len(cs['node_ids'])}, gold={len(gs['node_ids'])})"
        if gs["nodes"]:
            sorted_nids = sorted(gs["nodes"])
            g_flat: list[float] = []
            c_flat: list[float] = []
            ks: list[int] = []
            for nid in sorted_nids:
                g_flat.extend(gs["nodes"][nid])
                c_flat.extend(cs["nodes"][nid])
                ks.extend((0, 1, 2))
            rmode = gs.get("node_repr_mode", "frd5")
            coord_prec = 1e-12 if rmode == "float64" else (1e-6 if rmode == "float32" else 2e-6)
            coord_err = _compare_coords_extent(g_flat, c_flat, ks, prec_rel=coord_prec, label="2C NODES")
            if coord_err:
                return False, coord_err
        if cs["elem_count"] != gs["elem_count"]:
            return False, f"3C mesh element count {cs['elem_count']} != gold {gs['elem_count']}"
        if cs["elems"] != gs["elems"]:
            return False, "3C element types or -2 connectivity differ from gold"
        if gs["nodes"] and gs["elems"]:
            frd_elems = [
                (eid, _FRD_ELEM_SHAPE[etyp][0], list(conn))
                for eid, (etyp, conn) in gs["elems"].items()
                if etyp in _FRD_ELEM_SHAPE
            ]
            if frd_elems:
                elem_err = _check_elements_geometry(
                    gs["nodes"], cs["nodes"], frd_elems,
                    repr_mode=gs.get("node_repr_mode", "frd5"),
                    label="FRD mesh",
                )
                if elem_err:
                    return False, elem_err
        if gs["step_count"] > 0 and cs["step_count"] == 0:
            return False, "missing 100C result step blocks"
        for fname_c, cinfo_c in cs["fields"].items():
            if cinfo_c["nonfinite_count"] > 0 and gs["fields"].get(fname_c, {}).get("nonfinite_count", 0) == 0:
                return False, f"non-finite value {cinfo_c['first_nonfinite']!r} in {fname_c}"
        for fname, ginfo in gs["fields"].items():
            if fname not in cs["fields"]:
                return False, f"missing -4 result block {fname}"
            cinfo = cs["fields"][fname]
            if ginfo["val_count"] > 0 and cinfo["val_count"] == 0:
                return False, f"all values in {fname} are non-finite"
            if ginfo["recs"] > 0 and cinfo["recs"] == 0:
                return False, f"empty -4 result block {fname}"
            if ginfo["comps"] and not (ginfo["comps"] & cinfo["comps"]):
                return False, f"component definitions for {fname} differ from gold"
            if ginfo["val_widths"] and cinfo["val_widths"] != ginfo["val_widths"]:
                return False, (
                    f"stored component width for {fname} {sorted(cinfo['val_widths'])} "
                    f"!= gold {sorted(ginfo['val_widths'])}"
                )
            if not ginfo["has_dup_eids"] and cinfo["has_dup_eids"]:
                return False, f"duplicate entity IDs inside -4 result block {fname}"
            if ginfo["eid_sets"] and not cinfo["eid_sets"].issubset(ginfo["eid_sets"]):
                return False, f"entity ID set for -4 result block {fname} differs from gold"
            inv_err = _check_excluded_field_invariants(f"result field {fname}", ginfo, cinfo)
            if inv_err:
                return False, inv_err
            g_steps = [sk for sk in ginfo["step_order"] if ginfo["step_times"].get(sk)]
            if g_steps:
                use_step_ids = (
                    all(sk is not None for sk in g_steps)
                    and any(sk is not None for sk in cinfo["step_order"])
                )
                if use_step_ids:
                    for sk in g_steps:
                        g_ts = ginfo["step_times"][sk]
                        c_ts = cinfo["step_times"].get(sk)
                        if not c_ts:
                            return False, (
                                f"result field {fname} missing step {sk} "
                                f"(gold terminal value {g_ts[-1]:.6g})"
                            )
                        if not _excluded_time_close(g_ts[-1], c_ts[-1]):
                            return False, (
                                f"result field {fname} step {sk} terminal value "
                                f"{c_ts[-1]:.6g} != gold {g_ts[-1]:.6g}"
                            )
                        if ginfo["step_modal"].get(sk) and len(c_ts) < len(g_ts):
                            return False, (
                                f"result field {fname} step {sk} has {len(c_ts)} mode block(s) "
                                f"< gold {len(g_ts)}"
                            )
                else:
                    g_ends = [ginfo["step_times"][sk][-1] for sk in g_steps]
                    c_vals_t = [v for _, v, _ in cinfo["all_times"] if v is not None]
                    if not _ordered_endpoints_covered(g_ends, c_vals_t):
                        return False, (
                            f"result field {fname} did not reach gold step endpoint(s) "
                            f"{[round(x, 6) for x in g_ends]}"
                        )
            for sk in ginfo["step_order"]:
                g_blk = ginfo["step_last"].get(sk)
                if g_blk is None:
                    continue
                c_blk = cinfo["step_last"].get(sk)
                if c_blk is None and len(ginfo["step_order"]) == 1 and len(cinfo["step_last"]) == 1:
                    c_blk = next(iter(cinfo["step_last"].values()))
                if c_blk is None:
                    continue
                if g_blk.get("complex_or_cyc"):
                    continue
                if g_blk.get("modal"):
                    g_ts = ginfo["step_times"].get(sk, [])
                    g_last_f = g_blk.get("val")
                    if (
                        g_last_f is not None
                        and len(g_ts) > 1
                        and any(
                            abs(f - g_last_f) <= 0.01 * max(abs(f), abs(g_last_f), 1e-30)
                            for f in g_ts[:-1]
                        )
                    ):
                        continue
                step_lbl = f" step {sk}" if sk is not None else ""
                sp_err = _check_excluded_spatial_pattern(
                    f"result field {fname}{step_lbl}", fname, g_blk, c_blk,
                )
                if sp_err:
                    return False, sp_err
        return True, "ok"
    if name.endswith(".dat"):
        if is_binary(cand) and not is_binary(gold):
            return False, "unexpected binary content in .dat"
        g_text = gold.decode("latin-1")
        c_text = cand.decode("latin-1")
        if _CTRL_DELIM_RE.search(c_text) and not _CTRL_DELIM_RE.search(g_text):
            return False, "unexpected control delimiter character in .dat"
        gs = _dat_structural_summary(g_text)
        if gs is None:
            return True, "ok"
        cs = _dat_structural_summary(c_text)
        if cs is None:
            return False, "empty .dat"
        if cs["has_nan_inf"] and not gs["has_nan_inf"]:
            return False, "non-finite NaN/Inf values in .dat"
        if gs["num_rows"] > 0:
            if cs["num_rows"] == 0:
                return False, "missing numeric result rows in .dat"
            if gs["row_widths"] and not (gs["row_widths"] & cs["row_widths"]):
                return False, f".dat numeric row column counts {sorted(cs['row_widths'])} do not match gold {sorted(gs['row_widths'])}"
        missing_hdrs = sorted(gs["headers"] - cs["headers"])
        if missing_hdrs:
            return False, f"missing .dat result section header: {missing_hdrs[0][:80]}"
        for nh, g_sets in gs["hdr_eids"].items():
            if len(set(g_sets)) == 1:
                want_eids = g_sets[0]
                c_sets = cs["hdr_eids"].get(nh, [])
                if not c_sets or any(s != want_eids for s in c_sets):
                    return False, f".dat fixed-set entities under '{nh[:60]}' differ from gold"
        dat_inv_err = _check_excluded_field_invariants(".dat numeric results", gs["all_stat"], cs["all_stat"])
        if dat_inv_err:
            return False, dat_inv_err
        for nh, g_st in gs["hdr_stats"].items():
            c_st = cs["hdr_stats"].get(nh)
            if c_st is not None:
                h_err = _check_excluded_field_invariants(f".dat table '{nh[:50]}'", g_st, c_st)
                if h_err:
                    return False, h_err
        for nh in sorted(gs["headers"]):
            g_so = gs["hdr_step_order"].get(nh, [])
            if g_so:
                g_ends = [gs["hdr_step_last_time"][nh][sk] for sk in g_so]
                c_vals_t = [tv for _, tv in cs["hdr_times"].get(nh, [])]
                if not _ordered_endpoints_covered(g_ends, c_vals_t):
                    return False, (
                        f".dat table '{nh[:50]}' missing step endpoint(s) "
                        f"(cand last {c_vals_t[-1] if c_vals_t else None} vs gold {[round(x, 6) for x in g_ends]})"
                    )
            else:
                g_cnt = gs["hdr_table_counts"].get(nh, 0)
                c_cnt = cs["hdr_table_counts"].get(nh, 0)
                if not gs["has_inc_markers"] and c_cnt < g_cnt:
                    return False, f".dat table '{nh[:50]}' table count {c_cnt} < gold {g_cnt}"
                if gs["has_inc_markers"]:
                    g_ns = len(gs["hdr_notime_steps"].get(nh, set()))
                    c_ns = len(cs["hdr_notime_steps"].get(nh, set()))
                    if c_ns < g_ns:
                        return False, f".dat table '{nh[:50]}' step count {c_ns} < gold {g_ns}"
        if gs["num_rows"] == 0 and gs["alpha_lines"]:
            if not (gs["alpha_lines"] & cs["alpha_lines"]):
                return False, "missing expected text content in .dat"
        return True, "ok"
    return True, "ok"


def _clip_detail(msg: str, limit: int = MAX_DETAIL_CHARS) -> str:
    if len(msg) <= limit:
        return msg
    return msg[:limit - 3] + "..."


def _is_integrated_job_cgx_case(case: dict) -> tuple[list[str], dict] | None:
    """Return (job_names, cgx_step) when `case` runs one or more ccx `job` steps followed by a
    final `cgx` postprocessing step (e.g. x_result_*)."""
    steps = case.get("steps")
    if not isinstance(steps, list) or len(steps) < 2:
        return None
    last_step = steps[-1]
    if not isinstance(last_step, dict) or "cgx" not in last_step:
        return None
    job_names = [s["job"] for s in steps[:-1] if isinstance(s, dict) and "job" in s]
    if not job_names:
        return None
    return job_names, last_step


def _run_gold_cgx_on_cand_frd(
    case: dict, a, cand_files: dict[str, bytes], job_names: list[str], cgx_step: dict,
) -> tuple[int, dict[str, bytes]] | None:
    """Replay ONLY the final cgx step using the trusted gold cgx binary on the candidate's
    already-validated solver FRD output(s) in a fresh isolated work directory, so valid solver
    drift, near-tied extrema node switches, or modal sign/basis changes never fail postprocessing."""
    if not getattr(a, "gold_bin", None) or not getattr(a, "workroot", None):
        return None
    gold_cgx = Path(a.gold_bin) / "cgx"
    if not gold_cgx.is_file():
        return None
    work = Path(a.workroot) / case["id"]
    src = Path(a.bundle) / case.get("set", "")
    step_home = work.parent / f"{case['id']}.cgx_ref.home"
    step_tmp = work.parent / f"{case['id']}.cgx_ref.tmp"
    logs = [work.parent / f"{case['id']}.cgx_ref{s}" for s in (".stdout", ".stderr")]
    for d in (work, step_home, step_tmp):
        shutil.rmtree(d, ignore_errors=True)
    try:
        work.parent.mkdir(parents=True, exist_ok=True)
        work.mkdir(mode=0o700)
        step_home.mkdir(mode=0o700)
        step_tmp.mkdir(mode=0o700)
        for f in case.get("inputs", []):
            shutil.copy(src / f, work / Path(f).name)
        for fname, content in case.get("inline_files", {}).items():
            if "/" in fname or fname in (".", ".."):
                continue
            (work / fname).write_text(content)
        for j in job_names:
            for ext in (".frd", ".dat"):
                fn = f"{j}{ext}"
                if fn in cand_files and "/" not in fn:
                    (work / fn).write_bytes(cand_files[fn])
        base = snapshot(work)
        env = {
            "PATH": f"{a.gold_bin}:/usr/bin:/bin",
            "HOME": str(step_home),
            "TMPDIR": str(step_tmp),
            "OMP_NUM_THREADS": "1",
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
        }
        argv = [str(Path(a.gold_bin) / "cgx"), "-bg", cgx_step["cgx"]]
        run_argv, preexec = _wrap_argv(argv, use_nonet=False)
        fds = [os.open(lp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600) for lp in logs]
        lo, le = os.fdopen(fds[0], "wb"), os.fdopen(fds[1], "wb")
        rc = 127
        with lo, le:
            try:
                p = subprocess.Popen(
                    run_argv, cwd=work, env=env, stdout=lo, stderr=le,
                    stdin=subprocess.DEVNULL, start_new_session=True, preexec_fn=preexec,
                )
            except OSError:
                return None
            try:
                p.wait(timeout=a.timeout)
                rc = p.returncode
            except subprocess.TimeoutExpired:
                rc = 124
            finally:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if p.poll() is None:
                    p.wait()
        out_err = []
        for lp in logs:
            with open(lp, "rb") as lf:
                out_err.append(lf.read(MAX_FILE + 1))
        files = read_outputs(work, base or {}, 1)
        files["stdout"], files["stderr"] = out_err
        if markers(files) or rc in (124, 127) or rc < 0:
            return None
        return rc, files
    finally:
        for lp in logs:
            lp.unlink(missing_ok=True)
        for d in (work, step_home, step_tmp):
            shutil.rmtree(d, ignore_errors=True)


def _grade_case(case, a, uid):
    fixed = case.get("family") == "cli" or case.get("live")   # graded live, but must be gradable

    def gold_error(msg):
        return {"id": case["id"], "family": case.get("family"), "pass": None, "gold_error": _clip_detail(msg)}

    def fail(detail):
        return {"id": case["id"], "family": case.get("family"), "pass": False, "detail": _clip_detail(detail)}
    # the gold and the candidate share /work/<id>; one at a time per case
    rg, fg = run_case(case, a.bundle, a.gold_bin, None, a.timeout, a.workroot)
    if markers(fg):
        return gold_error(f"the gold: {markers(fg)}")
    graded = case.get("graded")
    auto_graded: set[str] = set()
    if graded is None:  # fresh and live decks: the gold run twice decides what is graded
        rg2, fg2 = run_case(case, a.bundle, a.gold_bin, None, a.timeout, a.workroot)
        if rg2 != rg or rg in (124, 127) or rg < 0 or markers(fg2) or stalled(fg) or stalled(fg2):
            return gold_error(f"gold exits {rg} then {rg2}"
                              + (f", {stalled(fg) or stalled(fg2)} is a timeout" if stalled(fg) or stalled(fg2) else "")) \
                if fixed else None
        graded = [n for n, b in fg.items() if gradable(n) and n in fg2 and (b.strip() or is_stream(n))
                  and (not is_binary(b) or gradable_binary(n, b))
                  and compare(n, b, fg2[n], output_kind(n, case))[0]]
        if fixed:
            has_usable = [n for n in graded if not (n.split("@")[0] == "stderr" or n.startswith("rc@"))]
        else:
            # Fresh solver decks must produce at least one stable non-stream result file (not stdout alone)
            has_usable = [n for n in graded if not is_stream(n)]
        if not has_usable:
            return gold_error("no stable output to grade") if fixed else None
        unstable = [n for n in case.get("require", []) if n not in graded]
        if unstable:
            return gold_error(f"{unstable[0]} not stable over two gold runs")
    else:  # recorded case: the live gold must reproduce the recording, or the grader is broken
        graded = [n for n in graded if gradable(n)]
        missing = [n for n in graded if n not in fg]
        if rg != case.get("rc", rg) or missing or stalled(fg):
            # a slow machine or a stall at any step: retry the gold once with five times the time limit
            rg, fg = run_case(case, a.bundle, a.gold_bin, None, a.timeout * 5, a.workroot)
            missing = [n for n in graded if n not in fg]
        if markers(fg):
            return gold_error(f"the gold: {markers(fg)}")
        if stalled(fg):
            return gold_error(f"the gold's {stalled(fg)} is a timeout or a failed start")
        if rg != case.get("rc", rg) or missing:
            return gold_error(f"gold exit {rg} (recorded {case.get('rc')}), missing {missing[:3]}")
        # an output the gold leaves empty (a file opened and never written) is not content-graded
        # (its emptiness parity is still enforced below via unexpected_nonempty)
        graded = [n for n in graded if is_stream(n) or fg[n].strip()] or graded
        # Auto-promote strictly newly supported formats (.vtu, .mtx) omitted from the recorded list
        # after confirming stability over a second live gold run, without undoing package.py's
        # cross-thread/arm64/alt-build stability exclusions for .dat/.frd.
        ungraded = [
            n for n in sorted(fg)
            if not is_stream(n) and not n.endswith("/")
            and n not in graded
            and n.endswith(AUTO_GRADED_SUFFIXES)
            and gradable(n)
            and not n.endswith(REQUIRED_PRIVATE)
            and fg[n].strip()
            and (not is_binary(fg[n]) or gradable_binary(n, fg[n]))
        ]
        if ungraded:
            rg2, fg2 = run_case(case, a.bundle, a.gold_bin, None, a.timeout, a.workroot)
            if rg2 == rg and not markers(fg2) and not stalled(fg2):
                for n in ungraded:
                    if n in fg2 and fg2[n].strip():
                        try:
                            if compare(n, fg[n], fg2[n], output_kind(n, case))[0]:
                                graded.append(n)
                                auto_graded.add(n)
                        except FrdError:
                            pass
    if _budget_exceeded(a):
        return {"id": case["id"], "family": case.get("family"), "pass": False, "detail": "budget exceeded"}
    rc, fc = run_case(case, a.bundle, a.cand_bin, uid, a.timeout, a.workroot)
    res = {"id": case["id"], "family": case.get("family"), "pass": True, "detail": "ok"}
    bad = markers(fc)
    if bad:
        return fail(bad)
    if rc != rg:
        return fail(f"exit code {rc}, gold {rg}")
    # every file the gold writes must be written (also those not compared: unstable values)
    absent = sorted(n for n in fg if not is_stream(n) and n not in fc
                    and (not optional(n) or n.endswith(REQUIRED_PRIVATE)))
    if absent:
        return fail(f"{absent[0]} not written")
    hollow = sorted(n for n in fg if not is_stream(n) and not n.endswith("/")
                    and not optional(n) and fg[n] and not fc.get(n))
    if hollow:
        return fail(f"{hollow[0]} is empty")
    unexpected_nonempty = sorted(
        n for n in fg if not is_stream(n) and not n.endswith("/")
        and not optional(n) and not fg[n] and fc.get(n)
    )
    if unexpected_nonempty:
        return fail(f"{unexpected_nonempty[0]} is not empty (gold left it empty)")
    fg3_cache = None
    integ = _is_integrated_job_cgx_case(case)
    cgx_ref_cache: tuple[int, dict[str, bytes]] | None = None
    cgx_ref_tried = False
    solver_names: set[str] = set()
    validated_frds: list[str] = []
    ordered_graded = list(graded)
    if integ is not None:
        job_names, cgx_step = integ
        job_prefixes = tuple(f"{j}." for j in job_names)
        solver_graded = [n for n in graded if "@" in n or n.startswith(job_prefixes)]
        cgx_graded = [n for n in graded if n not in set(solver_graded)]
        solver_names = set(solver_graded)
        ordered_graded = solver_graded + cgx_graded
        validated_frds = [
            f"{j}.frd" for j in job_names
            if f"{j}.frd" in solver_names and f"{j}.frd" in fg and f"{j}.frd" in fc
        ]
    for name in ordered_graded:
        if name not in fc:
            return fail(f"{name} not written")
        try:
            ok, msg = compare(name, fg[name], fc[name], output_kind(name, case))
        except FrdError as e:
            return gold_error(f"the gold's {name} does not decode: {e}")
        except (ValueError, OverflowError) as e:
            ok, msg = False, f"invalid candidate numeric output: {e}"
        if (
            not ok
            and integ is not None
            and name not in solver_names
            and validated_frds
            and any(fc[f] != fg[f] for f in validated_frds)
        ):
            # Solver FRD already passed compare_frd with accepted numerical/modal differences:
            # run trusted gold cgx on the exact same validated candidate FRD to judge postprocessing
            # fairly (handling small solver drift, near-tied extrema nodes, and modal sign/basis flips).
            if not cgx_ref_tried:
                cgx_ref_tried = True
                cgx_ref_cache = _run_gold_cgx_on_cand_frd(case, a, fc, integ[0], integ[1])
            if cgx_ref_cache is not None:
                ref_rc, ref_files = cgx_ref_cache
                if ref_rc == rc and name in ref_files:
                    try:
                        ok, msg = compare(name, ref_files[name], fc[name], output_kind(name, case))
                    except (FrdError, ValueError, OverflowError):
                        pass
        if not ok and name in auto_graded:
            # Verify on a 3rd gold run that an auto-promoted output is genuinely deterministic before
            # failing the candidate (prevents rare gold nondeterminism from flaking oracle=1.0).
            if fg3_cache is None:
                rg3, fg3 = run_case(case, a.bundle, a.gold_bin, None, a.timeout, a.workroot)
                fg3_cache = fg3 if (rg3 == rg and not markers(fg3) and not stalled(fg3)) else {}
            if name not in fg3_cache or not compare(name, fg[name], fg3_cache[name], output_kind(name, case))[0]:
                continue
        if not ok:
            return fail(f"{name}: {msg}")
    if rg == 0:
        graded_set = set(graded)
        for name in sorted(fg):
            if (is_stream(name) or name.endswith("/") or name in graded_set
                    or optional(name) or name.endswith(REQUIRED_PRIVATE)
                    or not fg[name].strip() or not name.endswith((".frd", ".dat"))):
                continue
            ok, msg = _check_excluded_result(name, fg[name], fc.get(name, b""))
            if not ok:
                return fail(f"{name} (structural): {msg}")
    extra = sorted(n for n in fc if not is_stream(n) and n not in fg and not optional(n))
    if extra:
        return fail(f"wrote {_safe_name(extra[0])}, which the gold does not write"
                    + (f" (and {len(extra) - 1} more)" if len(extra) > 1 else ""))
    return res


def fresh_cases(seed, outdir: Path):
    d = outdir / "fresh"
    subprocess.run([sys.executable, str(HERE / "harvest/gen_cases.py"), str(d), "--seed", str(seed)],
                   check=True, stdout=subprocess.DEVNULL)
    rows = [json.loads(l) for l in (d / "cases.jsonl").read_text().splitlines()]
    return [dict(r, family="fresh", set="") for r in rows], d


FRESH_MIN_SHARE = 0.5   # of a procedure's generated decks that must be graded (the gold reproduces them)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("graded", type=Path); ap.add_argument("bundle", type=Path); ap.add_argument("out", type=Path)
    ap.add_argument("--cand-bin", type=Path, required=True); ap.add_argument("--gold-bin", type=Path, default=Path("/opt/gold/bin"))
    ap.add_argument("--uid", type=int, default=20001, help="first of --jobs users, one per concurrent case")
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--timeout", type=int, default=120); ap.add_argument("--workroot", type=Path, default=Path("/work"))
    ap.add_argument("--fresh-seed", type=int); ap.add_argument("--limit", type=int)
    ap.add_argument("--budget", type=int, default=GRADE_BUDGET)
    a = ap.parse_args()
    a.jobs = max(1, min(a.jobs, MAX_JOBS))
    a.uids = queue.Queue()
    for k in range(a.jobs):
        a.uids.put(a.uid + k)
    for d in (a.out, a.workroot):   # created fresh by root: nothing left in them by anyone else
        if d.is_symlink() or d.is_file():
            d.unlink()
        elif d.exists():
            shutil.rmtree(d)
    a.out.mkdir(mode=0o700, parents=True); a.workroot.mkdir(parents=True)
    os.chmod(a.out, 0o700)   # results and gold details: root only
    os.chmod(a.workroot, 0o755)
    global _NONET_SCRIPT
    _NONET_SCRIPT = _stage_nonet_script(a.workroot)
    cases = [json.loads(l) for l in a.graded.read_text().splitlines() if l.strip()]
    # command-line forms (no recorded outputs: graded by two live gold runs, like fresh decks)
    cli = HERE / "harvest/data/cli.jsonl"
    if not cli.is_file():
        sys.exit(f"GRADER ERROR: {cli} missing")
    cases += [json.loads(l) for l in cli.read_text().splitlines() if l.strip()]
    if a.limit:
        cases = cases[:a.limit]
    recorded = [c for c in cases if c.get("graded") is not None or c.get("family") == "cli" or c.get("live")]
    expected_families = sorted({c.get("family") for c in recorded} | {"cli"} | ({"fresh"} if a.fresh_seed is not None else set()))
    t0 = time.time()
    a.deadline = time.monotonic() + a.budget
    results, fresh_procs = [], {}   # fresh decks per procedure: generated, graded
    with ThreadPoolExecutor(a.jobs) as ex, open(a.out / "results.jsonl", "w") as f:
        for r in ex.map(lambda c: grade_case(c, a, None), cases):
            if r is not None:   # None: a case graded by live gold runs that the gold does not reproduce
                results.append(r); f.write(json.dumps(r) + "\n")
        if a.fresh_seed is not None:
            fresh, d = fresh_cases(a.fresh_seed, a.out)
            bundle = a.bundle
            a.bundle = d
            for c, r in zip(fresh, ex.map(lambda c: grade_case(c, a, None), fresh)):
                s_ = fresh_procs.setdefault(c["proc"], {"generated": 0, "graded": 0})
                s_["generated"] += 1
                if r is not None:
                    s_["graded"] += 1
                    results.append(r); f.write(json.dumps(r) + "\n")
            a.bundle = bundle
    gold_errors = [r for r in results if r.get("pass") is None]
    results = [r for r in results if r.get("pass") is not None]
    fam = {}
    for r in results:
        s_ = fam.setdefault(r["family"], {"passed": 0, "total": 0})
        s_["total"] += 1; s_["passed"] += r["pass"]
    for s_ in fam.values():
        s_["share"] = s_["passed"] / s_["total"] if s_["total"] else 0.0
    summary = {"families": fam, "cases": len(results), "passed": sum(r["pass"] for r in results),
               "seconds": round(time.time() - t0), "fresh_seed": a.fresh_seed, "gold_errors": len(gold_errors),
               "budget_exceeded": sum(1 for r in results if r.get("detail") == "budget exceeded"),
               "expected_families": expected_families, "fresh_procedures": fresh_procs}
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({k: v for k, v in summary.items() if k != "families"}))
    if summary["passed"] < summary["cases"]:
        failures = [r for r in results if not r["pass"]]
        print(f"FAILED CASES ({len(failures)} total, showing first {min(20, len(failures))}):", file=sys.stderr)
        for r in failures[:20]:
            print(f"  {r['id']} [{r.get('family')}]: {_clip_detail(str(r.get('detail', '')), 200)}", file=sys.stderr)
    # grader failures: the gold did not reproduce its recording, or no fresh case could be graded
    if gold_errors:
        print(f"GRADER ERROR: {len(gold_errors)} recorded cases not reproduced by the gold, e.g. "
              f"{gold_errors[0]['id']}: {gold_errors[0]['gold_error']}", file=sys.stderr)
        sys.exit(2)
    # the roster: every recorded case has a result and every family is scored
    done = {r["id"] for r in results}
    lost = [c["id"] for c in recorded if c["id"] not in done]
    if lost:
        print(f"GRADER ERROR: {len(lost)} recorded cases have no result, e.g. {lost[0]}", file=sys.stderr)
        sys.exit(2)
    for need in expected_families:
        if need not in fam:
            print(f"GRADER ERROR: no {need} case could be graded", file=sys.stderr)
            sys.exit(2)
    # fresh decks the gold does not reproduce are not graded; no procedure may thin out that way
    thin = [f"{p} ({s_['graded']} of {s_['generated']})" for p, s_ in sorted(fresh_procs.items())
            if s_["graded"] < FRESH_MIN_SHARE * s_["generated"]]
    if thin:
        print(f"GRADER ERROR: too few fresh decks graded for {', '.join(thin)}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

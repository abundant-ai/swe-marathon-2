"""Replay recorded cases against a submission and score them.

replay.py REC_DIR CANDIDATE_BIN OUT_DIR --data D --examples E --gen G [--jobs N] [--limit N]

Every step runs at the same fixed path as when it was recorded (/tmp/cases/<group>), in a
fresh copy of the data tree. Before a step that read files an earlier step wrote, the gold's
copies of those files (the step's recorded fixtures) are put in place, so each step is graded
on its own. A step passes when its exit code, its console messages (ECHO, WARNING, ERROR, ...
lines), its stdout and every file the gold wrote match by compare.py's rules, and it wrote no
file the gold did not. Steps whose recording was unstable on the gold are graded only on what
was stable. The reward is the mean over families of the share of steps passed.
"""

import argparse
import collections
import concurrent.futures as cf
import errno
import itertools
import json
import multiprocessing
import os
import pwd
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nonet
import safeio
from compare import MESH, _mask_summary_time, compare, ext_of, is_summary_json
from record import MESSAGE, TIMEOUT, TIMING, XFAIL, build_tree, normalise


def family(case):
    """Scoring family of a case, from where it came from."""
    s = case["suite"]
    if case["source"] == "gen":
        head = s.split("-")[0]
        return {
            "cli": "command-line",
            "defines": "command-line",
            "summary": "command-line",
            "customizer": "customizer",
            "export": "export-3d",
            "export2d": "export-2d",
            "import": "import",
            "png": "render",
            "animate": "render",
            "lang": "language",
        }.get(head, head)
    if s in ("echo", "dump", "astdump", "csgterm") or s.startswith(
        ("ast", "customizer", "export-param")
    ):
        return (
            "language"
            if not s.startswith(("customizer", "export-param"))
            else "customizer"
        )
    if s.startswith("export_import_pngtest"):
        return (
            "import"
            if s.endswith(("-csg",))
            else "export-3d"
            if not s.endswith(("-svg", "-dxf"))
            else "export-2d"
        )
    if s.startswith(("export-svg", "export_pngtest", "svg")):
        return "export-2d"
    if s.startswith("export") or s in ("shouldfail",):
        return "export-3d"
    if s == "ctest":
        return "command-line"
    return "render"


# When the harness runs as root, the submission runs as this user (it cannot read the
# recorded answers, which stay root-only).
RUN_AS = int(os.environ.get("OPENSCAD_RUN_AS", "0")) if os.geteuid() == 0 else 0
WORKER_UID = RUN_AS
SUB_XAUTH = os.environ.get("OPENSCAD_SUB_XAUTH", "")
SUMMARY_NOISE = re.compile(
    r"^\s*(Total rendering time|Rendering finished|Geometries in cache|Geometry cache size"
    r"|CGAL Polyhedrons in cache|CGAL cache size|Used file cache size|Saved backup file"
    r"|Compiling design|Compile and preview finished)"
)
SUMMARY_MESH_COUNTS = re.compile(
    r"(?m)^(\s*(?:Vertices|Facets|Triangles|Halfedges|Edges|Halffacets):)\s*[1-9]\d*\b"
)
CLI_STDERR_NOISE = re.compile(
    r"^\s*(Total rendering time|Rendering finished|Geometries in cache|Geometry cache size"
    r"|CGAL Polyhedrons in cache|CGAL cache size|Used file cache size|Saved backup file)"
)
MAX_STDOUT_BYTES = 64 << 20
MAX_STDERR_BYTES = 8 << 20
SEMANTIC_STABLE_EXTS = MESH | {"dxf", "svg", "pdf", "png"}
CACHE_SUMMARY_LINE = re.compile(
    r"(?m)^\s*(?:Geometries in cache|Geometry cache size(?:\s+in\s+bytes)?|CGAL Polyhedrons in cache|CGAL cache size(?:\s+in\s+bytes)?):\s*\d+"
)
SUMMARY_TIME_STDERR_RE = re.compile(
    r"(?m)^\s*Total rendering time:\s*\d+:\d{2}:\d{2}\.\d{3}\s*$"
)
RENDER_SUMMARY_SECTION_RE = re.compile(
    r"(?m)^\s*(?:Top level object is a |Bounding box:|Camera:|Geometries in cache:|Geometry cache size|CGAL Polyhedrons in cache:|CGAL cache size)"
)
CSG_NORMALIZED_ELEMENTS = re.compile(
    r"(?m)^(\s*Normalized CSG tree has )\d+( elements)\s*$"
)
CSG_TREES_COUNT = re.compile(
    r"(?m)^(\s*Compiling (?:highlights|background) \()\d+( CSG Trees\)\.\.\.)\s*$"
)


def discover_worker_uids(base_uid: int, max_workers: int = 16) -> list[int]:
    """Return available isolated worker UIDs starting at base_uid (fallback to [base_uid])."""
    if base_uid <= 0 or os.geteuid() != 0:
        return [0]
    found = []
    for uid in range(base_uid, base_uid + max(1, max_workers)):
        try:
            pwd.getpwuid(uid)
            found.append(uid)
        except KeyError:
            pass
    return found or [base_uid]


def _init_worker(uid_queue) -> None:
    global WORKER_UID
    WORKER_UID = uid_queue.get()


def _summary_kinds(argv):
    """Return set of lower-cased --summary kinds requested on argv."""
    kinds = set()
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--summary" and i + 1 < len(argv):
            kinds.update(v.strip().lower() for v in argv[i + 1].split(",") if v.strip())
            i += 2
            continue
        if a.startswith("--summary="):
            kinds.update(
                v.strip().lower() for v in a.split("=", 1)[1].split(",") if v.strip()
            )
        i += 1
    return kinds


def _summary_time_targets(argv, out, unfill):
    """Return set of unfill'd summary-file paths (or 'stdout') where argv explicitly asks for time."""
    kinds = _summary_kinds(argv)
    targets = set()
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--summary-file" and i + 1 < len(argv):
            t = argv[i + 1]
            targets.add(
                "stdout"
                if t == "-"
                else unfill(
                    os.path.normpath(t if os.path.isabs(t) else os.path.join(out, t))
                )
            )
            i += 2
            continue
        if a.startswith("--summary-file="):
            t = a.split("=", 1)[1]
            targets.add(
                "stdout"
                if t == "-"
                else unfill(
                    os.path.normpath(t if os.path.isabs(t) else os.path.join(out, t))
                )
            )
        i += 1
    return targets if (kinds & {"all", "time"}) else set()


def _backdate_regular_file(path: str, seconds: float = 60.0) -> None:
    """Backdate an existing regular non-symlink file's mtime so a genuine overwrite during this
    step is reliably distinguishable from a stale pre-existing file even under coarse mtime ticks."""
    try:
        lst = os.lstat(path)
    except OSError:
        return
    if not stat.S_ISREG(lst.st_mode):
        return
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            return
        os.utime(fd, (fst.st_atime - seconds, fst.st_mtime - seconds))
    except (OSError, NotImplementedError):
        try:
            os.utime(
                path,
                (lst.st_atime - seconds, lst.st_mtime - seconds),
                follow_symlinks=False,
            )
        except (OSError, NotImplementedError):
            pass
    finally:
        os.close(fd)


def _gold_has_summary_json(raw: bytes | None) -> bool:
    """True when recorded reference output actually contains summary JSON (including legacy stripped `{}`)."""
    if not raw or not raw.lstrip().startswith(b"{"):
        return False
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False
    return isinstance(parsed, dict) and (parsed == {} or is_summary_json(parsed))


def _has_valid_summary_time(raw: bytes | None) -> bool:
    if not raw:
        return False
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False
    return (
        isinstance(parsed, dict)
        and "time" in parsed
        and _mask_summary_time(parsed["time"], allow_sentinel=False) is not None
    )


def normalise_summary_stderr(text: str) -> str:
    """Normalise human-readable --summary stderr lines (dropping timing/cache noise and mesh counts)."""
    text = TIMING.sub("", text)
    kept = [
        SUMMARY_MESH_COUNTS.sub(r"\1 N", ln.rstrip())
        for ln in text.splitlines()
        if ln.strip() and not SUMMARY_NOISE.match(ln)
    ]
    return "\n".join(kept)


# Steps that would start after this much replay time fail without running, so a submission that
# stalls every run still gets a score inside the stage's time limit.
REPLAY_BUDGET = (
    3 * 3600
)  # 3 h aggregate budget inside REPLAY_TIMEOUT = 11400 s (600 s headroom)
DEADLINE = float("inf")


def as_user(uid: int | None = None):
    """The submission's user, without network sockets (nonet.py)."""
    target = WORKER_UID if uid is None else uid
    return (
        {
            "user": target,
            "group": target,
            "extra_groups": [],
            "preexec_fn": nonet.install,
        }
        if target
        else {}
    )


def chown_tree(path, uid: int | None = None):
    if os.path.islink(path):
        raise OSError(errno.ELOOP, f"refusing to chown symlink: {path}")
    target = WORKER_UID if uid is None else uid
    if target:
        for d, ds, fs in os.walk(path, followlinks=False):
            for n in ds + fs:
                os.lchown(os.path.join(d, n), target, target)
        os.lchown(path, target, target)
        os.chmod(path, 0o700)


def schemes_sorted(text):
    """--help lists the colour schemes in the order of their folder, which differs between
    machines: the list (from "=colorscheme:" to the next option) is compared as a sorted set."""
    ls = text.split("\n")
    for i, l in enumerate(ls):
        if "--colorscheme" in l and "=colorscheme:" in l:
            j = i + 1
            while j < len(ls) and not ls[j].lstrip().startswith("-"):
                j += 1
            head, rest = l.split("=colorscheme:", 1)
            names = sorted(
                n.strip()
                for n in " ".join([rest] + [x.strip() for x in ls[i + 1 : j]]).split(
                    "|"
                )
                if n.strip()
            )
            return "\n".join(
                ls[:i]
                + [head.rstrip() + " =colorscheme: " + " | ".join(names)]
                + ls[j:]
            )
    return text


def normalise_cli_stderr(text: str) -> str:
    """Normalise CLI stderr (help/version/errors): drop blank/timing/cache lines, normalize mesh counts."""
    text = TIMING.sub("", text)
    kept = [
        SUMMARY_MESH_COUNTS.sub(r"\1 N", ln.rstrip())
        for ln in text.splitlines()
        if ln.strip() and not CLI_STDERR_NOISE.match(ln)
    ]
    return schemes_sorted("\n".join(kept))


def normalise_render_stderr(text: str) -> str:
    """Normalise normal CLI export/render stderr: drop blank/timing/cache noise and volatile counts,
    while preserving report structure, object dimension/type, status, convexity, and diagnostics."""
    text = normalise_cli_stderr(text)
    text = CSG_NORMALIZED_ELEMENTS.sub(r"\1N\2", text)
    text = CSG_TREES_COUNT.sub(r"\1N\2", text)
    return text


def _run_bounded(
    argv: list[str],
    *,
    cwd: str,
    env: dict[str, str],
    input_bytes: bytes = b"",
    timeout: float = TIMEOUT,
    max_stdout: int = MAX_STDOUT_BYTES,
    max_stderr: int = MAX_STDERR_BYTES,
    as_sub: bool = True,
    uid: int | None = None,
) -> tuple[int | str, bytes, bytes]:
    """Run argv in its own process group with bounded stdout/stderr capture and deadlock-free timeout."""
    stdin_fh = None
    proc = None
    sel = selectors.DefaultSelector()
    out_buf = bytearray()
    err_buf = bytearray()
    try:
        if input_bytes:
            stdin_fh = tempfile.TemporaryFile()  # noqa: SIM115
            stdin_fh.write(input_bytes)
            stdin_fh.seek(0)
            stdin_arg = stdin_fh
        else:
            stdin_arg = subprocess.DEVNULL
        kw = as_user(uid) if as_sub else {}
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=stdin_arg,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            **kw,
        )
        assert proc.stdout is not None and proc.stderr is not None
        os.set_blocking(proc.stdout.fileno(), False)
        os.set_blocking(proc.stderr.fileno(), False)
        sel.register(proc.stdout, selectors.EVENT_READ, (out_buf, max_stdout))
        sel.register(proc.stderr, selectors.EVENT_READ, (err_buf, max_stderr))
        deadline = time.monotonic() + timeout
        timed_out = False
        while sel.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                timed_out = True
                break
            events = sel.select(min(left, 0.2))
            for key, _ in events:
                buf, cap = key.data
                fd = key.fileobj.fileno()
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                rem = cap - len(buf)
                if rem > 0:
                    buf.extend(chunk[:rem])
        if timed_out:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            return "timeout", bytes(out_buf), bytes(err_buf)
        left = max(0.1, deadline - time.monotonic())
        try:
            proc.wait(timeout=left)
            return proc.returncode, bytes(out_buf), bytes(err_buf)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            return "timeout", bytes(out_buf), bytes(err_buf)
    except OSError as e:
        return f"exec-error {e.errno}", b"", b""
    finally:
        sel.close()
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        if stdin_fh is not None:
            stdin_fh.close()


def run_case(case, rec_dir, args, master):
    work = os.path.join("/tmp/cases", case["group"])
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    tree, out, home = f"{work}/tree", f"{work}/out", f"{work}/home"
    shutil.copytree(master, tree, symlinks=True)
    os.makedirs(out)
    os.makedirs(home)
    ph = {
        "{DATA}": f"{tree}/data",
        "{EXAMPLES}": f"{tree}/examples",
        "{LIBRARIES}": f"{tree}/libraries",
        "{GEN}": f"{tree}/gen",
        "{OUT}": out,
    }

    def fill(s):
        for k, v in ph.items():
            s = s.replace(k, v)
        return s

    def unfill(s):
        for k, v in sorted(ph.items(), key=lambda kv: -len(kv[1])):
            s = s.replace(v, k)
        return s

    gold_files = f"{rec_dir}/files/{case['group']}/1"
    if len(case["steps"]) != len(case["record"]):
        raise RuntimeError(
            f"{case['group']}: {len(case['steps'])} steps != {len(case['record'])} records"
        )
    sub_xauth = f"{home}/.Xauthority"
    if SUB_XAUTH and os.path.isfile(SUB_XAUTH):
        shutil.copyfile(SUB_XAUTH, sub_xauth)
        os.chmod(sub_xauth, 0o600)
    results = []
    for si, (st, gold) in enumerate(zip(case["steps"], case["record"])):
        # Inputs go in as the submission's user: the folders are the submission's, and may hold
        # links it planted.
        items = [
            (fill(wpath), fill(body).encode())
            for wpath, body in st.get("write", {}).items()
        ]
        for fx in gold.get("fixtures", []):  # the gold's inputs for this step
            src = f"{gold_files}/{si}/fixtures/{fx}"
            if os.path.exists(src):
                with open(src, "rb") as fh:
                    items.append((fill(fx), fh.read()))
        if si == 0:
            chown_tree(
                work, WORKER_UID
            )  # before the submission first runs; afterwards only as_user touches it
        try:
            safeio.write_files(items, uid=WORKER_UID)
        except (
            OSError
        ) as e:  # the submission's folders refused its inputs (a planted link)
            results.append(
                {
                    "ok": False,
                    "graded": gold.get("graded", True),
                    "checks": {"inputs": [False, str(e)[:300]]},
                }
            )
            continue
        argv = [fill(a) for a in st["argv"]]
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": home,
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "DISPLAY": os.environ.get("DISPLAY", ":7"),
        }
        if SUB_XAUTH and os.path.isfile(SUB_XAUTH):
            env["XAUTHORITY"] = sub_xauth
        env.update({k: fill(v) for k, v in st.get("env", {}).items()})
        for exp_f in gold["files"]:
            _backdate_regular_file(fill(exp_f))
        try:
            before = safeio.snapshot(work, uid=WORKER_UID)
        except OSError as e:
            results.append(
                {
                    "ok": False,
                    "graded": gold.get("graded", True),
                    "checks": {"snapshot": [False, str(e)[:300]]},
                }
            )
            continue
        budget_exceeded = False
        for attempt in range(3):
            if time.time() > DEADLINE:
                budget_exceeded = True
                break
            # stdin is read as the submission (no links followed), like every input in its folder
            try:
                data = (
                    safeio.read_files([fill(st["stdin"])], uid=WORKER_UID)[
                        fill(st["stdin"])
                    ]
                    if st.get("stdin")
                    else b""
                )
            except OSError:
                data = None
            if data is None:
                rc, so, se = "stdin refused", b"", b""
                break
            rc, so, se = _run_bounded(
                [args.candidate] + argv,
                cwd=out,
                env=env,
                input_bytes=data,
                timeout=TIMEOUT,
                as_sub=True,
                uid=WORKER_UID,
            )
            if XFAIL not in se:
                break
            time.sleep(1)
        else:
            # Probe the display without killing sibling parallel workers; this step's own process
            # group was already cleaned up in finally above.
            probe_env = {"DISPLAY": env["DISPLAY"], "PATH": "/usr/bin:/bin"}
            if SUB_XAUTH and os.path.isfile(SUB_XAUTH):
                probe_env["XAUTHORITY"] = SUB_XAUTH
            probe = subprocess.run(
                ["xdpyinfo"],
                env=probe_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                check=False,
            )
            if probe.returncode != 0:
                raise RuntimeError(
                    f"X server unavailable for {case['group']} step {si}"
                )
        if budget_exceeded:
            # Aggregate 3-hour batch budget exhausted before invoking this step: classify as
            # unevaluated due to stage time budget rather than fabricating stream mismatches.
            results.append(
                {
                    "ok": False,
                    "graded": gold.get("graded", True),
                    "unevaluated": True,
                    "reason": "aggregate replay time budget exceeded",
                    "checks": {
                        "budget": [False, "aggregate replay time budget exceeded"]
                    },
                }
            )
            continue
        raw_se_text = unfill(se.decode("utf-8", "replace"))
        err = TIMING.sub("", raw_se_text)
        msgs = "\n".join(l for l in err.splitlines() if MESSAGE.match(l))
        after_err: str | None = None
        try:
            after = safeio.snapshot(work, uid=WORKER_UID)
        except OSError as e:
            after = {}
            after_err = f"post-step snapshot failed: {e}"
        written = {
            unfill(p_)
            for p_, v in after.items()
            if before.get(p_) != v and not p_.startswith(home)
        }
        checks = {}
        if after_err is not None:
            checks["snapshot"] = (False, after_err)
        stab = gold["stable"]
        if stab["rc"]:
            checks["rc"] = (str(rc) == str(gold["rc"]), f"{rc} vs {gold['rc']}")
        gold_stderr_raw: str | None = None
        if os.path.isfile(f"{gold_files}/{si}/stderr"):
            with open(f"{gold_files}/{si}/stderr") as fh:
                gold_stderr_raw = fh.read()
        if stab.get("messages", True):
            gm_raw = gold_stderr_raw if gold_stderr_raw is not None else ""
            gm = "\n".join(l for l in gm_raw.splitlines() if MESSAGE.match(l))
            ok_m = compare("messages.txt", gm.encode(), msgs.encode())[0]
            checks["messages"] = (
                ok_m,
                "" if ok_m else f"{msgs[:200]!r} vs {gm[:200]!r}",
            )
        if gold.get("stdout_size"):
            with open(f"{gold_files}/{si}/stdout", "rb") as fh:
                g_out = fh.read()
        else:
            g_out = b""
        # 3MF and PDF bytes vary between runs of the gold; they are compared by content
        fmt = None  # the last --export-format names what -o targets (and -o - stdout) hold
        stdout_is_export = False
        export_outputs: set[str] = set()
        idx = 0
        while idx < len(argv):
            x = argv[idx]
            if x.startswith("--export-format="):
                fmt = x.split("=", 1)[1]
            elif x == "--export-format" and idx + 1 < len(argv):
                fmt = argv[idx + 1]
                idx += 1
            elif x == "-o" and idx + 1 < len(argv):
                target = argv[idx + 1]
                if target == "-":
                    stdout_is_export = True
                else:
                    abs_t = (
                        target if os.path.isabs(target) else os.path.join(out, target)
                    )
                    export_outputs.add(unfill(os.path.normpath(abs_t)))
                idx += 1
            elif x.startswith("-o") and len(x) > 2:
                target = x[2:]
                if target == "-":
                    stdout_is_export = True
                else:
                    abs_t = (
                        target if os.path.isabs(target) else os.path.join(out, target)
                    )
                    export_outputs.add(unfill(os.path.normpath(abs_t)))
            elif x.startswith("--o="):
                target = x.split("=", 1)[1]
                if target == "-":
                    stdout_is_export = True
                else:
                    abs_t = (
                        target if os.path.isabs(target) else os.path.join(out, target)
                    )
                    export_outputs.add(unfill(os.path.normpath(abs_t)))
            idx += 1
        fmt_norm = fmt.lower() if fmt and re.fullmatch(r"[A-Za-z0-9]+", fmt) else None
        stdout_is_json = g_out.lstrip()[:1] == b"{"
        out_name = (
            f"stdout.{fmt_norm}"
            if stdout_is_export and not stdout_is_json and fmt_norm
            else "stdout"
        )
        summary_time_targets = (
            _summary_time_targets(argv, out, unfill) if gold["rc"] == 0 else set()
        )
        if stab["stdout"] or g_out[:2] == b"PK" or g_out[:5] == b"%PDF-":
            allow_legacy_stdout_time = (
                "stdout" in summary_time_targets and _gold_has_summary_json(g_out)
            )
            checks["stdout"] = (
                compare(
                    out_name,
                    g_out,
                    normalise(so, "stdout", unfill, mask_summary=False),
                    allow_legacy_extra_time=allow_legacy_stdout_time,
                )
                if g_out
                else (so == b"", f"{len(so)} bytes on stdout, the gold wrote none")
            )
            if (
                checks["stdout"][0]
                and allow_legacy_stdout_time
                and not _has_valid_summary_time(so)
            ):
                checks["stdout"] = (
                    False,
                    "missing or invalid 'time' section in requested summary JSON",
                )
        has_import_unlimit = any(
            a == "--import-unlimit" or a.startswith("--import-unlimit=")
            for a in st["argv"]
        )
        own_text = (
            any(
                a in ("--help", "-h", "--help-export", "--version", "-v")
                for a in st["argv"]
            )
            or has_import_unlimit
            or (str(gold["rc"]) != "0" and not gold["files"])
        )
        if (
            case.get("source") == "gen"
            and case["suite"].startswith("cli")
            and own_text
            and stab.get("stderr", True)
            and gold_stderr_raw is not None
        ):
            # the command line's own text (help, version, argument errors, import-unlimit diagnostics)
            # is on stderr; strip volatile cache/timing lines and normalize mesh counts
            checks["stderr"] = compare(
                "stderr.txt",
                normalise_cli_stderr(gold_stderr_raw).encode(),
                normalise_cli_stderr(err).encode(),
            )
        # Quiet mode (-q / --quiet): when gold emitted no non-timing stderr, candidate must also stay quiet
        is_quiet = any(a in ("-q", "--quiet") for a in st["argv"])
        if is_quiet and stab.get("stderr", True) and gold_stderr_raw is not None:
            ge_q = TIMING.sub("", gold_stderr_raw).strip()
            if not ge_q:
                ce_q = err.strip()
                checks["quiet-stderr"] = (
                    not ce_q,
                    ""
                    if not ce_q
                    else f"unexpected stderr in quiet mode: {ce_q[:200]!r}",
                )
        # Human-readable --summary on stderr (when --summary-file is not requested).
        # Validate requested time/cache sections on unmasked stderr BEFORE relying on masked comparison.
        summary_kinds = _summary_kinds(st["argv"])
        has_summary = bool(summary_kinds)
        has_summary_file = any(
            a == "--summary-file" or a.startswith("--summary-file=") for a in st["argv"]
        )
        if has_summary and not has_summary_file and gold_stderr_raw is not None:
            gs = normalise_summary_stderr(gold_stderr_raw)
            cs = normalise_summary_stderr(err)
            gold_has_cache = (
                bool(gold["stderr_has_cache"])
                if "stderr_has_cache" in gold
                else bool(CACHE_SUMMARY_LINE.search(gold_stderr_raw))
            )
            gold_has_time = gold.get("stderr_has_time")
            gold_has_render_summary = bool(
                gold_has_cache
                or gold_has_time
                or RENDER_SUMMARY_SECTION_RE.search(gold_stderr_raw)
            )
            if gold_has_render_summary:
                ok_s, det_s = (
                    compare("summary.txt", gs.encode(), cs.encode())
                    if (gs or cs)
                    else (True, "")
                )
                if ok_s and not is_quiet:
                    need_cache = gold_has_cache or (
                        "stderr_has_cache" not in gold
                        and str(gold["rc"]) == "0"
                        and bool(summary_kinds & {"cache", "all"})
                    )
                    need_time = (gold_has_time is True) or (
                        gold_has_time is None
                        and str(gold["rc"]) == "0"
                        and bool(summary_kinds & {"time", "all"})
                    )
                    if need_cache and not CACHE_SUMMARY_LINE.search(raw_se_text):
                        ok_s, det_s = False, "missing cache summary lines on stderr"
                    elif need_time and not SUMMARY_TIME_STDERR_RE.search(raw_se_text):
                        ok_s, det_s = (
                            False,
                            "missing 'Total rendering time' summary line on stderr",
                        )
                checks["summary-stderr"] = (ok_s, det_s)
        # Normal export/render stderr report parity (for steps with stable gold stderr not already
        # graded by cli own_text, quiet-stderr, or summary-stderr): prevents silent suppression of
        # normal render reports (object type/dimension, convexity, status, diagnostics).
        if (
            "stderr" not in checks
            and "quiet-stderr" not in checks
            and "summary-stderr" not in checks
            and stab.get("stderr", True)
            and gold_stderr_raw is not None
        ):
            ge_r = normalise_render_stderr(gold_stderr_raw)
            ce_r = normalise_render_stderr(err)
            if ge_r:
                checks["render-stderr"] = compare(
                    "render-stderr.txt", ge_r.encode(), ce_r.encode()
                )
            elif not is_quiet and CACHE_SUMMARY_LINE.search(gold_stderr_raw):
                has_cache = bool(CACHE_SUMMARY_LINE.search(err))
                if not has_cache:
                    checks["render-stderr"] = (
                        False,
                        "missing render/cache report lines on stderr",
                    )
                elif ce_r:
                    checks["render-stderr"] = compare(
                        "render-stderr.txt", b"", ce_r.encode()
                    )
                else:
                    checks["render-stderr"] = (True, "")
            elif ce_r:
                checks["render-stderr"] = compare(
                    "render-stderr.txt", b"", ce_r.encode()
                )
        try:
            got = safeio.read_files([fill(f) for f in gold["files"]], uid=WORKER_UID)
        except OSError:
            got = {}
        same_file_set = stab.get("same_file_set", True)
        for f in gold["files"]:
            cp = fill(f)
            norm_cp = unfill(os.path.normpath(cp))
            is_o_out = norm_cp in export_outputs
            cmp_name = f"{f}.{fmt_norm}" if (is_o_out and fmt_norm) else f
            ext_f = ext_of(cmp_name)
            file_stable = stab["files"].get(f, True)
            if not file_stable and not same_file_set and ext_f not in ("3mf", "pdf"):
                continue  # file set itself varied across gold runs: not graded
            raw_c = got.get(cp)
            if raw_c is None:
                checks["file:" + f] = (False, "missing")
                continue
            if (
                after_err is None
                and (same_file_set or file_stable)
                and f not in written
            ):
                checks["file:" + f] = (
                    False,
                    "not written during this step (stale/unchanged file)",
                )
                continue
            with open(f"{gold_files}/{si}/outputs/{f}", "rb") as fh:
                g = fh.read()
            allow_legacy_file_time = (
                norm_cp in summary_time_targets and _gold_has_summary_json(g)
            )
            if (
                file_stable
                or ext_f in SEMANTIC_STABLE_EXTS
                or _gold_has_summary_json(g)
            ):
                c = normalise(raw_c, cmp_name, unfill, mask_summary=False)
                checks["file:" + f] = compare(
                    cmp_name,
                    g,
                    c,
                    allow_legacy_extra_time=allow_legacy_file_time,
                )
                if (
                    checks["file:" + f][0]
                    and allow_legacy_file_time
                    and not _has_valid_summary_time(raw_c)
                ):
                    checks["file:" + f] = (
                        False,
                        "missing or invalid 'time' section in requested summary JSON",
                    )
            else:
                gold_nonempty = stab.get("nonempty", {}).get(f, len(g) > 0)
                if gold_nonempty and len(raw_c) == 0:
                    checks["file:" + f] = (
                        False,
                        "empty output for expected non-empty file",
                    )
                else:
                    checks["file:" + f] = (True, "present (gold content unstable)")
        extra = sorted(
            w
            for w in written - set(gold["files"])
            if not w.startswith("{DATA}/") and "/home/" not in w
        )
        if stab.get("same_file_set", True):
            if after_err is not None:
                checks["no-extra-files"] = (False, after_err)
            else:
                checks["no-extra-files"] = (not extra, ", ".join(extra)[:200])
        ok = all(v[0] for v in checks.values())
        results.append(
            {
                "ok": ok,
                "graded": gold.get("graded", True),
                "checks": {k: [bool(v[0]), str(v[1])[:300]] for k, v in checks.items()},
            }
        )
    shutil.rmtree(work, ignore_errors=True)
    return results


def _make_nested_use_svg(use_count: int = 505, group_children: int = 200) -> bytes:
    """Self-contained SVG whose <use> expansion exceeds OpenSCAD's 100,000 cloned-shape cap
    (505 x 201 = 101,505 cloned shapes) using lightweight empty <g/> nodes plus one visible 2x2 rect,
    so default import hits the limit immediately while --import-unlimit=svg-use exports promptly."""
    inner_groups = "".join("<g/>" for _ in range(group_children))
    uses = "\n".join(
        '  <use href="#g_empty" xlink:href="#g_empty"/>' for _ in range(use_count)
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="10mm" height="10mm" viewBox="0 0 10 10">\n'
        f'  <defs><g id="g_empty">{inner_groups}</g></defs>\n'
        '  <rect x="1" y="1" width="2" height="2"/>\n'
        f"{uses}\n"
        "</svg>\n"
    ).encode()


_DEBUG_ERR_RE = re.compile(
    r"(?i)(?:^\s*ERROR\s*:|"
    r"\bunrecognized\b|"
    r"\b(?:unknown|unsupported|invalid)\s+(?:command[- ]line\s+)?(?:option|flag|argument)\b)"
)
_DEBUG_DISMISS_RE = re.compile(
    r"(?i)(?:"
    r"(?:--debug(?:[=\s]+\S+)?|\bdebug(?:\s+(?:mode|flag|option|output|logging|trace|all))?)"
    r"\s*(?:is\s+|are\s+|was\s+|has\s+been\s+|:\s*|-\s*)?"
    r"(?:ignored|disabled|unimplemented|not\s+implemented|not\s+supported|unsupported|no-?op|stub(?:bed)?)\b|"
    r"\b(?:ignoring|ignored|disabling|disabled|skipping|unimplemented|unsupported)"
    r"\s+(?:the\s+)?(?:--debug\b|debug(?:\s+(?:mode|flag|option|output|logging|trace|all))?\b)|"
    r"^\s*(?:warning\s*:\s*)?(?:--debug\s+)?(?:ignored|disabled|unimplemented|no-?op)\s*\.?\s*$"
    r")"
)
_DEBUG_BANNER_RE = re.compile(
    r"(?i)^\s*(?:Debug\s+(?:on|enabled|mode|filter|selectors?)\b|--debug(?:[=\s]+\S+)?\s*$).*$"
)
_DEBUG_TRACE_LIKE_RE = re.compile(
    r"(?i)(?:"
    r"::[A-Za-z_]\w*|"
    r"^(?:\[[A-Za-z_][\w.-]*\]\s*)?[A-Za-z_][\w.-]*\s*:\s*\S|"
    r"\b(?:camera|openscad|application\s+location|ast|csg|eval(?:uat\w*)?|pars\w*"
    r"|compil\w*|instantiat\w*|render\w*|export\w*|geom\w*|polyhedr\w*|manifold"
    r"|mesh|node|module|cube|tree|cache|visit\w*|scene)\b"
    r")"
)
_DEBUG_ORDINARY_STDERR_RE = re.compile(
    r"(?i)^\s*(?:Total rendering time|Rendering finished|Geometries in cache|Geometry cache size"
    r"|CGAL Polyhedrons in cache|CGAL cache size|Used file cache size|Saved backup file"
    r"|Compiling design|Compile and preview finished|Export finished)\b"
)


def _norm_debug_line(line: str, bin_path: str, work_dir: str, home_dir: str) -> str:
    """Normalize installation- and workspace-specific paths inside --debug trace lines."""
    out = line.strip()
    replacements = [
        (work_dir, "<WORK>"),
        (home_dir, "<HOME>"),
        (os.path.dirname(os.path.realpath(bin_path)), "<BIN_DIR>"),
        (os.path.dirname(os.path.abspath(bin_path)), "<BIN_DIR>"),
        ("/opt/gold/bin", "<BIN_DIR>"),
        ("/app/rebuild/bin", "<BIN_DIR>"),
    ]
    for src, dst in sorted(replacements, key=lambda kv: -len(kv[0])):
        if src and src != "/":
            out = out.replace(src, dst)
    return out


def _extract_debug_stderr(
    raw_se: bytes,
    plain_se: bytes,
    bin_path: str,
    work_dir: str,
    home_dir: str,
) -> dict[str, list[str]]:
    """Split --debug stderr into errors, dismissals, banners, and non-banner extra trace lines."""
    lines = [
        _norm_debug_line(ln, bin_path, work_dir, home_dir)
        for ln in TIMING.sub("", raw_se.decode("utf-8", "replace")).splitlines()
        if ln.strip()
    ]
    plain_lines = [
        _norm_debug_line(ln, bin_path, work_dir, home_dir)
        for ln in TIMING.sub("", plain_se.decode("utf-8", "replace")).splitlines()
        if ln.strip()
    ]
    err_lines = [ln for ln in lines if _DEBUG_ERR_RE.search(ln)]
    dismiss_lines = [ln for ln in lines if _DEBUG_DISMISS_RE.search(ln)]
    banner_lines = [ln for ln in lines if _DEBUG_BANNER_RE.match(ln)]
    trace_lines = [
        ln
        for ln in lines
        if not _DEBUG_ERR_RE.search(ln)
        and not _DEBUG_DISMISS_RE.search(ln)
        and not _DEBUG_BANNER_RE.match(ln)
        and not _DEBUG_ORDINARY_STDERR_RE.search(ln)
    ]
    plain_trace_lines = [
        ln
        for ln in plain_lines
        if not _DEBUG_ERR_RE.search(ln)
        and not _DEBUG_DISMISS_RE.search(ln)
        and not _DEBUG_BANNER_RE.match(ln)
        and not _DEBUG_ORDINARY_STDERR_RE.search(ln)
    ]
    plain_counts = collections.Counter(plain_trace_lines)
    extra_trace: list[str] = []
    for ln in trace_lines:
        if plain_counts[ln] > 0:
            plain_counts[ln] -= 1
        else:
            extra_trace.append(ln)
    return {
        "err": err_lines,
        "dismiss": dismiss_lines,
        "banner": banner_lines,
        "trace": trace_lines,
        "plain_trace": plain_trace_lines,
        "extra_trace": extra_trace,
    }


def _prepare_live_sub_dir(
    run_dir: str, files: dict[str, bytes], uid: int
) -> tuple[str, str | None]:
    """Create a fresh candidate run_dir under root-owned sub_base, populate inputs, then hand to uid."""
    home_dir = f"{run_dir}/home"
    os.makedirs(run_dir, mode=0o700, exist_ok=False)
    os.chmod(run_dir, 0o700)
    os.makedirs(home_dir, mode=0o700, exist_ok=False)
    os.chmod(home_dir, 0o700)
    for rel_name, content in files.items():
        with open(os.path.join(run_dir, rel_name), "wb") as fh:
            fh.write(content)
    xauth_dst = None
    if SUB_XAUTH and os.path.isfile(SUB_XAUTH):
        xauth_dst = os.path.join(home_dir, ".Xauthority")
        shutil.copyfile(SUB_XAUTH, xauth_dst)
        os.chmod(xauth_dst, 0o600)
    chown_tree(run_dir, uid)
    return home_dir, xauth_dst


def _run_live_one(
    bin_path,
    argv,
    work_dir,
    home_dir,
    *,
    as_sub: bool,
    uid: int,
    xauth_path: str | None = None,
):
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": home_dir,
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "DISPLAY": os.environ.get("DISPLAY", ":7"),
    }
    if xauth_path:
        env["XAUTHORITY"] = xauth_path
    return _run_bounded(
        [bin_path] + argv,
        cwd=work_dir,
        env=env,
        timeout=TIMEOUT,
        as_sub=as_sub,
        uid=uid,
    )


def run_live_gold_checks(gold_bin: str, cand_bin: str, uid: int = RUN_AS) -> list[dict]:
    """Supplemental live-gold CLI checks for options absent from the pinned dataset (--debug, --import-unlimit=svg-use)."""
    records = []
    if not gold_bin or not os.path.isfile(gold_bin) or not os.access(gold_bin, os.X_OK):
        return records

    base_root = "/tmp/cases/_live-gold"
    if os.path.islink(base_root):
        os.unlink(base_root)
    else:
        shutil.rmtree(base_root, ignore_errors=True)
    os.makedirs(base_root, mode=0o755, exist_ok=True)
    os.chmod(base_root, 0o755)
    gold_base = f"{base_root}/gold"
    sub_base = f"{base_root}/sub"
    os.makedirs(gold_base, mode=0o700, exist_ok=True)
    os.chmod(gold_base, 0o700)
    # Keep sub_base owned by root:root (0o755) so the unprivileged candidate cannot rename
    # or pre-plant symlinks inside sub_base between runs.
    os.makedirs(sub_base, mode=0o755, exist_ok=True)
    os.chmod(sub_base, 0o755)

    # 1. --debug selector checks (all, Camera, openscad.cc, nop) calibrated against live gold
    def check_debug():
        g_dir = f"{gold_base}/debug"
        g_home = f"{g_dir}/home"
        for d in (g_dir, g_home):
            os.makedirs(d, mode=0o700, exist_ok=True)
            os.chmod(d, 0o700)
        with open(f"{g_dir}/m.scad", "wb") as fh:
            fh.write(b"cube(10);\n")
        s_plain_dir = f"{sub_base}/debug-plain"
        s_plain_home, s_plain_xauth = _prepare_live_sub_dir(
            s_plain_dir, {"m.scad": b"cube(10);\n"}, uid
        )
        g_plain_rc, _, g_plain_se = _run_live_one(
            gold_bin,
            ["-o", f"{g_dir}/plain.csg", f"{g_dir}/m.scad"],
            g_dir,
            g_home,
            as_sub=False,
            uid=0,
        )
        c_plain_rc, _, c_plain_se = _run_live_one(
            cand_bin,
            ["-o", f"{s_plain_dir}/out.csg", f"{s_plain_dir}/m.scad"],
            s_plain_dir,
            s_plain_home,
            as_sub=True,
            uid=uid,
            xauth_path=s_plain_xauth,
        )
        selectors = ("all", "Camera", "openscad.cc", "nop")
        runs: dict[str, dict] = {}
        for sel in selectors:
            tag = sel.replace(".", "_")
            g_out_path = f"{g_dir}/out_{tag}.csg"
            s_dir = f"{sub_base}/debug-{tag}"
            s_home, s_xauth = _prepare_live_sub_dir(
                s_dir, {"m.scad": b"cube(10);\n"}, uid
            )
            g_rc, _, g_se = _run_live_one(
                gold_bin,
                ["--debug", sel, "-o", g_out_path, f"{g_dir}/m.scad"],
                g_dir,
                g_home,
                as_sub=False,
                uid=0,
            )
            c_rc, _, c_se = _run_live_one(
                cand_bin,
                ["--debug", sel, "-o", f"{s_dir}/out.csg", f"{s_dir}/m.scad"],
                s_dir,
                s_home,
                as_sub=True,
                uid=uid,
                xauth_path=s_xauth,
            )
            g_out = None
            if os.path.isfile(g_out_path):
                with open(g_out_path, "rb") as fh:
                    g_out = fh.read()
            c_got = safeio.read_files([f"{s_dir}/out.csg"], uid=uid).get(
                f"{s_dir}/out.csg"
            )
            runs[sel] = {
                "g_rc": g_rc,
                "c_rc": c_rc,
                "g_out": g_out,
                "c_got": c_got,
                "g_info": _extract_debug_stderr(
                    g_se, g_plain_se, gold_bin, g_dir, g_home
                ),
                "c_info": _extract_debug_stderr(
                    c_se, c_plain_se, cand_bin, s_dir, s_home
                ),
            }

        g_all_trace = runs["all"]["g_info"]["extra_trace"]
        g_cam_trace = runs["Camera"]["g_info"]["extra_trace"]
        g_main_trace = runs["openscad.cc"]["g_info"]["extra_trace"]
        g_nop_trace = runs["nop"]["g_info"]["extra_trace"]
        gold_is_selective = bool(
            g_plain_rc == 0 and len(g_all_trace) > 0 and len(g_nop_trace) == 0
        )
        gold_cam_main_disjoint = bool(
            g_cam_trace
            and g_main_trace
            and set(g_cam_trace).isdisjoint(set(g_main_trace))
        )
        c_all_trace = runs["all"]["c_info"]["extra_trace"]
        c_cam_trace = runs["Camera"]["c_info"]["extra_trace"]
        c_main_trace = runs["openscad.cc"]["c_info"]["extra_trace"]
        c_nop_trace = runs["nop"]["c_info"]["extra_trace"]

        steps_res = []
        for sel in selectors:
            r = runs[sel]
            g_info = r["g_info"]
            c_info = r["c_info"]
            checks = {
                "rc": (str(r["c_rc"]) == str(r["g_rc"]), f"{r['c_rc']} vs {r['g_rc']}")
            }
            if r["g_out"] is not None:
                checks["file:out.csg"] = compare("out.csg", r["g_out"], r["c_got"])
            g_has_err = bool(g_info["err"])
            g_has_dismiss = bool(g_info["dismiss"])
            c_extra = c_info["extra_trace"]
            g_extra = g_info["extra_trace"]
            if c_info["err"] and not g_has_err:
                checks["debug-stderr"] = (
                    False,
                    f"error/unsupported-option output on stderr with --debug {sel}: {c_info['err'][0][:120]}",
                )
            elif c_info["dismiss"] and not g_has_dismiss:
                checks["debug-stderr"] = (
                    False,
                    f"--debug {sel} appears ignored/disabled on stderr: {c_info['dismiss'][0][:120]}",
                )
            elif c_plain_rc != g_plain_rc:
                checks["debug-stderr"] = (
                    False,
                    f"normal non-debug run failed ({c_plain_rc} vs {g_plain_rc})",
                )
            elif g_plain_rc == 0 and len(g_extra) > 0:
                if not c_extra or len(c_info["trace"]) <= len(c_info["plain_trace"]):
                    checks["debug-stderr"] = (
                        False,
                        (
                            f"--debug {sel} did not emit additional non-banner debug trace lines "
                            f"vs normal run ({len(c_info['trace'])} vs {len(c_info['plain_trace'])} lines)"
                        ),
                    )
                elif not any(_DEBUG_TRACE_LIKE_RE.search(ln) for ln in c_extra):
                    checks["debug-stderr"] = (
                        False,
                        f"additional --debug {sel} stderr does not resemble debug trace output: {c_extra[0][:120]}",
                    )
                elif (
                    sel == "all"
                    and gold_is_selective
                    and (
                        len(c_all_trace) <= len(c_nop_trace)
                        or len(c_all_trace) < max(len(c_cam_trace), len(c_main_trace))
                    )
                ):
                    checks["debug-stderr"] = (
                        False,
                        (
                            f"--debug all trace ({len(c_all_trace)} lines) did not dominate "
                            f"nop ({len(c_nop_trace)}) / Camera ({len(c_cam_trace)}) / openscad.cc ({len(c_main_trace)})"
                        ),
                    )
                elif (
                    sel in ("Camera", "openscad.cc")
                    and gold_cam_main_disjoint
                    and c_cam_trace == c_main_trace
                ):
                    checks["debug-stderr"] = (
                        False,
                        f"--debug {sel} ignored selector filtering (Camera and openscad.cc produced identical traces)",
                    )
                else:
                    checks["debug-stderr"] = (True, "")
            elif sel == "nop" and gold_is_selective:
                if len(c_nop_trace) > 0:
                    checks["debug-stderr"] = (
                        False,
                        f"unrecognized --debug nop emitted {len(c_nop_trace)} trace line(s) when gold emitted none: {c_nop_trace[0][:120]}",
                    )
                else:
                    checks["debug-stderr"] = (True, "")
            ok = all(v[0] for v in checks.values())
            steps_res.append(
                {
                    "selector": sel,
                    "ok": ok,
                    "graded": True,
                    "checks": {
                        k: [bool(v[0]), str(v[1])[:300]] for k, v in checks.items()
                    },
                }
            )
        return {
            "group": "live-debug-all",
            "suite": "cli-live",
            "name": "live-debug-all",
            "family": "command-line",
            "steps": steps_res,
        }

    # 2. --import-unlimit=svg-use (positive flag + calibrated <use> expansion parity with live gold)
    def check_svg_use():
        g_dir = f"{gold_base}/svguse"
        g_home = f"{g_dir}/home"
        for d in (g_dir, g_home):
            os.makedirs(d, mode=0o700, exist_ok=True)
            os.chmod(d, 0o700)
        svg_bytes = _make_nested_use_svg()
        scad_bytes = b'import("nested.svg");\n'
        with open(f"{g_dir}/nested.svg", "wb") as fh:
            fh.write(svg_bytes)
        with open(f"{g_dir}/m.scad", "wb") as fh:
            fh.write(scad_bytes)
        steps_res = []
        gold_outcomes: dict[str, tuple[int | str, bool, bytes]] = {}
        for tag, extra in (
            ("default", []),
            ("unlimited", ["--import-unlimit=svg-use"]),
        ):
            out_name = f"out_{tag}.svg"
            s_dir = f"{sub_base}/svguse-{tag}"
            s_home, s_xauth = _prepare_live_sub_dir(
                s_dir, {"nested.svg": svg_bytes, "m.scad": scad_bytes}, uid
            )
            g_rc, _, g_se = _run_live_one(
                gold_bin,
                extra + ["-o", f"{g_dir}/{out_name}", f"{g_dir}/m.scad"],
                g_dir,
                g_home,
                as_sub=False,
                uid=0,
            )
            c_rc, _, c_se = _run_live_one(
                cand_bin,
                extra + ["-o", f"{s_dir}/{out_name}", f"{s_dir}/m.scad"],
                s_dir,
                s_home,
                as_sub=True,
                uid=uid,
                xauth_path=s_xauth,
            )
            g_out_path = f"{g_dir}/{out_name}"
            g_has_file = os.path.isfile(g_out_path) and os.path.getsize(g_out_path) > 0
            gold_outcomes[tag] = (g_rc, g_has_file, g_se)
            if g_rc == "timeout":
                raise RuntimeError(f"live gold svg-use ({tag}) timed out")
            if tag == "unlimited" and (g_rc != 0 or not g_has_file):
                raise RuntimeError(
                    f"live gold svg-use (unlimited) failed to produce valid SVG (rc={g_rc}, file={g_has_file})"
                )
            if c_rc == "timeout":
                checks = {"rc": (False, f"candidate timed out (gold rc={g_rc})")}
            else:
                checks = {"rc": (str(c_rc) == str(g_rc), f"{c_rc} vs {g_rc}")}
            c_got = safeio.read_files([f"{s_dir}/{out_name}"], uid=uid).get(
                f"{s_dir}/{out_name}"
            )
            if g_has_file:
                with open(g_out_path, "rb") as fh:
                    g_out = fh.read()
                checks[f"file:{out_name}"] = compare(out_name, g_out, c_got)
            else:
                c_exists = c_got is not None or os.path.lexists(f"{s_dir}/{out_name}")
                checks[f"no-file:{out_name}"] = (
                    not c_exists,
                    ""
                    if not c_exists
                    else f"candidate created {out_name} when gold did not",
                )
                g_se_txt = g_se.decode("utf-8", "replace")
                if tag == "default" and re.search(
                    r"(?i)(?:too many|limit|<use>|aborting)", g_se_txt
                ):
                    c_se_txt = c_se.decode("utf-8", "replace")
                    has_diag = bool(
                        re.search(
                            r"(?i)(?:error|warning|limit|too many|<use>|abort)",
                            c_se_txt,
                        )
                    )
                    checks["limit-diagnostic"] = (
                        has_diag,
                        ""
                        if has_diag
                        else "candidate emitted no <use>-limit diagnostic on default import",
                    )
            ok = all(v[0] for v in checks.values())
            steps_res.append(
                {
                    "ok": ok,
                    "graded": True,
                    "checks": {
                        k: [bool(v[0]), str(v[1])[:300]] for k, v in checks.items()
                    },
                }
            )
        # Ensure default and unlimited actually differed on gold so the check cannot degrade to a no-op
        g_def_rc, g_def_file, _ = gold_outcomes["default"]
        if g_def_rc == 0 and g_def_file:
            raise RuntimeError(
                "live gold svg-use default unexpectedly succeeded with output; fixture failed to trigger limit"
            )
        return {
            "group": "live-import-unlimit-svg-use",
            "suite": "cli-live",
            "name": "live-import-unlimit-svg-use",
            "family": "command-line",
            "steps": steps_res,
        }

    try:
        records.append(check_debug())
        records.append(check_svg_use())
    finally:
        shutil.rmtree(base_root, ignore_errors=True)
    return records


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rec_dir")
    ap.add_argument("candidate")
    ap.add_argument("out_dir")
    ap.add_argument("--data", required=True)
    ap.add_argument("--examples", required=True)
    ap.add_argument("--gen", required=True)
    ap.add_argument("--gold", default="")
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    with open(f"{args.rec_dir}/records.jsonl", encoding="utf-8") as fh:
        cases = [json.loads(l) for l in fh]
    if not cases:
        raise RuntimeError("records.jsonl is empty")
    if args.limit:
        cases = cases[: args.limit]
    os.makedirs(args.out_dir, exist_ok=True)
    master = "/tmp/cases-master"
    shutil.rmtree(master, ignore_errors=True)
    build_tree(master, args.data, None, args.examples, args.gen)
    fam = collections.defaultdict(lambda: [0, 0])
    unevaluated_budget_steps = 0
    t0 = time.time()
    global DEADLINE
    DEADLINE = t0 + REPLAY_BUDGET  # set before the workers fork, so they inherit it
    worker_uids = discover_worker_uids(RUN_AS, max(1, args.jobs))
    mp_ctx = multiprocessing.get_context("fork")
    uid_queue = mp_ctx.Queue()
    for i in range(max(1, args.jobs)):
        uid_queue.put(worker_uids[i % len(worker_uids)])
    # Processes, not threads: trimesh/rtree are not thread-safe and spun forever when shared.
    with (
        open(f"{args.out_dir}/results.jsonl", "w") as fo,
        cf.ProcessPoolExecutor(
            args.jobs,
            mp_context=mp_ctx,
            initializer=_init_worker,
            initargs=(uid_queue,),
        ) as ex,
    ):
        runs = ex.map(
            run_case,
            cases,
            itertools.repeat(args.rec_dir),
            itertools.repeat(args),
            itertools.repeat(master),
        )
        for case, res in zip(cases, runs):
            f = family(case)
            for r in res:
                if not r[
                    "graded"
                ]:  # passed by a do-nothing program, or kept only as input
                    continue
                if r.get("unevaluated"):
                    unevaluated_budget_steps += 1
                fam[f][0] += r["ok"]
                fam[f][1] += 1
            fo.write(
                json.dumps(
                    {
                        "group": case["group"],
                        "suite": case["suite"],
                        "name": case["name"],
                        "family": f,
                        "steps": res,
                    }
                )
                + "\n"
            )
        if args.gold and time.time() <= DEADLINE:
            for live_rec in run_live_gold_checks(args.gold, args.candidate, RUN_AS):
                f = live_rec["family"]
                for r in live_rec["steps"]:
                    if r.get("graded", True):
                        fam[f][0] += r["ok"]
                        fam[f][1] += 1
                fo.write(json.dumps(live_rec) + "\n")
    shares = {f: c / t for f, (c, t) in fam.items() if t}
    reward = sum(shares.values()) / len(shares) if shares else 0.0
    summary = {
        "reward": reward,
        "families": {
            f: {"passed": c, "total": t, "share": round(c / t, 4)}
            for f, (c, t) in sorted(fam.items())
        },
        "unevaluated_budget_steps": unevaluated_budget_steps,
        "seconds": round(time.time() - t0),
    }
    with open(f"{args.out_dir}/summary.json", "w") as fh:
        json.dump(summary, fh, indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()

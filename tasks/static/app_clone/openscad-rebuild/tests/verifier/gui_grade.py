"""Grade the scripted GUI sessions: play each with the submission and compare checkpoints.

gui_grade.py GOLD_RUN_DIR CANDIDATE_BIN OUT_DIR --gen GENDIR [--sessions a,b,...] [--jobs N]

GOLD_RUN_DIR holds one folder per session as gui_driver.py leaves it (state/, files/,
OpenSCAD.conf, status) and checkpoints.json, the list of checkpoints graded for the session.
Checkpoints:

  state:<name>  a capture taken during the session: the clipboard after the program's own Copy
                actions (viewport values and image, editor, console and dialog text) or the
                titles of its windows; compared by compare.py's rules after normalise_state()
  file:<path>   a file the session wrote, by compare.py's rules
  files         the set of files the session wrote
  settings      the settings file (INI keys and values) after a normal quit

Each session belongs to a family (gui-view, gui-editor, gui-design, gui-files, gui-panels);
a family's score is the share of its checkpoints passed. A session that hangs (SESSION_TIMEOUT)
is stopped; what it captured until then still counts, its settings do not. Screenshots are kept
for debugging and not graded.
"""

import argparse
import concurrent.futures as cf
import configparser
import itertools
import json
import multiprocessing
import os
import pwd
import re
import signal
import stat
import subprocess
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from compare import compare
from gui_sessions import LIVE_SESSIONS, SESSIONS

# Settings that describe the machine rather than the program: window geometry, the installed fonts
# and print services offered in combo boxes. Resource paths differ between installations.
MACHINE_KEYS = (
    "window/",
    "advanced/applicationFontFamily",
    "advanced/consoleFontFamily",
    "advanced/customizerFontFamily",
    "editor/fontfamily",
    "printing/",
)
SESSION_TIMEOUT = 300  # a session that runs longer is stopped
GUI_BUDGET = 3600  # 1 h aggregate budget inside GUI_TIMEOUT = 4200 s (600 s headroom)
DEADLINE = float("inf")
RESOURCES = re.compile(r"/(?:usr/local|app/rebuild)/share/openscad")
# Console lines that report an implementation's timings, caches and backup files.
CONSOLE_NOISE = re.compile(
    r"^\s*(Total rendering time|Rendering finished|Geometries in cache|Geometry cache size"
    r"|CGAL Polyhedrons in cache|CGAL cache size|Used file cache size|Saved backup file)"
)
# Tessellation-dependent mesh counts in console render summaries (consistent with compare.py JSON masking).
CONSOLE_MESH_COUNTS = re.compile(
    r"(?m)^(\s*(?:Vertices|Facets|Triangles|Halfedges|Edges|Halffacets):)\s*[1-9]\d*\b"
)
RUN_AS = int(os.environ.get("OPENSCAD_RUN_AS", "0")) if os.geteuid() == 0 else 0
WORKER_UID = RUN_AS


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


# Widget trees whose table rows follow the machine's font configuration, not the program: their
# table cells are compared as a set (sorted within each run of consecutive cells).
UNORDERED_TREES = (
    "tree-fonts",
    "tree-prefs-3d",
)  # fontconfig's order; the colour schemes' folder order

# Pinned expected GUI checkpoint counts per family for the shipped dataset revision.
# Any missing session or checkpoint raises RuntimeError (-> EvaluationError in verify.py).
EXPECTED_FAMILY_CHECKPOINTS = {
    "gui-design": 174,
    "gui-editor": 85,
    "gui-files": 120,
    "gui-panels": 116,
    "gui-view": 246,
}


def normalise_state(session, name, data):
    """A capture as compared: session paths and resource paths as placeholders; for console text,
    without timing, cache and backup lines and blank lines; for the trees in UNORDERED_TREES, table
    cells in sorted order."""
    if name.endswith(".png"):
        return data
    t = data.decode("utf-8", "replace").replace(f"/tmp/gui/{session}", "{ROOT}")
    t = RESOURCES.sub("{RESOURCES}", t)
    if name.startswith("console"):
        t = (
            "\n".join(
                l.rstrip()
                for l in t.splitlines()
                if l.strip() and not CONSOLE_NOISE.match(l)
            )
            + "\n"
        )
        t = CONSOLE_MESH_COUNTS.sub(r"\1 N", t)
    if name.startswith(UNORDERED_TREES):
        out, run = [], []
        for l in t.splitlines() + [""]:
            if l.startswith("item | "):
                run.append(l)
                continue
            out += sorted(run) + [l]
            run = []
        t = "\n".join(out[:-1]) + ("\n" if t.endswith("\n") else "")
    return t.encode()


def files_of(d, sub="files"):
    r = {}
    base = os.path.join(d, sub)
    for dd, _, fs in os.walk(base):
        for f in fs:
            r[os.path.relpath(os.path.join(dd, f), base)] = os.path.join(dd, f)
    return r


def _read_regular_file(path: str) -> tuple[bytes | None, str]:
    """Read a regular non-symlink file safely without crashing on directories, symlinks, or FIFOs."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None, "missing"
    except OSError as e:
        return None, f"unreadable ({e})"
    if stat.S_ISLNK(st.st_mode):
        return None, "not a regular file (symlink)"
    if not stat.S_ISREG(st.st_mode):
        return None, "not a regular file"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as e:
        return None, f"unreadable ({e})"
    try:
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None, "not a regular file"
            return f.read(), ""
    except OSError as e:
        return None, f"unreadable ({e})"


def ini(path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return {}
    except OSError:
        return {"<unreadable>": "1"}
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return {"<unreadable>": "1"}
    c = configparser.RawConfigParser(strict=False, interpolation=None)
    c.optionxform = str
    try:
        c.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError, OSError):
        return {"<unreadable>": "1"}
    return {
        f"{s}/{k}": RESOURCES.sub("{RESOURCES}", v)
        for s in c.sections()
        for k, v in c.items(s)
        if not f"{s}/{k}".startswith(MACHINE_KEYS)
    }


def preset_of(session):
    """The settings a session starts with (INI text in gui_sessions.py), as ini() reads them."""
    text = SESSIONS.get(session, {}).get("conf")
    if not text:
        return {}
    c = configparser.RawConfigParser(strict=False, interpolation=None)
    c.optionxform = str
    c.read_string(text)
    return {
        f"{s}/{k}": RESOURCES.sub("{RESOURCES}", v)
        for s in c.sections()
        for k, v in c.items(s)
        if not f"{s}/{k}".startswith(MACHINE_KEYS)
    }


def checkpoints_of(gold_dir):
    """The session's graded checkpoints from checkpoints.json (required; must be non-empty)."""
    p = os.path.join(gold_dir, "checkpoints.json")
    if not os.path.isfile(p):
        raise RuntimeError(
            f"missing checkpoints.json in gold session directory: {gold_dir}"
        )
    with open(p) as f:
        cps = json.load(f)
    if not isinstance(cps, list) or not cps:
        raise RuntimeError(
            f"empty or invalid checkpoints.json in gold session directory: {gold_dir}"
        )
    return cps


def validate_gold_manifest(gold_root, sessions, *, strict_totals=True):
    """Validate discovered GUI sessions and their declared checkpoints against the pinned manifest."""
    if not sessions:
        raise RuntimeError(f"no GUI sessions found under {gold_root}")
    if strict_totals:
        unknown = sorted(
            d
            for d in os.listdir(gold_root)
            if os.path.isdir(os.path.join(gold_root, d))
            and d != "_baseline"
            and d not in SESSIONS
        )
        if unknown:
            raise RuntimeError(
                f"unknown GUI session directories in {gold_root}: {unknown}"
            )
    fam_totals = {f: 0 for f in EXPECTED_FAMILY_CHECKPOINTS}
    for session in sessions:
        if session not in SESSIONS or not SESSIONS[session].get("family"):
            raise RuntimeError(
                f"GUI session not in pinned SESSIONS registry: {session}"
            )
        gdir = os.path.join(gold_root, session)
        if not os.path.isdir(gdir):
            raise RuntimeError(f"missing gold GUI session directory: {session}")
        cps = checkpoints_of(gdir)
        for cp in cps:
            if cp.startswith("state:"):
                art = os.path.join(gdir, "state", cp[6:])
                if not os.path.isfile(art):
                    raise RuntimeError(
                        f"{session}: missing gold checkpoint artifact {cp}"
                    )
            elif cp.startswith("file:"):
                art = os.path.join(gdir, "files", cp[5:])
                if not os.path.isfile(art):
                    raise RuntimeError(
                        f"{session}: missing gold checkpoint artifact {cp}"
                    )
            elif cp not in ("files", "settings"):
                raise RuntimeError(f"{session}: unknown checkpoint type {cp!r}")
        fam = SESSIONS[session]["family"]
        fam_totals[fam] = fam_totals.get(fam, 0) + len(cps)
    if strict_totals and fam_totals != EXPECTED_FAMILY_CHECKPOINTS:
        raise RuntimeError(
            f"GUI checkpoint manifest mismatch: got {fam_totals}, expected {EXPECTED_FAMILY_CHECKPOINTS}"
        )
    return fam_totals


def check(session, cp, gold, out, quit_ok):
    if cp.startswith("state:"):
        n = cp[6:]
        with open(os.path.join(gold, "state", n), "rb") as f:
            g = f.read()
        p = os.path.join(out, "state", n)
        c, err = _read_regular_file(p)
        if c is None:
            return False, "not captured" if err == "missing" else err
        return compare(
            n, normalise_state(session, n, g), normalise_state(session, n, c)
        )
    if cp.startswith("file:"):
        n = cp[5:]
        p = os.path.join(out, "files", n)
        c, err = _read_regular_file(p)
        if c is None and err != "missing":
            return False, err
        with open(os.path.join(gold, "files", n), "rb") as f:
            g = f.read()
        return compare(n, g, c)
    if cp == "files":
        gf, cf_ = sorted(files_of(gold)), sorted(files_of(out))
        return gf == cf_, f"gold {gf} vs {cf_}"
    if cp == "settings":
        if not quit_ok:
            return False, "did not quit normally"
        gi, ci = ini(f"{gold}/OpenSCAD.conf"), ini(f"{out}/OpenSCAD.conf")
        diff = sorted(k for k in set(gi) | set(ci) if gi.get(k) != ci.get(k))
        return not diff, ", ".join(f"{k}: {gi.get(k)!r} vs {ci.get(k)!r}" for k in diff)
    raise ValueError(cp)


def grade(session, args, display, deadline=None):
    gold = os.path.join(args.gold, session)
    eff_deadline = DEADLINE if deadline is None else deadline
    if time.time() > eff_deadline:
        cps = checkpoints_of(gold)
        return {
            "session": session,
            "family": SESSIONS[session]["family"],
            "status": "budget exceeded",
            "unevaluated": True,
            "passed": 0,
            "total": len(cps),
            "checks": {cp: [False, "aggregate GUI time budget exceeded"] for cp in cps},
        }
    out = os.path.join(args.out_dir, "runs", session)
    # Its own process group, so a session that hangs is stopped with everything it started.
    cmd = [
        sys.executable,
        f"{here}/gui_driver.py",
        session,
        out,
        "--openscad",
        args.candidate,
        "--gen",
        args.gen,
        "--display",
        display,
    ]
    if WORKER_UID:
        cmd += ["--uid", str(WORKER_UID)]
    p = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        p.wait(timeout=SESSION_TIMEOUT)
        hung = False
    except subprocess.TimeoutExpired:
        hung = True
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
    status_path = f"{out}/status"
    if os.path.exists(status_path):
        with open(status_path) as f:
            status_text = f.read()
        parts = status_text.split()
        st = parts[0] if parts else "empty"
    else:
        status_text, st = "", "missing"
    if st == "grader-error:":
        raise RuntimeError(status_text.strip())
    if hung:
        st = f"timeout after {SESSION_TIMEOUT}s"
    checks = {
        cp: check(session, cp, gold, out, st == "ok") for cp in checkpoints_of(gold)
    }
    return {
        "session": session,
        "family": SESSIONS[session]["family"],
        "status": st,
        "passed": sum(bool(v[0]) for v in checks.values()),
        "total": len(checks),
        "checks": {k: [bool(v[0]), str(v[1])[:300]] for k, v in checks.items()},
    }


def _run_driver_once(session, binary, out_dir, gen_dir, display, uid=0):
    cmd = [
        sys.executable,
        f"{here}/gui_driver.py",
        session,
        out_dir,
        "--openscad",
        binary,
        "--gen",
        gen_dir,
        "--display",
        display,
        "--uid",
        str(uid),
    ]
    env = dict(os.environ, OPENSCAD_RUN_AS=str(uid))
    p = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        p.wait(timeout=SESSION_TIMEOUT)
        hung = False
    except subprocess.TimeoutExpired:
        hung = True
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
    status_path = f"{out_dir}/status"
    if os.path.exists(status_path):
        with open(status_path) as f:
            status_text = f.read()
        parts = status_text.split()
        st = parts[0] if parts else "empty"
    else:
        status_text, st = "", "missing"
    if st == "grader-error:":
        raise RuntimeError(status_text.strip())
    if hung:
        st = f"timeout after {SESSION_TIMEOUT}s"
    return st


def run_live_gui_sessions(gold_bin, cand_bin, gen_dir, out_dir, deadline, uid=0):
    """Run supplemental live-gold GUI sessions (e.g. e-clipboard-live) against gold_bin and cand_bin."""
    results = []
    if not gold_bin or not os.path.isfile(gold_bin) or not os.access(gold_bin, os.X_OK):
        return results
    for idx, (session, spec) in enumerate(LIVE_SESSIONS.items()):
        cps = spec["checkpoints"]
        if time.time() > deadline:
            results.append(
                {
                    "session": session,
                    "family": spec["family"],
                    "status": "budget exceeded",
                    "unevaluated": True,
                    "passed": 0,
                    "total": len(cps),
                    "checks": {
                        cp: [False, "aggregate GUI time budget exceeded"] for cp in cps
                    },
                }
            )
            continue
        gold_out = os.path.join(out_dir, "live-gold", session)
        cand_out = os.path.join(out_dir, "runs", session)
        g_disp = f":{90 + 2 * idx}"
        c_disp = f":{91 + 2 * idx}"
        g_st = _run_driver_once(session, gold_bin, gold_out, gen_dir, g_disp, uid=0)
        if g_st != "ok":
            raise RuntimeError(f"live gold GUI session {session} failed: {g_st}")
        for cp in cps:
            if cp.startswith("state:"):
                art = os.path.join(gold_out, "state", cp[6:])
                if not os.path.isfile(art) or os.path.getsize(art) == 0:
                    raise RuntimeError(
                        f"live gold GUI session {session} produced empty/missing {cp}"
                    )
                if session == "e-clipboard-live":
                    txt = open(art, encoding="utf-8", errors="replace").read()
                    if "<cleared>" in txt:
                        raise RuntimeError(
                            f"live gold GUI session {session} clobbered clipboard with <cleared> in {cp}"
                        )
        if session == "e-clipboard-live":
            cut_s = (
                open(
                    os.path.join(gold_out, "state", "cut-clip.txt"),
                    encoding="utf-8",
                    errors="replace",
                )
                .read()
                .strip()
            )
            pasted_s = open(
                os.path.join(gold_out, "state", "after-cut-paste.txt"),
                encoding="utf-8",
                errors="replace",
            ).read()
            copy_s = (
                open(
                    os.path.join(gold_out, "state", "copy-clip.txt"),
                    encoding="utf-8",
                    errors="replace",
                )
                .read()
                .strip()
            )
            copied_s = open(
                os.path.join(gold_out, "state", "after-copy-paste.txt"),
                encoding="utf-8",
                errors="replace",
            ).read()
            if not cut_s or cut_s not in pasted_s:
                raise RuntimeError(
                    "live gold e-clipboard-live did not paste actual cut lines"
                )
            if not copy_s or copied_s.count(copy_s) < 2:
                raise RuntimeError(
                    "live gold e-clipboard-live did not paste actual copied line"
                )
        c_st = _run_driver_once(session, cand_bin, cand_out, gen_dir, c_disp, uid=uid)
        checks = {
            cp: check(session, cp, gold_out, cand_out, c_st == "ok") for cp in cps
        }
        results.append(
            {
                "session": session,
                "family": spec["family"],
                "status": c_st,
                "passed": sum(bool(v[0]) for v in checks.values()),
                "total": len(checks),
                "checks": {k: [bool(v[0]), str(v[1])[:300]] for k, v in checks.items()},
            }
        )
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("gold")
    ap.add_argument("candidate")
    ap.add_argument("out_dir")
    ap.add_argument("--gen", required=True)
    ap.add_argument("--gold-bin", default="")
    ap.add_argument("--sessions", default="")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    sessions = (
        [s for s in args.sessions.split(",") if s]
        if args.sessions
        else sorted(
            s
            for s in os.listdir(args.gold)
            if os.path.isdir(os.path.join(args.gold, s))
            and s in SESSIONS
            and SESSIONS[s]["family"]
        )
    )
    validate_gold_manifest(args.gold, sessions, strict_totals=not bool(args.sessions))
    os.makedirs(args.out_dir, exist_ok=True)
    global DEADLINE
    DEADLINE = (
        time.time() + GUI_BUDGET
    )  # set before the workers fork, so they inherit it
    displays = [f":{40 + i}" for i in range(len(sessions))]
    worker_uids = discover_worker_uids(RUN_AS, max(1, args.jobs))
    mp_ctx = multiprocessing.get_context("fork")
    uid_queue = mp_ctx.Queue()
    for i in range(max(1, args.jobs)):
        uid_queue.put(worker_uids[i % len(worker_uids)])
    # Processes, not threads: compare.py forks in _guarded() and trimesh/rtree are not thread-safe.
    with cf.ProcessPoolExecutor(
        args.jobs,
        mp_context=mp_ctx,
        initializer=_init_worker,
        initargs=(uid_queue,),
    ) as ex:
        res = list(
            ex.map(
                grade,
                sessions,
                itertools.repeat(args),
                displays,
                itertools.repeat(DEADLINE),
            )
        )
    if args.gold_bin and not args.sessions:
        res.extend(
            run_live_gui_sessions(
                args.gold_bin,
                args.candidate,
                args.gen,
                args.out_dir,
                DEADLINE,
                uid=RUN_AS,
            )
        )
    fams = {}
    unevaluated_budget_sessions = sum(1 for r in res if r.get("unevaluated"))
    for r in res:
        f = fams.setdefault(r["family"], {"passed": 0, "total": 0})
        f["passed"] += r["passed"]
        f["total"] += r["total"]
    for f in fams.values():
        f["share"] = f["passed"] / f["total"] if f["total"] else 0.0
    passed, total = sum(r["passed"] for r in res), sum(r["total"] for r in res)
    with open(f"{args.out_dir}/gui.json", "w") as f:
        json.dump(
            {
                "passed": passed,
                "total": total,
                "share": passed / total if total else 0.0,
                "unevaluated_budget_sessions": unevaluated_budget_sessions,
                "families": fams,
                "sessions": res,
            },
            f,
            indent=1,
        )
    print(f"gui checkpoints passed {passed}/{total}")
    for name, f in sorted(fams.items()):
        print(f"  {name}: {f['passed']}/{f['total']}")


if __name__ == "__main__":
    main()

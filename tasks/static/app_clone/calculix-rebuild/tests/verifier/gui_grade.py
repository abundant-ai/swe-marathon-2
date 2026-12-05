#!/usr/bin/env python3
"""Grade the scripted cgx GUI sessions: run each session with the gold cgx and with the candidate's
cgx, and compare what they leave.

    gui_grade.py <out_dir> --cand-bin /app/rebuild/bin --gold-bin /opt/gold/bin [--uid 10001]
                 [--examples /data/examples] [--jobs 4]

Sessions: harvest/gui_sessions.py (base) and harvest/features/gui/sessions_extra.py (extra),
restricted to data/gui_sessions.json (sessions stable over two gold runs in the recording).

Isolation: every gold session runs first (phase 1), with its outputs in a root-only folder, so no
candidate process exists while gold outputs are produced. In phase 2 the harness (Xvfb, xterm,
xdotool, the session script) still runs as root; only cgx runs as --uid, with a clean
environment, in the session's work folder. Results are collected without following links.

Each session runs in a fixed folder /tmp/gui-work/<name> (cgx writes input paths into some files).
A session passes when the candidate's session ends normally, its terminal log matches (compare.py
text rules, masked), every file the gold wrote is written and matches (compare.py), and every
image (.png, .tga, .gif, and .ps rasterised with Ghostscript) matches by pixels: at most IMG_TOL of
the pixels differ by more than a 10 % colour fuzz, at the same size. Screenshots (shot-*.png) are
evidence only. A gold session that does not run is a grader failure (exit 2).
Writes <out_dir>/results.json (per session) and summary.json (passed, total, share).
"""
import argparse, json, os, queue, shutil, signal, stat, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
H = HERE / "harvest"
sys.path.insert(0, str(H))
from compare import compare  # noqa: E402

IMG_TOL = 0.02
IMAGES = (".png", ".tga", ".gif")
EXAMPLES = Path("/data/examples")
ALLOW = HERE / "data/gui_sessions.json"
MAX_READ = 64 * 2**20


def sessions():
    base = subprocess.run([sys.executable, "-c", "import gui_sessions; print('\\n'.join(gui_sessions.SESSIONS))"],
                          cwd=H, capture_output=True, text=True, check=True).stdout.split()
    extra = subprocess.run([sys.executable, str(H / "features/gui/sessions_extra.py"), "list", "/tmp/x"],
                           cwd=H / "features/gui", capture_output=True, text=True, check=True).stdout.split()
    items = [("base", s) for s in base] + [("extra", s) for s in extra]
    if ALLOW.is_file():
        keep = set(json.load(open(ALLOW))["graded"])
        items = [(k, s) for k, s in items if s in keep]
    return items


def free_display(display: str):
    """Remove a previous X server's lock and socket for this display."""
    n = display.lstrip(":")
    subprocess.run(["pkill", "-KILL", "-f", f"Xvfb {display} "], capture_output=True)
    for p in (Path(f"/tmp/.X{n}-lock"), Path(f"/tmp/.X11-unix/X{n}")):
        try:
            p.unlink()
        except FileNotFoundError:
            pass


def run_session(kind, name, out: Path, cgx: Path, display: str, uid):
    """Run one session (harness as root; cgx as uid if given). Returns its result folder."""
    free_display(display)
    shutil.rmtree(Path("/tmp/gui-work") / name, ignore_errors=True)
    shutil.rmtree(out / name, ignore_errors=True)
    script = H / "gui_sessions.py" if kind == "base" else H / "features/gui/sessions_extra.py"
    cwd = H if kind == "base" else H / "features/gui"
    argv = [sys.executable, str(script), name, str(out), "--cgx", str(cgx), "--display", display, "--runs", "1"]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(out), "HARVEST": str(H), "LC_ALL": "C.UTF-8",
           "CGX_EXAMPLES": str(EXAMPLES)}
    if uid is not None:
        env["GUI_RUN_AS"] = str(uid)
    # own process group (X server, xterm, cgx), killed as a whole: other sessions run in parallel
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         start_new_session=True)
    try:
        log, _ = p.communicate(timeout=1800)
    except subprocess.TimeoutExpired:
        log = b"runner timed out"
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
    if uid is not None:  # anything cgx left running as the candidate's user in this session
        subprocess.run(["pkill", "-KILL", "-u", str(uid), "-f", f"/tmp/gui-work/{name}"], capture_output=True)
    (out / f"{name}.runner.log").write_bytes((log or b"")[-20000:])
    shutil.rmtree(Path("/tmp/gui-work") / name, ignore_errors=True)
    return out / name / "r1"


def read(p: Path):
    """Bytes of a regular file (no links followed), or None."""
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_READ:
        return None
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        return f.read()


CODER = {".png": "png", ".tga": "tga", ".gif": "gif"}   # ImageMagick reads each file only as its own format
IMAGE_UID = None   # set by main(): the candidate's user, who runs the image tools (never root)


def _tool(args, cwd):
    """Run an image tool on the candidate's files as the candidate's user, with a time limit: its
    images and PostScript are untrusted input for ImageMagick and Ghostscript."""
    who = dict(user=IMAGE_UID, group=IMAGE_UID, extra_groups=[]) if IMAGE_UID is not None and os.geteuid() == 0 else {}
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=120,
                              env={"PATH": "/usr/bin:/bin", "HOME": cwd, "LC_ALL": "C"}, **who)
    except subprocess.TimeoutExpired:
        return None


def image_ok(gold: bytes, cand: bytes, suffix: str):
    """Compare two images (PostScript rasterised first) by pixels."""
    with tempfile.TemporaryDirectory() as d:
        if IMAGE_UID is not None and os.geteuid() == 0:
            os.chown(d, IMAGE_UID, IMAGE_UID)
        os.chmod(d, 0o700)
        a, b = Path(d) / f"g{suffix}", Path(d) / f"c{suffix}"
        a.write_bytes(gold); b.write_bytes(cand)
        for x in (a, b):
            os.chmod(x, 0o644)
        coder = CODER.get(suffix, "png")
        if suffix == ".ps":
            for x in (a, b):
                _tool(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r72",
                       f"-sOutputFile={x}.png", str(x)], d)
            a, b = Path(f"{a}.png"), Path(f"{b}.png")
            if not b.exists():
                return False, "PostScript does not render"
        ra = _tool(["identify", "-format", "%w %h", f"{coder}:{a}"], d)
        rb = _tool(["identify", "-format", "%w %h", f"{coder}:{b}"], d)
        ia, ib = (ra.stdout if ra else ""), (rb.stdout if rb else "")
        if not ia:
            raise RuntimeError(f"gold image unreadable ({a.name})")
        if not ib or ia != ib:
            return False, f"image size {ib or '?'} != gold {ia}"
        r = _tool(["compare", "-metric", "AE", "-fuzz", "10%", f"{coder}:{a}", f"{coder}:{b}", "null:"], d)
        try:
            n = float(r.stderr.split()[0])
        except (AttributeError, ValueError, IndexError):
            return False, "image unreadable"
        w, h = map(int, ia.split())
        frac = n / (w * h)
        return frac <= IMG_TOL, f"{frac:.2%} of pixels differ"


def judge(name, g: Path, c: Path):
    res = {"session": name, "pass": True, "detail": "ok"}
    if (read(c / "status") or b"").strip() != b"ok":
        return dict(res, **{"pass": False, "detail": "session did not run (no window or no normal end)"})
    for f in sorted(p.name for p in g.iterdir()):
        if f.startswith("shot-") or f == "status":
            continue
        gb, cb = (g / f).read_bytes(), read(c / f)
        if cb is None:
            return dict(res, **{"pass": False, "detail": f"{f} not written"})
        if f.endswith(IMAGES + (".ps",)):
            ok, msg = image_ok(gb, cb, Path(f).suffix)
        else:
            ok, msg = compare(f, gb, cb, "text" if f == "terminal.log" else None)
        if not ok:
            return dict(res, **{"pass": False, "detail": f"{f}: {msg}"})
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--cand-bin", type=Path, required=True); ap.add_argument("--gold-bin", type=Path, required=True)
    ap.add_argument("--uid", type=int, default=10001); ap.add_argument("--examples", type=Path)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    global EXAMPLES, H
    # The session runners (run as root) and the files the sessions open, in a root-only folder: the
    # runner copies each session's inputs into the session's work folder for cgx.
    pub = Path("/tmp/gui-pub")
    shutil.rmtree(pub, ignore_errors=True)
    pub.mkdir(mode=0o700)
    # only the session runners and the files the sessions open (not the other test decks)
    keep = ["gui_sessions.py", "features/gui/sessions_extra.py", "features/gui/src", "features/gui/plate.fbd",
            "features/cgx_nz/cases/cube.stl", "features/cgx_nz/cases/two.vol"]
    for rel in keep:
        src, dst = H / rel, pub / "harvest" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if src.is_dir() else shutil.copy)(src, dst)
    shutil.copytree(a.examples or EXAMPLES, pub / "examples")
    os.chmod(pub, 0o700)
    H, EXAMPLES = pub / "harvest", pub / "examples"
    for d in (Path("/tmp/gui-work"), a.out):   # created fresh by root
        if d.is_symlink() or d.is_file():
            d.unlink()
        elif d.exists():
            shutil.rmtree(d)
    x11 = Path("/tmp/.X11-unix")
    if x11.is_symlink() or (x11.exists() and x11.lstat().st_uid != 0):
        shutil.rmtree(x11) if not x11.is_symlink() else x11.unlink()
    x11.mkdir(exist_ok=True); os.chown(x11, 0, 0); os.chmod(x11, 0o1777)
    Path("/tmp/gui-work").mkdir(); os.chmod("/tmp/gui-work", 0o755)
    a.out.mkdir(mode=0o700, parents=True); os.chmod(a.out, 0o700)
    gold_dir, cand_dir = a.out / "gold", a.out / "cand"
    for d in (gold_dir, cand_dir):
        d.mkdir(mode=0o700); os.chmod(d, 0o700)
    items = sessions()
    displays = queue.Queue()
    for k in range(a.jobs):
        displays.put(f":{40 + k}")

    def with_display(fn, item):
        d = displays.get()
        try:
            return fn(item, d)
        finally:
            displays.put(d)
    # phase 1: the gold, alone
    with ThreadPoolExecutor(a.jobs) as ex:
        gold = dict(zip(items, ex.map(lambda it: with_display(
            lambda i, d: run_session(i[0], i[1], gold_dir, a.gold_bin / "cgx", d, None), it), items)))
    failed = [n for (k, n), g in gold.items() if (read(g / "status") or b"").strip() != b"ok"]
    if failed:
        print(f"GRADER ERROR: gold sessions did not run: {failed}", file=sys.stderr)
        sys.exit(2)
    # phase 2: the candidate
    with ThreadPoolExecutor(a.jobs) as ex:
        cand = dict(zip(items, ex.map(lambda it: with_display(
            lambda i, d: run_session(i[0], i[1], cand_dir, a.cand_bin / "cgx", d, a.uid), it), items)))
    # a session whose X server did not start is the grader's failure, not the candidate's: run it
    # again alone, and stop with a grader error if it still cannot start
    def no_display(n):
        return b"did not start" in (read(cand_dir / f"{n}.runner.log") or b"")
    for k, n in [it for it in items if no_display(it[1])]:
        cand[(k, n)] = run_session(k, n, cand_dir, a.cand_bin / "cgx", ":40", a.uid)
        if no_display(n):
            print(f"GRADER ERROR: the X server for session {n} did not start", file=sys.stderr)
            sys.exit(2)
    # nothing of the candidate's may run while its images are inspected under its user
    subprocess.run(["pkill", "-KILL", "-u", str(a.uid)], capture_output=True)
    global IMAGE_UID
    IMAGE_UID = a.uid
    results = [judge(n, gold[(k, n)], cand[(k, n)]) for k, n in items]
    passed = sum(1 for r in results if r["pass"])
    (a.out / "results.json").write_text(json.dumps(results, indent=1))
    summary = {"passed": passed, "total": len(results), "share": passed / len(results) if results else 0.0}
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()

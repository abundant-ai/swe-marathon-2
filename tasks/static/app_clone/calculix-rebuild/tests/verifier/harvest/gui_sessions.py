#!/usr/bin/env python3
"""Scripted cgx GUI sessions under Xvfb (xdotool), graded on what they write: cgx's terminal
output (commands are echoed there with their results), files from `send`, `hcpy png` images
(compared by image metrics, not bytes), screenshots of the display at fixed checkpoints, and how
cgx ends after `quit`.

    gui_sessions.py <session|all> <out_dir> [--cgx cgx] [--display :N] [--runs 2]

cgx runs without a terminal emulator or window manager (its output goes to terminal.log); the
graphics window is placed at (0, 0) on a 1600x900x24 Xvfb screen, so a screenshot of the root
window holds only cgx's windows (no clock, no pointer).

Screenshots (checkpoints): shot-NN-open.png while a menu is held open on the entry about to be
chosen, shot-NN.png after a menu choice or a drag (base sessions; the extra sessions also after
clicks and wheel turns), shot-final.png after the last action. `status` is ok, no-window, or
killed (cgx did not exit within QUIT_WAIT seconds of `quit`); `exit` holds cgx's exit status
after `quit` (or "none").

Menus are GLUT pop-ups: hold the left button in the menu area, move to an entry,
release. Opened at (20, 20) on the 1600x900x24 Xvfb display, the main popup is 173 px wide
(x=20..192) with 17 px rows: main entry k is centred at y = 31 + 17 k; a submenu opens at
x = 192 with entry j centred at y = 31 + 17 k + 2 + 17 j (measured on the reference cgx).
"""
import argparse, hashlib, json, os, re, secrets, shutil, socket, struct, subprocess, tempfile, time
from pathlib import Path

EXAMPLES = Path(os.environ.get("CGX_EXAMPLES", "/src/CalculiX/cgx_2.24/examples"))  # cgx examples folder
# GUI_RUN_AS=<uid>: the harness (X server, xterm, xdotool) stays with the caller; only cgx runs as
# that user, with a clean environment. Its terminal log is opened by the caller's shell.
RUN_AS = os.environ.get("GUI_RUN_AS")
MAX_FILE = 256 * 2**20   # cgx may not write a larger file (RLIMIT_FSIZE, as in the batch runs)
MAX_COLLECT = MAX_FILE
MAX_TOTAL = 1024 * 2**20   # all files one cgx run writes, together (instruction)
MAX_ENTRIES = 100_000
# The harness's own observations in a session's result folder; a file cgx writes under one of these
# names is not collected but listed in "collided" (the judge fails the session for it). `inventory`
# lists everything cgx created or changed in its work folder, at any depth; `toomuch` says that cgx
# wrote more than MAX_TOTAL; `capture_errors` lists screenshots the harness itself failed to take.
HARNESS = {"terminal.log", "status", "exit", "collided", "inventory", "toomuch", "capture_errors"}


def harness_name(f: str) -> bool:
    return f in HARNESS or f.startswith("shot-")
QUIT_WAIT = 10   # seconds cgx has to exit after `quit` (instruction)
START_WAIT = 20  # seconds for cgx's window to appear (instruction)
START_READY_WAIT = 10.0  # bounded post-map readiness window for initial model loading/redraw
# cgx's GL is Mesa's software renderer on Xvfb for gold and candidate alike
GL_ENV = "LIBGL_ALWAYS_SOFTWARE=1"


def prepare_work(work: Path):
    """Give the session's work folder (and its inputs) to the cgx user, if cgx runs as another."""
    if RUN_AS:
        for p in [work, *work.iterdir()]:
            os.chown(p, int(RUN_AS), int(RUN_AS))


def new_home(work: Path) -> Path:
    """cgx's HOME for a session: a new folder beside the work folder, the cgx user's own (the
    instruction: programs run "with HOME set to a new directory"). A staged `.cgx` (the user menu,
    which cgx reads from HOME) is moved into it. Nothing in it is graded: what a program or its
    libraries keep in HOME (caches, settings) is not job output."""
    home = work.parent / (work.name + ".home")
    shutil.rmtree(home, ignore_errors=True); home.mkdir(mode=0o700)
    if (work / ".cgx").is_file() and not (work / ".cgx").is_symlink():
        shutil.move(str(work / ".cgx"), str(home / ".cgx"))
    if RUN_AS:
        for p in [home, *home.iterdir()]:
            os.chown(p, int(RUN_AS), int(RUN_AS))
    return home


def snapshot(work: Path):
    """Every entry under the work folder, links not followed: relative path -> (kind, size,
    modification time, inode), kind d, f or o (link or other). None when there are too many."""
    import stat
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


def safe_collect(work: Path, before: dict, out: Path, skip=()):
    """`before`: snapshot(work) before cgx started. Writes `inventory` (every entry cgx created or
    changed, at any depth; folders end in /; an entry it removed as "(deleted) name") and, when those files hold more than MAX_TOTAL,
    `toomuch`; copies the regular files cgx created or modified at the top (never following links,
    non-blocking, at most MAX_COLLECT bytes each) next to the harness's observations; a name the
    harness uses is listed in `collided` instead. Names in `skip` are left out. Call after the
    harness's own files are written, before `status` and `exit`."""
    import stat
    snap = snapshot(work)
    overflowed = snap is None
    if overflowed:
        (out / "toomuch").write_text(f"more than {MAX_ENTRIES} entries\n")
        snap = {}
    ch = {
        k: v for k, v in snap.items()
        if k.split("/")[0] not in skip
        and (before.get(k, (None,))[0] != "d" if v[0] == "d" else before.get(k) != v)
    }
    gone = [] if overflowed else sorted(
        k for k, bv in before.items()
        if k.split("/")[0] not in skip and (k not in snap or snap[k][0] != bv[0])
    )
    (out / "inventory").write_text("".join(k + ("/" if v[0] == "d" else "") + "\n" for k, v in sorted(ch.items()))
                                   + "".join(f"(deleted) {k}\n" for k in gone))
    total = sum(v[1] for v in ch.values() if v[0] == "f")
    if total > MAX_TOTAL:
        (out / "toomuch").write_text(f"{total} bytes\n")
    collided = []
    for f in sorted(k for k, v in ch.items() if "/" not in k):
        p = work / f
        st = os.lstat(p)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_COLLECT:
            continue
        if harness_name(f) or (out / f).exists():
            collided.append(f)
            continue
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        with os.fdopen(fd, "rb") as src:
            if stat.S_ISREG(os.fstat(src.fileno()).st_mode):
                (out / f).write_bytes(src.read(MAX_COLLECT + 1))
    (out / "collided").write_text("".join(f + "\n" for f in collided))
MAIN = {"Datasets": 0, "Viewing": 1, "Animate": 2, "Frame": 3, "Zoom": 4, "Center": 5, "Enquire": 6,
        "Cut": 7, "Graph": 8, "Orientation": 9, "Hardcopy": 10, "Help": 11, "Toggle CommandLine": 12, "QUIT": 13}
MAIN_Y0 = 31
ROW_H = 17
SUB_DY = 2
MAIN_X = 80
SUB_X = 225
VIEWING = ["Show All Elements With Light", "Show Bad Elements", "FILL", "LINES", "DOTS", "Flip shell elements",
           "Toggle Culling Back/Front", "Toggle Illuminate Backface", "Toggle Model Edges", "Toggle Element Edges",
           "Toggle Surfaces/Volumes", "Toggle Move-Z/Zoom", "Toggle Background Color", "Toggle Vector-Plot",
           "Toggle Add-Displacement", "Toggle Shaded Results", "Toggle Transparency", "Toggle Ruler"]

# a session: input files (from EXAMPLES), cgx arguments, actions
SESSIONS = {
    "post_menus": {
        "inputs": ["result.frd"], "args": ["result.frd"],
        "actions": [("cmd", "ds 1 e 1"), ("hcpy", "a1"),
                    ("menu", "Viewing", "Toggle Element Edges"), ("hcpy", "a2"),
                    ("menu", "Viewing", "LINES"), ("hcpy", "a3"),
                    ("menu", "Viewing", "DOTS"), ("menu", "Viewing", "FILL"),
                    ("menu", "Viewing", "Toggle Transparency"), ("hcpy", "a4"),
                    ("menu", "Viewing", "Toggle Transparency"), ("menu", "Viewing", "Toggle Model Edges"),
                    ("menu", "Viewing", "Toggle Background Color"), ("hcpy", "a5"),
                    ("menu", "Viewing", "Toggle Ruler"), ("menu", "Viewing", "Toggle Culling Back/Front"),
                    ("hcpy", "a6"), ("menu", "Viewing", "Show Bad Elements"), ("cmd", "prnt se"),
                    ("menu", "Viewing", "Show All Elements With Light"), ("cmd", "ds 5 e 1"), ("hcpy", "a7"),
                    ("menu", "Viewing", "Toggle Add-Displacement"), ("hcpy", "a8"),
                    ("menu", "Viewing", "Toggle Shaded Results"), ("hcpy", "a9")]},
    "post_commands": {
        "inputs": ["result.frd"], "args": ["result.frd"],
        "actions": [("cmd", "ds 2 e 1"), ("cmd", "min 0"), ("cmd", "max 10"), ("hcpy", "b1"),
                    ("cmd", "mm"), ("cmd", "scal d 2"), ("cmd", "view disp"), ("hcpy", "b2"),
                    ("cmd", "view disp off"), ("cmd", "rot x"), ("cmd", "rot u 30"), ("cmd", "rot l 20"),
                    ("hcpy", "b3"), ("cmd", "zoom 2"), ("cmd", "frame"), ("hcpy", "b4"),
                    ("cmd", "capt my caption"), ("cmd", "ulin second line"), ("hcpy", "b5"),
                    ("cmd", "steps 6"), ("cmd", "ds 3 e 1"), ("hcpy", "b6"), ("cmd", "plot e all"), ("cmd", "prnt se all"),
                    ("cmd", "send all frd ds3"), ("cmd", "graph all e 1"), ("cmd", "view elem"), ("hcpy", "b7")]},
    "mouse_view": {
        "inputs": ["result.frd"], "args": ["result.frd"],
        "actions": [("cmd", "ds 1 e 1"), ("drag", 1, 450, 300, 520, 330), ("hcpy", "c1"),
                    ("drag", 2, 450, 300, 450, 250), ("hcpy", "c2"),
                    ("drag", 3, 450, 300, 400, 330), ("hcpy", "c3"),
                    ("menu", "Frame", None), ("hcpy", "c4"),
                    ("cmd", "rot -x"), ("hcpy", "c5"), ("cmd", "rot c"), ("hcpy", "c6")]},
    "prepro_mesh": {
        "inputs": ["geometry.fbd"], "args": ["-b", "geometry.fbd"],
        "actions": [("cmd", "elty all he20"), ("cmd", "mesh all", 6), ("cmd", "plus ea all"), ("hcpy", "d1"),
                    ("menu", "Viewing", "Toggle Element Edges"), ("menu", "Viewing", "Show All Elements With Light"),
                    ("hcpy", "d2"), ("menu", "Viewing", "Toggle Surfaces/Volumes"), ("hcpy", "d3"),
                    ("cmd", "prnt se"), ("cmd", "send all abq"), ("cmd", "plus pa all"), ("cmd", "plus la all"),
                    ("hcpy", "d4"), ("cmd", "view volu"), ("cmd", "seta topnodes n all"), ("cmd", "send topnodes abq nam"),
                    ("cmd", "send all abq spc 123 0"), ("cmd", "prnt se topnodes")]},
    "prepro_build": {
        "inputs": [], "args": ["-b"],
        "actions": [("cmd", "pnt p1 0 0 0"), ("cmd", "pnt p2 10 0 0"), ("cmd", "pnt p3 10 5 0"), ("cmd", "pnt p4 0 5 0"),
                    ("cmd", "line l1 p1 p2 6"), ("cmd", "line l2 p2 p3 4"), ("cmd", "line l3 p3 p4 6"),
                    ("cmd", "line l4 p4 p1 4"), ("cmd", "gsur s1 + BLEND + l1 + l2 + l3 + l4"),
                    ("cmd", "plus la all"), ("hcpy", "e1"), ("cmd", "elty all qu8"), ("cmd", "mesh all", 4),
                    ("cmd", "plus ea all"), ("hcpy", "e2"), ("cmd", "swep all new tra 0 0 2 3"),
                    ("cmd", "elty all he20"), ("cmd", "mesh all", 4), ("cmd", "prnt se"), ("cmd", "send all abq"),
                    ("cmd", "rot y"), ("cmd", "rot u 30"), ("hcpy", "e3"), ("cmd", "save")]},
    "picking": {
        "inputs": ["result.frd"], "args": ["result.frd"],
        "actions": [("cmd", "ds 1 e 1"), ("cmd", "rot y"), ("cmd", "frame"),
                    ("cmd", "qadd box"), ("keyat", "a", 450, 300), ("keyat", "r", 300, 150), ("keyat", "r", 600, 450),
                    ("keyat", "n", 450, 300), ("keyat", "q", 450, 300), ("cmd", "prnt se box"),
                    ("cmd", "qadd one"), ("keyat", "i", 450, 300), ("keyat", "e", 450, 300), ("keyat", "n", 455, 305),
                    ("keyat", "q", 450, 300), ("cmd", "prnt se one"), ("cmd", "plot n box"), ("hcpy", "g1"),
                    ("cmd", "qenq"), ("keyat", "i", 450, 300), ("keyat", "n", 450, 300), ("keyat", "q", 450, 300),
                    ("cmd", "send box abq nam"), ("cmd", "qrem box"), ("keyat", "a", 450, 300),
                    ("keyat", "r", 300, 150), ("keyat", "r", 450, 300), ("keyat", "n", 400, 200), ("keyat", "q", 450, 300),
                    ("cmd", "prnt se box")]},
    # cgx's command-line modes: open the input in that mode, list what was read, export it, quit
    "mode_auto": {"inputs": ["cad/halter.fbd"], "args": ["-a", "halter.fbd"],
                  "actions": [("cmd", "prnt se"), ("cmd", "prnt info"), ("hcpy", "m1"), ("cmd", "send all fbd")]},
    "mode_ccx": {"inputs": ["solverfile.inp"], "args": ["-c", "solverfile.inp"],
                 "actions": [("cmd", "prnt se"), ("hcpy", "m2"), ("cmd", "send all abq"), ("cmd", "send all frd")]},
    "mode_step": {"inputs": ["cad/halter.stp"], "args": ["-step", "halter.stp"],
                  "actions": [("cmd", "prnt se"), ("cmd", "prnt pnt"), ("hcpy", "m3"), ("cmd", "send all fbd")]},
    "mode_stl": {"inputs": ["h:features/cgx_nz/cases/cube.stl"], "args": ["-stl", "cube.stl"],
                 "actions": [("cmd", "prnt se"), ("hcpy", "m4"), ("cmd", "send all abq")]},
    "mode_netgen": {"inputs": ["h:features/cgx_nz/cases/two.vol"], "args": ["-ng", "two.vol"],
                    "actions": [("cmd", "prnt se"), ("hcpy", "m5"), ("cmd", "send all abq")]},
    "mode_foam": {"inputs": ["OpenFOAM/couette"], "args": ["-foam", "couette"],
                  "actions": [("cmd", "prnt se"), ("cmd", "ds 1 e 1"), ("hcpy", "m6"), ("cmd", "send all frd")]},
    "mode_vtk": {"inputs": ["h:features/cgx_gap/cases/xg_read_vtk.vtk"], "args": ["-vtk", "xg_read_vtk.vtk"],
                 "actions": [("cmd", "prnt se"), ("hcpy", "m7"), ("cmd", "send all abq")]},
    "orientation_menu": {
        "inputs": ["result.frd"], "args": ["result.frd"],
        "actions": [("cmd", "ds 1 e 1")] + [x for j in range(6) for x in (("menu", "Orientation", j), ("hcpy", f"f{j}"))]},
}


def sh(*a, **k):
    return subprocess.run(list(a), capture_output=True, text=True, **k)


def _write_xauth(path: Path, display: str, cookie: bytes):
    """Write a binary Xauthority file (MIT-MAGIC-COOKIE-1) for one Xvfb display."""
    def rec(family: int, addr: bytes, disp: bytes, name: bytes, data: bytes) -> bytes:
        out = bytearray(struct.pack("!H", family))
        for field in (addr, disp, name, data):
            out += struct.pack("!H", len(field)) + field
        return bytes(out)
    disp = display.lstrip(":").encode()
    name = b"MIT-MAGIC-COOKIE-1"
    raw = rec(65535, b"", disp, name, cookie) + rec(256, socket.gethostname().encode(), disp, name, cookie)
    path.write_bytes(raw)


class Session:
    def __init__(self, cgx, display, work, log, home=None):
        # The tools run here as root (xdotool, ImageMagick's import) read their settings from HOME and
        # the working folder: a new root-only folder, never the session's work folder, which the
        # candidate's cgx can write.
        self.tools = tempfile.mkdtemp(prefix="gui-tools-")
        # Per-session Xauthority cookie readable only by root and this slot's RUN_AS uid, so concurrent
        # candidate GUI sessions on sibling displays cannot connect to each other's Xvfb server.
        self.auth_dir = tempfile.mkdtemp(prefix="gui-auth-")
        self.xauth = Path(self.auth_dir) / "Xauthority"
        _write_xauth(self.xauth, display, secrets.token_bytes(16))
        if RUN_AS and os.geteuid() == 0:
            uid = int(RUN_AS)
            os.chown(self.auth_dir, 0, uid); os.chmod(self.auth_dir, 0o710)
            os.chown(self.xauth, 0, uid); os.chmod(self.xauth, 0o440)
        else:
            os.chmod(self.auth_dir, 0o700); os.chmod(self.xauth, 0o600)
        self.env = dict(PATH=os.environ["PATH"], DISPLAY=display, XAUTHORITY=str(self.xauth), HOME=self.tools)
        self.display, self.work = display, work
        self.home = home or work   # cgx's HOME (new_home)
        self.display_failed = False
        self.xvfb = subprocess.Popen(
            ["Xvfb", display, "-screen", "0", "1600x900x24", "-nolisten", "tcp",
             "-auth", str(self.xauth), "-fbdir", self.tools],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.fb = Path(self.tools) / "Xvfb_screen0"
        # wait for the display's socket AND verify Xvfb actually accepts authenticated X11 clients
        # before launching cgx (under 4-way load, the socket can appear before Xvfb enters accept)
        sock = Path(f"/tmp/.X11-unix/X{display.lstrip(':')}")
        deadline = time.monotonic() + 15.0
        ready = False
        while time.monotonic() < deadline:
            if self.xvfb.poll() is not None:
                break
            if sock.is_socket() and self.xdo("getdisplaygeometry").returncode == 0:
                ready = True
                break
            time.sleep(0.1)
        if not ready:
            if self.xvfb.poll() is None:
                self.xvfb.terminate()
                try:
                    self.xvfb.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.xvfb.kill()
            raise RuntimeError(f"Xvfb {display} did not start")
        time.sleep(0.2)
        self.term = None; self.cgx, self.log = cgx, log
        self.has_ds = True
        self.capture_errors = []
        self.display_failed = False
        self.exited_early = False

    def alive(self) -> bool:
        """True while cgx is still running."""
        return self.term is not None and self.term.poll() is None

    def display_alive(self) -> bool:
        """True while the harness Xvfb server is still healthy."""
        if getattr(self, "display_failed", False):
            return False
        xvfb = getattr(self, "xvfb", None)
        if xvfb is not None and xvfb.poll() is not None:
            self.display_failed = True
            return False
        return True

    def xdo(self, *a):
        r = subprocess.run(["xdotool", *map(str, a)], env=self.env, cwd=self.tools, capture_output=True,
                           text=True)
        xvfb = getattr(self, "xvfb", None)
        if (xvfb is not None and xvfb.poll() is not None) or "Can't open display" in (r.stderr or ""):
            self.display_failed = True
        return r

    @staticmethod
    def _descendant_pids(root_pid: int | None) -> set[int]:
        """Return root_pid and all its descendant PIDs by reading /proc (best-effort)."""
        if not isinstance(root_pid, int) or root_pid <= 0:
            return set()
        pids = {root_pid}
        proc = Path("/proc")
        if not proc.is_dir():
            return pids
        children: dict[int, list[int]] = {}
        try:
            entries = list(proc.iterdir())
        except OSError:
            return pids
        for entry in entries:
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            try:
                stat_txt = (entry / "stat").read_text(encoding="latin-1")
                rest = stat_txt.rsplit(")", 1)[1].split()
                ppid = int(rest[1])
            except (OSError, IndexError, ValueError):
                continue
            children.setdefault(ppid, []).append(pid)
        stack = [root_pid]
        while stack:
            cur = stack.pop()
            for ch in children.get(cur, ()):
                if ch not in pids:
                    pids.add(ch)
                    stack.append(ch)
        return pids

    def _win_geom(self, wid: str) -> tuple[int, int]:
        r = self.xdo("getwindowgeometry", wid)
        if not self.display_alive() or "Can't open display" in (r.stderr or ""):
            self.display_failed = True
            return (0, 0)
        m = re.search(r"Geometry:\s*(\d+)x(\d+)", r.stdout or "")
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)

    def _is_helper_window(self, wid: str) -> bool:
        """True if wid appears to be an xterm or harness terminal/helper window."""
        rn = self.xdo("getwindowname", wid)
        if not self.display_alive() or "Can't open display" in (rn.stderr or ""):
            self.display_failed = True
            return True
        name = (rn.stdout or "").strip().lower()
        if name == "xterm" or name.startswith(("xterm ", "submission terminal", "reference terminal")):
            return True
        rc = self.xdo("getwindowclassname", wid)
        if not self.display_alive() or "Can't open display" in (rc.stderr or ""):
            self.display_failed = True
            return True
        cls = (rc.stdout or "").strip().lower()
        return cls in ("xterm", "uxterm", "lxterminal", "gnome-terminal", "xfce4-terminal")

    def _pick_largest_window(self, wids: list[str], min_dim: int = 100) -> str | None:
        best: tuple[int, int, str] | None = None
        seen: set[str] = set()
        for idx, wid in enumerate(wids):
            if not wid or wid in seen:
                continue
            seen.add(wid)
            if self._is_helper_window(wid):
                if not self.display_alive():
                    return None
                continue
            gw, gh = self._win_geom(wid)
            if not self.display_alive():
                return None
            if gw >= min_dim and gh >= min_dim:
                area = gw * gh
                if best is None or area > best[0]:
                    best = (area, idx, wid)
        return best[2] if best is not None else None

    def _find_window(self) -> str | None:
        """Locate cgx's mapped graphics window on this isolated Xvfb display:
        1. Prefer a visible window titled 'CalculiX GraphiX' (reference cgx default).
        2. Fall back to the largest mapped non-helper window owned by the launched cgx PID
           (or any of its child processes).
        3. Fall back to the largest mapped non-helper window on the isolated display."""
        r = self.xdo("search", "--onlyvisible", "--name", "^CalculiX GraphiX")
        if not self.display_alive() or "Can't open display" in (r.stderr or ""):
            self.display_failed = True
            return None
        ids = [w for w in r.stdout.split() if w]
        if ids:
            picked = self._pick_largest_window(ids, min_dim=100)
            if picked:
                return picked
            if not self.display_alive():
                return None
            return ids[0]

        pids = self._descendant_pids(getattr(self.term, "pid", None))
        pid_ids: list[str] = []
        for pid in sorted(pids):
            rp = self.xdo("search", "--onlyvisible", "--pid", str(pid))
            if not self.display_alive() or "Can't open display" in (rp.stderr or ""):
                self.display_failed = True
                return None
            pid_ids.extend(w for w in rp.stdout.split() if w)
        if pid_ids:
            picked = self._pick_largest_window(pid_ids, min_dim=100)
            if picked:
                return picked
            if not self.display_alive():
                return None

        ra = self.xdo("search", "--onlyvisible", "--name", ".*")
        if not self.display_alive() or "Can't open display" in (ra.stderr or ""):
            self.display_failed = True
            return None
        all_ids = [w for w in ra.stdout.split() if w]
        if not all_ids:
            ra2 = self.xdo("search", "--onlyvisible", "--class", ".*")
            if not self.display_alive() or "Can't open display" in (ra2.stderr or ""):
                self.display_failed = True
                return None
            all_ids = [w for w in ra2.stdout.split() if w]
        if all_ids:
            picked = self._pick_largest_window(all_ids, min_dim=100)
            if picked:
                return picked
            if not self.display_alive():
                return None
        return None

    def start(self, args):
        # cgx is started directly (no terminal emulator): its output goes to the log file, and no
        # other program of the caller's user is on the session's display while cgx runs.
        prog = f"{self.cgx} {' '.join(args)}"
        if RUN_AS:
            nonet_prefix = ""
            for cand_nonet in (Path("/usr/local/lib/calculix-nonet.py"),
                               Path("/tests/verifier/nonet.py"),
                               Path(__file__).resolve().parents[1] / "nonet.py"):
                if cand_nonet.is_file():
                    nonet_prefix = f"python3 -I {cand_nonet} --best-effort "
                    break
            prog = (f"{nonet_prefix}prlimit --fsize={MAX_FILE} setpriv --reuid={RUN_AS} --regid={RUN_AS} --clear-groups env -i PATH=/usr/bin:/bin "
                    f"PWD={self.work} HOME={self.home} DISPLAY={self.display} XAUTHORITY={self.xauth} LC_ALL=C.UTF-8 OMP_NUM_THREADS=1 {GL_ENV} {prog}")
        cmd = f"cd {self.work} && exec {prog} > {self.log} 2>&1 < /dev/null"
        # cgx's own HOME is a folder of its own (it reads $HOME/.cgx); with RUN_AS it is set by setpriv
        env = dict(self.env, OMP_NUM_THREADS="1", **dict([GL_ENV.split("=")]),
                   **({} if RUN_AS else {"HOME": str(self.home)}))
        self.term = subprocess.Popen(["bash", "-c", cmd], env=env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        # the instruction's 20 s from start, on a monotonic clock, with a last search at the deadline
        deadline = time.monotonic() + START_WAIT
        while True:
            last = time.monotonic() >= deadline
            if self.xvfb.poll() is not None:
                self.display_failed = True
                return False
            wid = self._find_window()
            if self.display_failed or self.xvfb.poll() is not None:
                self.display_failed = True
                return False
            if wid:
                self.wid = wid
                break
            if self.term.poll() is not None:
                # Xvfb was already verified ready and authenticated before launching cgx; do NOT
                # trust candidate log strings like "cannot open display" to trigger a grader abort.
                if self.xvfb.poll() is not None or self.xdo("getdisplaygeometry").returncode != 0:
                    self.display_failed = True
                return False
            if last:
                return False
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
        self.xdo("windowmove", self.wid, 0, 0)
        has_input = any(a and not str(a).startswith("-") for a in args)
        return self._wait_startup_ready(has_input=has_input)

    def _log_size(self) -> int:
        log = getattr(self, "log", None)
        if log is None:
            return 0
        try:
            return os.path.getsize(log)
        except OSError:
            return 0

    def _read_fb(self) -> bytes | None:
        fb = getattr(self, "fb", None)
        if fb is None:
            return None
        try:
            data = fb.read_bytes()
            return data if data else None
        except OSError:
            return None

    @staticmethod
    def _fb_has_content(fb: bytes | None) -> bool:
        """True when the framebuffer's top-left graphics window region has rendered non-uniform
        content (not a blank single-color unrendered window). Works on Xvfb XWD dumps and falls
        back cleanly to byte uniformity on synthetic buffers."""
        if not fb:
            return False
        if len(fb) >= 100:
            try:
                hdr_sz, ver, pix_fmt, _depth, w, h = struct.unpack_from(">6I", fb, 0)
                bpp, bpl = struct.unpack_from(">2I", fb, 44)
                (ncolors,) = struct.unpack_from(">I", fb, 76)
            except struct.error:
                hdr_sz = ver = pix_fmt = w = h = bpp = bpl = ncolors = 0
            if ver == 7 and pix_fmt == 2 and bpp in (24, 32) and w > 0 and h > 0 and bpl > 0:
                pix_off = hdr_sz + ncolors * 12
                stride_px = bpp // 8
                max_x = min(w, 760)
                max_y = min(h, 580)
                if pix_off + max_y * bpl <= len(fb):
                    counts: dict[bytes, int] = {}
                    for yy in range(40, max_y, 24):
                        row_off = pix_off + yy * bpl
                        for xx in range(40, max_x, 24):
                            p = row_off + xx * stride_px
                            rgb = fb[p:p + 3]
                            counts[rgb] = counts.get(rgb, 0) + 1
                    if len(counts) >= 3:
                        return True
                    if len(counts) == 2 and min(counts.values()) >= 2:
                        return True
                    return False
        return len(set(fb[:4096])) > 1

    def _wait_startup_ready(
        self,
        has_input: bool,
        min_settle: float = 1.5,
        max_wait: float = START_READY_WAIT,
        poll: float = 0.25,
        stable: int = 3,
    ) -> bool:
        """Bounded, symmetric post-map readiness phase (no private readiness markers): wait at
        least `min_settle` s and until both the Xvfb framebuffer and terminal log have stopped
        changing for `stable` consecutive polls (and for model-loading sessions, after either a
        post-map redraw or non-blank rendered window content is observed), capped at `max_wait` s."""
        t0 = time.monotonic()
        term = getattr(self, "term", None)
        if getattr(self, "fb", None) is None:
            time.sleep(min_settle)
            return self.display_alive() and (term is None or term.poll() is None)
        init_fb = self._read_fb()
        prev_hash = hashlib.sha256(init_fb).digest() if init_fb else None
        prev_log_sz = self._log_size()
        saw_redraw = False
        has_drawn = self._fb_has_content(init_fb)
        quiet = 0
        while True:
            if term is not None and term.poll() is not None:
                return False
            if not self.display_alive():
                return False
            elapsed = time.monotonic() - t0
            if elapsed >= min_settle and quiet >= stable and (not has_input or has_drawn or saw_redraw):
                return True
            if elapsed >= max_wait:
                return True
            time.sleep(min(poll, max(0.0, max_wait - elapsed)))
            if term is not None and term.poll() is not None:
                return False
            if not self.display_alive():
                return False
            cur_fb = self._read_fb()
            cur_hash = hashlib.sha256(cur_fb).digest() if cur_fb else None
            cur_log_sz = self._log_size()
            if cur_hash != prev_hash:
                saw_redraw = True
                quiet = 0
            elif cur_log_sz != prev_log_sz:
                quiet = 0
            else:
                quiet += 1
            if not has_drawn and self._fb_has_content(cur_fb):
                has_drawn = True
            prev_hash = cur_hash
            prev_log_sz = cur_log_sz

    _NON_VISUAL_CMDS = ("prnt", "send", "seta", "elty", "asgn", "save", "hcpy", "quit")

    def cmd(self, text, wait=1.5, visual=None):
        if visual is None:
            head = text.lstrip().split(None, 1)[0].lower() if text.strip() else ""
            visual = head not in self._NON_VISUAL_CMDS
        b = self._frame_hash() if visual and wait > 0 else None
        self.xdo("mousemove", 450, 300); self.xdo("type", "--delay", 20, text); self.xdo("key", "Return")
        if wait > 0:
            self.wait_quiescent(wait, max_wait=max(3.5, wait + 0.5), before=b)

    def _frame_hash(self):
        try:
            data = self.fb.read_bytes()
            if data:
                return hashlib.sha256(data).digest()
        except OSError:
            pass
        return None

    REDRAW_WINDOW = 3.0  # instruction.md: menus and redraws after an interactive action settle within 3 s

    def wait_quiescent(self, settle=0.4, poll=0.15, max_wait=3.0, before=None, stable=2,
                       min_wait=None) -> bool:
        """Wait at least `settle` s (and across the full 3.0 s redraw contract window when waiting
        for a post-action redraw with `before` given and `settle >= 1.0`), then until `stable`
        consecutive polls `poll` s apart match the previous capture (and differ from `before` when
        given, bounded at `max_wait` s total), so slower or two-stage GUI repaints (such as
        immediate popup dismissal followed by a background redraw within 3.0 s) settle before a
        checkpoint screenshot. Returns True when the framebuffer stabilized, False if cgx exited
        early or the deadline expired while the display was still changing."""
        if before is None:
            before_hashes = None
        elif isinstance(before, (bytes, bytearray)):
            before_hashes = {bytes(before)}
        else:
            vals = {bytes(x) for x in before if x is not None}
            before_hashes = vals or None
        if min_wait is None:
            min_wait = (
                self.REDRAW_WINDOW
                if (before_hashes is not None and settle >= 1.0 and max_wait >= self.REDRAW_WINDOW)
                else 0.0
            )
        req_wait = max(settle, min_wait)
        eff_max = max(max_wait, req_wait + stable * poll) if min_wait > 0.0 else max_wait
        t0 = time.monotonic()
        term = getattr(self, "term", None)
        if term is not None and term.poll() is not None:
            return False
        if not self.display_alive():
            return False
        prev = self._frame_hash()
        same = 0
        while True:
            elapsed = time.monotonic() - t0
            if elapsed >= eff_max:
                break
            if term is not None and term.poll() is not None:
                return False
            if not self.display_alive():
                return False
            rem = eff_max - elapsed
            time.sleep(min(poll, max(0.0, rem)))
            if term is not None and term.poll() is not None:
                return False
            if not self.display_alive():
                return False
            cur = self._frame_hash()
            changed_from_before = before_hashes is None or cur not in before_hashes
            if prev is not None and cur == prev and changed_from_before:
                same += 1
                if same >= stable and (time.monotonic() - t0) >= req_wait:
                    return True
            else:
                same = 0
            prev = cur
        if term is not None and term.poll() is not None:
            return False
        if not self.display_alive():
            return False
        return prev is not None and self._frame_hash() == prev

    def menu(self, main, sub, shot=None):
        # without datasets (cgx -b on geometry) the main menu has no Datasets entry: shift up one
        k = MAIN[main] - (0 if self.has_ds else 1)
        y_main = MAIN_Y0 + ROW_H * k
        pre_menu = self._frame_hash()
        self.xdo("mousemove", 20, 20); self.xdo("mousedown", 1); self.wait_quiescent(0.4, before=pre_menu)
        b = self._frame_hash()
        self.xdo("mousemove", MAIN_X, y_main); self.wait_quiescent(0.5, before=b)
        if sub is not None:
            j = VIEWING.index(sub) if isinstance(sub, str) else sub
            y_sub = y_main + SUB_DY + ROW_H * j
            # Enter the submenu horizontally first so the pointer does not cross sibling main rows
            self.xdo("mousemove", SUB_X, y_main); time.sleep(0.1)
            b = self._frame_hash()
            self.xdo("mousemove", SUB_X, y_sub); self.wait_quiescent(0.5, before=b)
        if shot:   # the menu (and submenu) as it is open, the chosen entry highlighted
            self.shot(shot)
        b = self._frame_hash()
        self.xdo("mouseup", 1); self.wait_quiescent(1.2, max_wait=3.5, before=(b, pre_menu))

    def drag(self, button, x1, y1, x2, y2):
        b = self._frame_hash()
        self.xdo("mousemove", x1, y1); self.xdo("mousedown", button)
        for t in range(1, 11):
            self.xdo("mousemove", x1 + (x2 - x1) * t // 10, y1 + (y2 - y1) * t // 10); time.sleep(0.05)
        self.xdo("mouseup", button); self.wait_quiescent(1.0, max_wait=3.5, before=b)

    def shot(self, path):
        """A screenshot of the display; a capture the harness fails twice (ImageMagick's own error or
        time-out) is listed in capture_errors: a grader failure, never the candidate's."""
        for attempt in range(2):
            try:
                r = subprocess.run(["import", "-window", "root", str(path)], env=self.env, cwd=self.tools,
                                   capture_output=True, timeout=60)
                if r.returncode == 0 and Path(path).is_file() and Path(path).stat().st_size > 0:
                    return
            except subprocess.TimeoutExpired:
                pass
            Path(path).unlink(missing_ok=True)
            if getattr(self, "xvfb", None) is not None and self.xvfb.poll() is not None:
                self.display_failed = True
            time.sleep(1)
        self.capture_errors.append(Path(path).name)

    def close(self, via_menu: bool = False):
        """Verify cgx is still alive, then send `quit` (or select main menu > QUIT when
        via_menu=True) and wait up to QUIT_WAIT s for cgx to exit; then stop what is left.
        Returns cgx's exit status, or None when it did not exit (it is then killed). Sets
        self.exited_early=True if cgx had already exited before quit was requested."""
        code = None
        if self.term:
            if self.term.poll() is not None:
                self.exited_early = True
                code = self.term.returncode
            else:
                if via_menu:
                    k = MAIN["QUIT"] - (0 if self.has_ds else 1)
                    y_quit = MAIN_Y0 + ROW_H * k
                    self.xdo("mousemove", 20, 20); self.xdo("mousedown", 1); time.sleep(0.3)
                    self.xdo("mousemove", MAIN_X, y_quit); time.sleep(0.3)
                    self.xdo("mouseup", 1)
                else:
                    self.cmd("quit", 0)
                t0 = time.monotonic()
                deadline = t0 + QUIT_WAIT
                while True:
                    now = time.monotonic()
                    last = now >= deadline
                    if self.term.poll() is not None:
                        code = self.term.returncode; break
                    if last:
                        break
                    time.sleep(min(0.25, max(0.0, deadline - now)))
        xvfb = getattr(self, "xvfb", None)
        if xvfb is not None and xvfb.poll() is not None:
            self.display_failed = True
        for p in (self.term, self.xvfb):
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
        subprocess.run(["pkill", "-f", f"Xvfb {self.display}"], capture_output=True)
        return code


def run(name, out: Path, cgx, display):
    spec = SESSIONS[name]
    # fixed path: cgx writes the input file's full path into some outputs (graph files)
    work = Path("/tmp/gui-work") / name
    shutil.rmtree(work, ignore_errors=True); work.mkdir(parents=True)
    for f in spec["inputs"]:
        src = Path(__file__).resolve().parent / f[2:] if f.startswith("h:") else EXAMPLES / f
        dst = work / Path(f).name
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy(src, dst)
    if RUN_AS:  # a copied folder tree must belong to the cgx user too
        subprocess.run(["chown", "-R", f"{RUN_AS}:{RUN_AS}", str(work)], check=False)
    prepare_work(work)
    home = new_home(work)
    before = snapshot(work) or {}
    out.mkdir(parents=True, exist_ok=True)
    s = Session(cgx, display, work, out / "terminal.log", home)
    s.has_ds = any(f.endswith(".frd") for f in spec["inputs"])
    status = "ok"
    if not s.start(spec["args"]):
        status = "display-error" if s.display_failed else "no-window"
    else:
        for i, act in enumerate(spec["actions"]):
            if not s.display_alive():
                status = "display-error"
                break
            if not s.alive():
                status = "display-error" if (not s.display_alive() or s.xdo("getdisplaygeometry").returncode != 0) else "exited-early"
                break
            kind = act[0]
            if kind == "cmd":
                s.cmd(act[1], act[2] if len(act) > 2 else 1.5)
            elif kind == "menu":
                s.menu(act[1], act[2], shot=out / f"shot-{i:02d}-open.png")
            elif kind == "drag":
                s.drag(*act[1:])
            elif kind == "keyat":  # a key pressed with the pointer at (x, y): picking
                b = s._frame_hash()
                s.xdo("mousemove", act[2], act[3]); time.sleep(0.3); s.xdo("key", act[1])
                s.wait_quiescent(0.8, max_wait=3.5, before=b)
            elif kind == "hcpy":
                s.cmd(f"hcpy png {act[1]}", 2, visual=False)
            if not s.display_alive():
                status = "display-error"
                break
            if not s.alive():
                status = "display-error" if (not s.display_alive() or s.xdo("getdisplaygeometry").returncode != 0) else "exited-early"
                break
            s.shot(out / f"shot-{i:02d}.png") if kind in ("menu", "drag") else None
        if status == "ok":
            if not s.display_alive():
                status = "display-error"
            elif not s.alive():
                status = "display-error" if (not s.display_alive() or s.xdo("getdisplaygeometry").returncode != 0) else "exited-early"
            else:
                s.shot(out / "shot-final.png")
    code = s.close(via_menu=bool(spec.get("quit_via_menu")))
    shutil.rmtree(s.tools, ignore_errors=True)
    shutil.rmtree(s.auth_dir, ignore_errors=True)
    if s.display_failed:
        status = "display-error"
    elif status == "ok" and s.exited_early:
        status = "exited-early"
    elif status == "ok" and code is None:
        status = "killed"
    safe_collect(work, before, out)
    (out / "capture_errors").write_text("".join(n + "\n" for n in s.capture_errors))
    (out / "status").write_text(status + "\n")
    (out / "exit").write_text(f"{'none' if code is None else code}\n")
    shutil.rmtree(work, ignore_errors=True); shutil.rmtree(home, ignore_errors=True)
    return status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session"); ap.add_argument("out", type=Path)
    ap.add_argument("--cgx", default="cgx"); ap.add_argument("--display", default=":11")
    ap.add_argument("--runs", type=int, default=2)
    a = ap.parse_args()
    names = list(SESSIONS) if a.session == "all" else [a.session]
    res = {}
    for n in names:
        for r in range(1, a.runs + 1):
            res[f"{n}/r{r}"] = run(n, a.out / n / f"r{r}", a.cgx, a.display)
    print(json.dumps(res))


if __name__ == "__main__":
    main()

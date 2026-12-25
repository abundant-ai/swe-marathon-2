#!/usr/bin/env python3
"""More scripted cgx GUI sessions (feature group `gui`), built on gui_sessions.Session.

    sessions_extra.py <session|all|list> <out_dir> [--cgx cgx] [--display :N] [--runs 2]

Each session is graded like the base sessions: cgx's terminal log (masked), every file it
writes (`send`, hcpy menu entries, ...), `hcpy png` images, the screenshots at the checkpoints
(shot-NN-open.png with a menu held open, shot-NN.png after a menu choice, drag, click or wheel
turn, shot-final.png) and how cgx ends after `quit` (`status`, `exit`; see gui_sessions.py).

Geometry used for picking (window at (0,0), drawing area x 172..775, y 7..608):
after `rot -z` + `frame` on a 20 x 20 model in the xy plane (plate.fbd, block.frd top face,
the meshed plate), model (X, Y) lies at pixel (234 + 24 X, 546 - 24 Y).

Menus: GLUT pop-ups opened at (20, 20) on the 1600x900x24 Xvfb display (main popup width 173 px,
x=20..192, 17 px rows). Main entry k is centred at y = 31 + 17 k; in a submenu opened from an
entry centred at y, entry j is centred at y + 2 + 17 j. Main entries are shifted up by one when
there are no datasets (no "Datasets" entry, e.g. `cgx -b`), and down by one after a `menu` command
created the "User" entry (between Graph and Orientation).
"""
import argparse, json, os, shutil, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, os.environ.get("HARVEST", "/h"))  # harvest dir when this folder is mounted alone
import gui_sessions as G  # noqa: E402

EX = G.EXAMPLES
MAINS = ["Datasets", "Viewing", "Animate", "Frame", "Zoom", "Center", "Enquire", "Cut", "Graph",
         "Orientation", "Hardcopy", "Help", "Toggle CommandLine", "QUIT"]
VIEW = ["Show All Elements With Light", "Show Bad Elements", "FILL", "LINES", "DOTS", "Flip shell elements",
        "Toggle Culling Back/Front", "Toggle Illuminate Backface", "Toggle Model Edges", "Toggle Element Edges",
        "Toggle Surfaces/Volumes", "Toggle Move-Z/Zoom", "Toggle Background Color", "Toggle Vector-Plot",
        "Toggle Add-Displacement", "Toggle Shaded Results", "Toggle Transparency", "Toggle Ruler", "Colormap"]
ANIM = ["Start", "Tune-Value", "Steps per Period", "Time per Period", "Toggle Real Displacements",
        "Toggle Static Model Edges", "Toggle Static Element Edges", "Toggle Dataset Sequence"]
CUT = ["switch plot", "Node 1", "Node 2", "Node 3", "Vector", "X plane", "Y plane", "Z plane", "Uncut"]
HARD = ["Tga-Hardcopy", "Ps-Hardcopy", "Gif-Hardcopy", "Png-Hardcopy", "Start Recording Gif-Movie"]
CMAPS = ["classic", "jet", "turbo", "viridis", "inferno", "coolwarm", "gray"]
W0 = (100, 650)  # a pointer position in the main window outside the drawing area


def P(x, y):
    """screen pixel of model point (x, y) after `rot -z` + `frame` on a 20 x 20 model"""
    return 234 + round(24 * x), 546 - round(24 * y)


def menu(main, *subs, ds=True, user=False, xs=None):
    """('menu', [(x, y), ...]): hover path through nested GLUT menus, release at the last point.
    main: name in MAINS; subs: entry indices (int) or names in the matching list."""
    if main == "User":
        k = 9 - (0 if ds else 1)
    else:
        k = MAINS.index(main) - (0 if ds else 1) + (1 if user and MAINS.index(main) > 8 else 0)
    lists = {"Viewing": VIEW, "Animate": ANIM, "Cut": CUT, "Hardcopy": HARD}
    y = G.MAIN_Y0 + G.ROW_H * k
    pts = [(G.MAIN_X, y)]
    xs = list(xs or [225, 450, 610])
    for lvl, s in enumerate(subs):
        if isinstance(s, str):
            s = (lists[main] if lvl == 0 else CMAPS).index(s)
        y = y + G.SUB_DY + G.ROW_H * s
        pts.append((xs[lvl], y))
    return ("menu", pts)


def cmd(t, wait=1.5):
    return ("cmd", t, wait)


def keys(spec):
    """'n@x,y n@x,y' -> keyat actions; keysym names allowed (space, Return)."""
    out = []
    for tok in spec.split():
        k, xy = tok.rsplit("@", 1)
        x, y = map(int, xy.split(","))
        out.append(("keyat", k, x, y))
    return out


def pk(key, mx, my):
    """press key at model point (mx, my)"""
    x, y = P(mx, my)
    return ("keyat", key, x, y)


class Sess(G.Session):
    def menupath(self, pts, shot=None):
        pre_menu = self._frame_hash()
        self.xdo("mousemove", 20, 20); self.xdo("mousedown", 1); self.wait_quiescent(0.4, before=pre_menu)
        prev_y = None
        for idx, (x, y) in enumerate(pts):
            # Step horizontally into each opened submenu before sliding down to the target row
            if idx > 0 and prev_y is not None and y != prev_y:
                self.xdo("mousemove", x, prev_y); time.sleep(0.1)
            b = self._frame_hash()
            self.xdo("mousemove", x, y); self.wait_quiescent(0.5, before=b)
            prev_y = y
        if shot:   # the open menus, the entry about to be chosen highlighted
            self.shot(shot)
        b = self._frame_hash()
        self.xdo("mouseup", 1); self.wait_quiescent(1.5, max_wait=3.5, before=(b, pre_menu))
    # close(): gui_sessions.Session.close (types `quit` or menu QUIT, waits for cgx's exit, returns status)


def do(s, act, out, i):
    kind = act[0]
    if kind == "cmd":
        s.cmd(act[1], act[2] if len(act) > 2 else 1.5)
    elif kind == "cmdw0":  # type a command with the pointer outside the drawing area
        w = act[2] if len(act) > 2 else 1.5
        b = s._frame_hash() if w > 0 else None
        s.xdo("mousemove", *W0); s.xdo("type", "--delay", 20, act[1]); s.xdo("key", "Return")
        if w > 0:
            s.wait_quiescent(w, max_wait=max(3.5, w + 0.5), before=b)
    elif kind == "hcpy":
        s.cmd(f"hcpy png {act[1]}", 2.5, visual=False)
    elif kind == "hcpyw0":
        s.xdo("mousemove", *W0); s.xdo("type", "--delay", 20, f"hcpy png {act[1]}"); s.xdo("key", "Return")
        s.wait_quiescent(2.5, max_wait=3.5)
    elif kind == "menu":
        s.menupath(act[1], shot=out / f"shot-{i:02d}-open.png")
    elif kind == "keyat":  # a key pressed with the pointer at (x, y)
        b = s._frame_hash()
        s.xdo("mousemove", act[2], act[3]); time.sleep(0.3); s.xdo("key", act[1])
        s.wait_quiescent(0.8, max_wait=3.5, before=b)
    elif kind == "key":  # keys at the current pointer position
        b = s._frame_hash()
        for k in act[1].split():
            s.xdo("key", k); time.sleep(0.4)
        s.wait_quiescent(0.6, max_wait=3.5, before=b)
    elif kind == "type":  # text without Return at the current pointer position
        b = s._frame_hash()
        s.xdo("type", "--delay", 30, act[1]); s.wait_quiescent(0.6, max_wait=3.5, before=b)
    elif kind == "move":
        s.xdo("mousemove", act[1], act[2]); time.sleep(0.5)
    elif kind == "click":  # button, x, y
        b = s._frame_hash()
        s.xdo("mousemove", act[2], act[3]); time.sleep(0.3); s.xdo("click", act[1])
        s.wait_quiescent(1.0, max_wait=3.5, before=b)
    elif kind == "wheel":  # button 4/5, x, y, n
        b = s._frame_hash()
        s.xdo("mousemove", act[2], act[3]); time.sleep(0.3)
        for _ in range(act[4]):
            s.xdo("click", act[1]); time.sleep(0.15)
        s.wait_quiescent(0.8, max_wait=3.5, before=b)
    elif kind == "drag":
        s.drag(*act[1:])
    elif kind == "sleep":
        time.sleep(act[1])
    elif kind == "shot":
        s.shot(out / f"shot-{i:02d}.png")
    if kind in ("menu", "drag", "click", "wheel"):
        s.shot(out / f"shot-{i:02d}.png")


def run(name, out: Path, cgx, display):
    spec = SESSIONS[name]
    work = Path("/tmp/gui-work") / name  # fixed path: cgx writes the input path into graph files
    shutil.rmtree(work, ignore_errors=True); work.mkdir(parents=True)
    for f in spec["inputs"]:
        src = EX / f[3:] if f.startswith("ex:") else HERE / f
        shutil.copy(src, work / Path(f).name)
    G.prepare_work(work)
    home = G.new_home(work)   # cgx's HOME, with the user menu's .cgx; not part of the job's files
    before = G.snapshot(work) or {}
    out.mkdir(parents=True, exist_ok=True)
    s = Sess(cgx, display, work, out / "terminal.log", home)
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
            do(s, act, out, i)
            if not s.display_alive():
                status = "display-error"
                break
            if not s.alive():
                status = "display-error" if (not s.display_alive() or s.xdo("getdisplaygeometry").returncode != 0) else "exited-early"
                break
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
    G.safe_collect(work, before, out)
    (out / "capture_errors").write_text("".join(n + "\n" for n in s.capture_errors))
    (out / "status").write_text(status + "\n")
    (out / "exit").write_text(f"{'none' if code is None else code}\n")
    shutil.rmtree(work, ignore_errors=True); shutil.rmtree(home, ignore_errors=True)
    return status


SESSIONS = {}
DSX = [260, 485, 610]  # x of dataset menu levels for block.frd

# Datasets menu: step submenus, datasets, the -Entity- submenu and its -Parameter- submenu
SESSIONS["gui_datasets_menu"] = {
    "inputs": ["src/block.frd"], "args": ["block.frd"],
    "actions": [menu("Datasets", 2, 0, xs=DSX), menu("Datasets", 0, 3, xs=DSX), ("hcpy", "ds1"),
                menu("Datasets", 0, 0, xs=DSX), ("hcpy", "ds2"),
                menu("Datasets", 3, 1, xs=DSX), menu("Datasets", 0, 6, xs=DSX), ("hcpy", "ds3"),
                menu("Datasets", 0, 11, xs=DSX), ("hcpy", "ds4"),
                menu("Datasets", 4, 2, xs=DSX), menu("Datasets", 0, 0, xs=DSX), ("hcpy", "ds5"),
                menu("Datasets", 1, 1, xs=DSX), menu("Datasets", 0, 14, 0, xs=DSX), ("hcpy", "ds6"),
                cmd("prnt se")],
}

# Paired FRD + solver deck launch with -read forcing full dataset loading and solver-defined sets
SESSIONS["gui_mode_read_pair"] = {
    "inputs": ["src/block.frd", "src/block.inp"], "args": ["-read", "-v", "block.frd", "block.inp"],
    "actions": [cmd("prnt se"), cmd("ds 1 e 4"), ("hcpy", "rp1"), cmd("send all frd")],
}

TOP = ["rot -z", "frame"]
BLK = {"inputs": ["src/block.frd"], "args": ["block.frd"]}

# Viewing entries not in post_menus, the Colormap submenu, Move-Z with the middle button, wheel zoom
SESSIONS["gui_viewing_more"] = dict(BLK, actions=[
    cmd("ds 2 e 7"), menu("Viewing", "Toggle Illuminate Backface"), menu("Viewing", "Toggle Culling Back/Front"),
    ("hcpy", "v1"), menu("Viewing", "Toggle Culling Back/Front"), menu("Viewing", "Toggle Illuminate Backface"),
    menu("Viewing", "Toggle Surfaces/Volumes"), menu("Viewing", "LINES"), ("hcpy", "v2"),
    menu("Viewing", "DOTS"), ("hcpy", "v3"), menu("Viewing", "FILL"), menu("Viewing", "Toggle Surfaces/Volumes"),
    menu("Viewing", "Toggle Shaded Results"), ("hcpy", "v4"), menu("Viewing", "Toggle Shaded Results"),
    ] + [x for m in range(7) for x in (menu("Viewing", "Colormap", m), ("hcpy", f"cm{m}"))] + [
    cmd("ds 1 e 4"), menu("Viewing", "Toggle Vector-Plot"), ("hcpy", "v5"), cmd("scal v 3"), ("hcpy", "v6"),
    menu("Viewing", "Toggle Vector-Plot"), cmd("ds 2 e 7"),
    menu("Viewing", "Toggle Move-Z/Zoom"), ("drag", 2, 450, 300, 450, 250), ("hcpy", "v7"),
    ("wheel", 4, 450, 300, 3), ("hcpy", "v8"), menu("Viewing", "Toggle Move-Z/Zoom"), cmd("frame"),
    ("wheel", 5, 450, 300, 4), ("hcpy", "v9"), ("wheel", 4, 450, 300, 2), ("hcpy", "v10"),
    menu("Viewing", "Toggle Add-Displacement"), cmd("scal d 500"), ("hcpy", "v11"),
    menu("Viewing", "Toggle Add-Displacement"), menu("Viewing", "Toggle Ruler"), menu("Viewing", "Toggle Background Color"),
    ("hcpy", "v12"), menu("Viewing", "Show Bad Elements"), cmd("prnt se -NJBY"),
    menu("Viewing", "Show All Elements With Light"), ("hcpy", "v13")])

# Frame / Zoom / Center / Enquire: menu entries that wait for mouse clicks in the drawing area
SESSIONS["gui_frame_zoom_center_enquire"] = dict(BLK, actions=[
    cmd("ds 2 e 7")] + [cmd(c) for c in TOP] + [
    menu("Zoom"), ("click", 1, *P(10, 10)), ("click", 1, *P(20, 20)), ("hcpy", "z1"),
    menu("Frame"), ("hcpy", "z2"),
    menu("Center"), ("click", 1, *P(20, 20)), ("hcpy", "z3"),
    menu("Enquire"), ("click", 1, *P(15, 10)), menu("Enquire"), ("click", 1, *P(20, 20)),
    menu("Center"), ("click", 1, 180, 20), menu("Frame"), ("hcpy", "z4"),
    menu("Orientation", 2), menu("Enquire"), ("click", 1, 450, 300), ("hcpy", "z5")])

# Cut menu: x/y/z planes through a picked node, the vector plane, three nodes, switch plot, uncut
SESSIONS["gui_cut_menu"] = dict(BLK, actions=[
    cmd("ds 2 e 7")] + [cmd(c) for c in TOP] + [
    menu("Cut", "X plane"), ("click", 1, *P(10, 10)), ("hcpy", "c1"), cmd("prnt se -qcut"),
    menu("Cut", "Uncut"), menu("Cut", "Y plane"), ("click", 1, *P(5, 15)), cmd("prnt se -qcut"),
    menu("Cut", "Uncut"), cmd("ds 1 e 4"), menu("Cut", "Vector"), ("click", 1, *P(15, 15)), ("hcpy", "c2"),
    menu("Cut", "Uncut"), cmd("ds 2 e 7"), menu("Cut", "switch plot"), menu("Cut", "X plane"), ("click", 1, *P(5, 5)),
    menu("Cut", "switch plot"), menu("Cut", "Y plane"), ("click", 1, *P(10, 10)), ("hcpy", "c3"), cmd("prnt se -qcut"),
    menu("Cut", "Uncut"), cmd("rot u 40"), cmd("frame"),
    menu("Cut", "Node 1"), ("click", 1, 354, 568), menu("Cut", "Node 2"), ("click", 1, 714, 384),
    menu("Cut", "Node 3"), ("click", 1, 474, 45), ("hcpy", "c4"), cmd("prnt se -qcut"), cmd("send -qcut abq"),
    menu("Cut", "Uncut"), menu("Cut", "Z plane"), ("click", 1, 474, 45), cmd("prnt se -qcut"), ("hcpy", "c5"),
    menu("Cut", "Uncut"), ("hcpy", "c6")])

# Graph menu: values over length (pick nodes, right button ends), over datasets / time (needs a sequence)
SESSIONS["gui_graph_menu"] = dict(BLK, actions=[
    cmd("asgn graph off"), cmd("ds 2 e 7")] + [cmd(c) for c in TOP] + [
    menu("Graph", 0), ("click", 1, *P(0, 10)), ("click", 1, *P(10, 10)), ("click", 1, *P(20, 10)),
    ("click", 3, 450, 300), cmd("prnt sq"),
    menu("Graph", 1), menu("Graph", 2),
    menu("Animate", "Toggle Dataset Sequence"), menu("Datasets", 1, 0, xs=DSX), menu("Datasets", 0, 3, xs=DSX),
    menu("Graph", 1), ("click", 1, *P(20, 20)), ("click", 1, *P(15, 20)), ("click", 3, 450, 300),
    menu("Graph", 2), ("click", 1, *P(20, 20)), ("click", 3, 450, 300),
    menu("Animate", "Toggle Dataset Sequence"), cmd("ds 2 e 7"), cmd("prnt sq"), ("hcpy", "g1")])

# Hardcopy menu: tga, ps, gif, png window dumps
# Multi-frame GIF movie recording via `movi`: records 4 distinct frames into movie.gif and cleans up
SESSIONS["gui_gif_movie"] = {
    "inputs": ["src/block.frd", "src/movie_steps.fbd"], "args": ["block.frd"],
    "actions": [cmd("read movie_steps.fbd", 3.0), ("sleep", 2.0)],
}

SESSIONS["gui_hardcopy_menu"] = dict(BLK, actions=[
    cmd("ds 2 e 7"), menu("Hardcopy", "Tga-Hardcopy"), ("sleep", 1), menu("Hardcopy", "Png-Hardcopy"), ("sleep", 2),
    menu("Hardcopy", "Gif-Hardcopy"), ("sleep", 2), menu("Hardcopy", "Ps-Hardcopy"), ("sleep", 3),
    cmd("rot x"), menu("Hardcopy", "Png-Hardcopy"), ("sleep", 2), menu("Hardcopy", "Tga-Hardcopy"), ("sleep", 1)])

# Help menu: quick reference to the terminal; manual entries start the (redefined) browser;
# exits via the main menu QUIT entry rather than typed `quit`.
SESSIONS["gui_help_menu"] = dict(BLK, quit_via_menu=True, actions=[
    menu("Help", 0), cmd("asgn browser true"), cmd("asgn cgxhelpfile cgx.html"), cmd("asgn ccxhelpfile ccx.html"),
    menu("Help", 1), menu("Help", 2), cmd("help")])

PLATE = {"inputs": ["plate.fbd"], "args": ["-b", "plate.fbd"]}
GEO = [cmd("rot -z"), cmd("frame"), cmd("plot la all"), cmd("plus pa all"), cmd("plus sa all")]

# qpnt / qlin / qnor: create and move points, straight lines, arcs, splines, normal lines
SESSIONS["gui_qpnt_qlin"] = dict(PLATE, actions=GEO + [
    cmd("qpnt"), pk("g", 5, -1.5), pk("g", 15, -1.5), pk("p", 10, 0), pk("m", 10, -1), pk("u", 10, -1),
    pk("p", 20, 0), pk("p", 20, 10), pk("w", 0, 0), pk("w", 20, 20), pk("q", 10, 10), cmd("prnt se all"),
    cmd("qlin"), pk("b", 0, 0), pk("g", 10, 10), pk("c", 10, 0), pk("g", 20, 0),
    pk("b", 0, 20), pk("t", 10, 10), pk("g", 20, 20), pk("b", 0, 10), pk("m", 10, 20), pk("g", 20, 10),
    pk("u", 10, 10), pk("q", 10, 10), cmd("prnt se all"), ("hcpy", "l1"),
    cmd("qlin"), pk("l", 5, 0), pk("p", 10, 0), ("type", "2"), ("key", "Return"), pk("s", 15, 20),
    pk("q", 10, 10), cmd("prnt se all"),
    cmd("qnor"), pk("p", 0, 0), pk("p", 10, 10), pk("p", 0, 20), ("type", "5"), ("key", "Return"),
    pk("q", 10, 10), cmd("prnt se all"), cmd("send all fbd"), ("hcpy", "l2")])

# qdiv / qbia / qmsh: line divisions and bias by key strokes, then interactive remeshing
SESSIONS["gui_qdiv_qbia_qmsh"] = dict(PLATE, actions=GEO + [
    cmd("qdiv"), pk("8", 5, 0), pk("a", 10, 10), ("keyat", "r", 400, 230), ("keyat", "r", 520, 350),
    pk("6", 10, 15), pk("i", 10, 10), pk("space", 15, 0), ("type", "12"), pk("q", 10, 10), cmd("prnt se all"),
    cmd("qbia"), pk("3", 0, 5), pk("c", 0, 5), pk("space", 0, 15), ("type", "15"), pk("q", 10, 10), cmd("prnt se all"),
    cmd("elty all qu8"), cmd("mesh all", 3), cmd("plus ea all"), ("hcpy", "m1"),
    cmd("qmsh"), pk("l", 5, 10), pk("6", 5, 10), pk("l", 20, 5), pk("b", 20, 5), pk("2", 20, 5),
    pk("s", 15, 15), pk("h", 15, 15), pk("t", 15, 15), pk("d", 15, 15), pk("m", 15, 15),
    pk("q", 10, 10), cmd("prnt se"), ("hcpy", "m2"), cmd("send all abq")])

# qsur / qbod: surfaces from edges (1..4 keys) or from all lines, bodies from picked surfaces
SESSIONS["gui_qsur_qbod"] = dict(inputs=["src/lines.fbd"], args=["-b", "lines.fbd"], actions=GEO + [
    cmd("qsur"), pk("1", 5, 0), pk("2", 10, 5), pk("3", 5, 10), pk("4", 0, 5), pk("g", 5, 5),
    pk("l", 15, 0), pk("l", 20, 5), pk("l", 15, 10), pk("l", 10, 5), pk("g", 15, 5),
    pk("1", 5, 10), pk("2", 10, 15), pk("g", 5, 15),
    pk("1", 5, 10), pk("1", 10, 15), pk("2", 5, 20), pk("3", 0, 15), pk("g", 5, 15), pk("u", 5, 15),
    pk("q", 10, 10), cmd("prnt se all"), cmd("plus sa all"), ("hcpy", "s1"),
    cmd("seta bot s all"), cmd("swep bot top tra 0 0 10 2"), cmd("del b all"), cmd("plus sa all"),
    cmd("qbod"), pk("a", 10, 10), ("keyat", "r", 200, 20), ("keyat", "r", 740, 580), pk("s", 10, 10),
    pk("g", 10, 10), pk("q", 10, 10), cmd("prnt se all"), cmd("send all fbd"), ("hcpy", "s2")])

# qspl / qint / qfil / qseq / qshp / qali / qcnt: line splitting and joining, shapes, view alignment
SESSIONS["gui_qline_ops"] = dict(PLATE, actions=[
    cmd("pnt X1 2 4 0"), cmd("pnt X2 8 4 0"), cmd("line LX X1 X2 4"),
    cmd("pnt Y1 12 6 0"), cmd("pnt Y2 12 9 0"), cmd("line LY Y1 Y2 4")] + GEO + [
    cmd("qspl"), pk("s", 5, 20), pk("s", 20, 15), pk("q", 10, 10), cmd("prnt se all"),
    cmd("qint"), pk("l", 5, 4), pk("l", 12, 7.5), pk("q", 10, 10), cmd("prnt l LX"), cmd("prnt l LY"),
    cmd("qfil 1.5"), pk("l", 7, 4), pk("l", 12, 7), pk("q", 10, 10), cmd("prnt se all"),
    cmd("qseq"), pk("l", 5, 0), pk("l", 15, 0), pk("g", 10, 0), pk("q", 10, 10), cmd("prnt se all"),
    cmd("qseq"), pk("4", 0, 5), pk("g", 0, 5), pk("q", 10, 10),
    cmd("qshp"), pk("p", 0, 0), pk("p", 20, 0), pk("p", 0, 20), pk("g", 0, 20), pk("h", 0, 0),
    pk("s", 15, 15), pk("c", 15, 15), pk("q", 10, 10), cmd("prnt se all"), cmd("prnt se all"),
    cmd("plus sh all"), ("hcpy", "o0"), cmd("qcnt"), pk("p", 20, 20), ("hcpy", "o1"),
    cmd("qali"), pk("p", 0, 0), pk("p", 20, 0), pk("p", 20, 20), pk("q", 10, 10), ("hcpy", "o2"),
    cmd("send all fbd")])

# qadd / qrem / qenq / qdel on geometry: single and area picks of points, lines, surfaces
SESSIONS["gui_qsets_geo"] = dict(PLATE, actions=GEO + [
    cmd("qadd g1"), pk("p", 0, 0), pk("l", 5, 0), pk("s", 15, 15), pk("a", 10, 10),
    ("keyat", "r", 400, 230), ("keyat", "r", 520, 350), pk("p", 10, 10), pk("i", 10, 10), pk("c", 10, 5),
    pk("u", 10, 5), pk("q", 10, 10), cmd("prnt se g1"),
    cmd("qrem g1"), pk("p", 0, 0), pk("s", 15, 15), pk("q", 10, 10), cmd("prnt se g1"),
    cmd("qenq"), pk("p", 20, 20), pk("l", 20, 15), pk("s", 5, 5), pk("q", 10, 10),
    cmd("qdel"), pk("s", 5, 15), pk("l", 0, 15), pk("a", 10, 10), ("keyat", "r", 600, 450),
    ("keyat", "r", 740, 580), pk("p", 20, 0), pk("q", 10, 10), cmd("prnt se"), cmd("prnt se all"), ("hcpy", "q1")])

AX = [240, 450]  # x of the Animate menu levels
BIG = [("keyat", "r", 180, 15), ("keyat", "r", 770, 600)]  # pick area covering the drawing area

# Animate menu: tune value, steps and time per period, real displacements, static edges, start,
# frame stepping with the mouse in the menu area, dataset sequence chosen in the Datasets menu.
# Mid-animation hardcopies are omitted because paused animation phase depends on wall-clock load;
# menu checkpoints, terminal outputs and the final stopped hardcopy/screenshot are deterministic.
SESSIONS["gui_animate_menu"] = dict(BLK, actions=[cmd("ds 1 e 4")] + [
    menu("Animate", "Tune-Value", m, xs=AX) for m in (1, 2, 3, 4, 5, 6, 0, 3)] + [
    menu("Animate", "Steps per Period", m, xs=AX) for m in (0, 1, 3, 4, 5, 2)] + [
    menu("Animate", "Time per Period", m, xs=AX) for m in (0, 1, 2, 3, 4, 5)] + [
    menu("Animate", "Toggle Static Model Edges"), menu("Animate", "Toggle Static Element Edges"),
    menu("Animate", "Start"), ("click", 2, *W0), ("click", 3, *W0), ("click", 3, *W0),
    menu("Animate", "Toggle Real Displacements"), ("click", 3, *W0), ("click", 2, *W0),
    ("click", 2, *W0), menu("Animate", "Toggle Real Displacements"),
    menu("Animate", "Toggle Static Model Edges"), menu("Animate", "Toggle Static Element Edges"),
    menu("Animate", "Toggle Dataset Sequence"), menu("Datasets", 1, 0, xs=DSX), menu("Datasets", 2, 0, xs=DSX),
    menu("Datasets", 4, 0, xs=DSX), menu("Datasets", 0, 3, xs=DSX), ("click", 2, *W0), ("click", 3, *W0),
    menu("Animate", "Toggle Dataset Sequence"),
    ("cmdw0", "ds 2 e 7"), ("hcpyw0", "a4")])

# Toggle CommandLine: commands typed into the graphics window, in-progress editing/backspacing
# shots before Return, history and cursor keys, PAGE_UP/PAGE_DOWN stepping through sets and datasets
SESSIONS["gui_commandline"] = dict(BLK, actions=[
    menu("Toggle CommandLine"), cmd("ds 2 e 7"), cmd("rot x"), ("hcpy", "k1"),
    ("move", 450, 300), ("type", "rot y"), ("key", "Return"), ("key", "Up Up Up"), ("key", "Return"),
    ("type", "ds 5 e 17"), ("shot",), ("key", "Left BackSpace"), ("shot",), ("key", "Right Right"), ("key", "Return"),
    ("key", "Up Down Up"), ("key", "Return"), ("hcpy", "k2"),
    menu("Toggle CommandLine"), ("move", 450, 300), ("key", "Up Up"), ("key", "BackSpace"), ("type", "4"),
    ("key", "Return"), ("hcpy", "k3"),
    cmd("seta s1 e 1 2 3 4 5 6 7 8"), cmd("seta s2 e 9 10 11 12 13 14 15 16"),
    cmd("seta s3 e 17 18 19 20 21 22 23 24"), cmd("ds 2 e 7"), cmd("plot e s1"),
    ("key", "Next"), ("key", "Next"), ("hcpy", "k4"), ("key", "Prior"), cmd("ds 8 e 7"),
    ("key", "Next"), ("key", "Next"), ("key", "Prior"), cmd("prnt se"), ("hcpy", "k5"),
    cmd("view cl"), cmd("ds 5 e 1"), ("hcpy", "k6"), cmd("view cl off")])

# User menu built from `menu` and `subm` lines in $HOME/.cgx
SESSIONS["gui_user_menu"] = {
    "inputs": ["src/block.frd", "src/.cgx"], "args": ["block.frd"],
    "actions": [menu("Orientation", 0, user=True), menu("User", 0, user=True, xs=[220, 305]), ("hcpy", "u1"),
                menu("User", 1, user=True, xs=[220, 305]), ("hcpy", "u2"),
                menu("User", 2, 0, user=True, xs=[220, 305]), ("hcpy", "u3"),
                menu("User", 2, 1, user=True, xs=[220, 305]), ("hcpy", "u4"), cmd("prnt se")]}

# interactive post-processing commands on result nodes, elements, faces and texts
SESSIONS["gui_qpost"] = dict(BLK, actions=[cmd("asgn graph off"), cmd("ds 2 e 7")] + [cmd(c) for c in TOP] + [
    cmd("qenq"), pk("n", 20, 20), pk("e", 17.5, 17.5), pk("f", 2.5, 2.5), pk("a", 10, 10),
    ("keyat", "r", 300, 200), ("keyat", "r", 500, 400), pk("n", 10, 10), pk("e", 10, 10), pk("i", 10, 10),
    pk("m", 10, 10), pk("h", 10, 10), pk("l", 10, 10), pk("u", 10, 10), pk("t", 10, 10), pk("q", 10, 10),
    pk("q", 10, 10), ("hcpy", "p1"),
    cmd("qadd top t25"), pk("f", 2.5, 2.5), pk("q", 10, 10), cmd("prnt se top"),
    cmd("qadd s2"), pk("a", 10, 10), ("keyat", "r", 300, 200), ("keyat", "r", 600, 500), pk("n", 10, 10),
    pk("e", 10, 10), pk("i", 10, 10), pk("n", 0, 0), pk("w", 0, 0), pk("w", 20, 20), pk("u", 0, 0),
    pk("q", 10, 10), cmd("prnt se s2"),
    cmd("qrem s2"), pk("n", 10, 10), pk("e", 12.5, 12.5), pk("q", 10, 10), cmd("prnt se s2"),
    cmd("qtxt"), pk("g", 20, 20), pk("g", 0, 20), pk("g", 10, 0), pk("a", 10, 10)] + BIG + [
    pk("v", 10, 10), pk("f", 10, 10), pk("f", 10, 10), pk("n", 10, 10), pk("v", 10, 10), ("hcpy", "p2"),
    pk("i", 10, 10), pk("p", 20, 20), pk("m", 15, 15), pk("b", 15, 15), pk("a", 10, 10)] + BIG + [
    pk("d", 10, 10), pk("q", 10, 10), cmd("plus nt all"), ("hcpy", "p3"),
    cmd("qdis"), pk("n", 0, 0), pk("n", 20, 20), pk("n", 20, 0), pk("c", 0, 0), pk("m", 0, 0),
    pk("m", 20, 0), pk("m", 0, 20), pk("n", 10, 10), pk("f", 5, 5), pk("n", 15, 15), pk("q", 10, 10),
    cmd("qcnt"), pk("n", 10, 10), pk("q", 10, 10), ("hcpy", "p4"),
    cmd("qseq sq1"), pk("n", 0, 0), pk("n", 10, 10), pk("n", 20, 20), pk("q", 10, 10), cmd("prnt sq"),
    cmd("graph sq1 l"),
    cmd("qcut"), pk("x", 10, 10), pk("u", 10, 10), pk("s", 10, 10), pk("y", 5, 5),
    pk("s", 10, 10), pk("x", 15, 15), pk("q", 10, 10), cmd("prnt se -qcut"), ("hcpy", "p6"),
    cmd("ds 1 e 4"), cmd("qcut"), pk("n", 15, 15), pk("v", 15, 15), cmd("prnt se -qcut"),
    cmd("qcut"), pk("u", 10, 10), pk("q", 10, 10), ("hcpy", "p7")])

# moving nodes and sets: qnod, qmov
SESSIONS["gui_qnod_qmov"] = dict(BLK, actions=[cmd("ds 2 e 7")] + [cmd(c) for c in TOP] + [
    cmd("qnod"), pk("p", 20, 20), pk("m", 19, 18), pk("p", 0, 0), pk("m", 1, 1), pk("u", 1, 1), pk("q", 10, 10),
    cmd("prnt n 75"), cmd("prnt n 51"), ("hcpy", "n1"),
    cmd("seta mv n 70-75"), cmd("qmov mv"), pk("n", 20, 15), pk("m", 18, 14), pk("u", 10, 10),
    pk("n", 20, 15), pk("n", 15, 15), pk("q", 10, 10), cmd("prnt n 70"), cmd("prnt n 75"),
    cmd("send all abq"), ("hcpy", "n2")])

# shell mesh: Flip shell elements, Illuminate Backface, qflp, elements built with qmsh
SHELL = [cmd("elty all qu8"), cmd("mesh all", 3), cmd("plot e all"), cmd("plus sa all")]
SESSIONS["gui_shell_flip"] = dict(PLATE, actions=GEO + SHELL + [
    menu("Viewing", "Flip shell elements", ds=False), ("hcpy", "f1"),
    menu("Viewing", "Toggle Illuminate Backface", ds=False), ("hcpy", "f2"),
    menu("Viewing", "Toggle Illuminate Backface", ds=False), menu("Viewing", "Flip shell elements", ds=False),
    cmd("qflp"), pk("e", 2.5, 2.5), pk("e", 7.5, 2.5), pk("s", 15, 15),
    pk("a", 10, 10), pk("s", 5, 15), pk("i", 10, 10), pk("w", 0, 0), pk("w", 5, 5), pk("q", 10, 10), ("hcpy", "f5"),
    cmd("qmsh"), pk("n", 0, 0), pk("n", 5, 0), pk("n", 5, 5), pk("n", 0, 5), pk("f", 2.5, 2.5),
    pk("q", 10, 10), cmd("prnt se"), cmd("send all abq")])


# qmsh on surfaces: split a surface by a crossing line, combine two surfaces, refine and switch
# the mesh type of a surface picked through one of its elements
SESSIONS["gui_qmsh_surf"] = dict(PLATE, actions=[cmd("line LS P01 P12 4")] + GEO + [
    cmd("elty all qu4"), cmd("mesh all", 3), cmd("plot e all"), cmd("plus la all"), cmd("plus sa all"),
    ("hcpy", "w1"),
    cmd("qmsh"), pk("l", 5, 15), pk("s", 2, 18), pk("b", 2, 18), pk("q", 10, 10), cmd("prnt se all"),
    cmd("qmsh"), pk("l", 10, 5), pk("c", 10, 5), pk("q", 10, 10), cmd("prnt se all"),
    cmd("qmsh"), pk("e", 17, 17), pk("h", 17, 17), pk("e", 17, 3), pk("t", 17, 3), pk("x", 17, 17),
    pk("q", 10, 10), cmd("plot e all"), ("hcpy", "w2"), cmd("prnt se all"), cmd("send all fbd")])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session"); ap.add_argument("out", type=Path, nargs="?")
    ap.add_argument("--cgx", default="cgx"); ap.add_argument("--display", default=":12")
    ap.add_argument("--runs", type=int, default=2)
    a = ap.parse_args()
    if a.session == "list":
        print("\n".join(SESSIONS)); return
    names = list(SESSIONS) if a.session == "all" else a.session.split(",")
    res = {}
    for n in names:
        for r in range(1, a.runs + 1):
            res[f"{n}/r{r}"] = run(n, a.out / n / f"r{r}", a.cgx, a.display)
            print(n, r, res[f"{n}/r{r}"], flush=True)
    print(json.dumps(res))


if __name__ == "__main__":
    main()

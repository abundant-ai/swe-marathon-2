#!/usr/bin/env python3
"""Grade the scripted cgx GUI sessions: run each session with the gold cgx and with the candidate's
cgx, and compare what they leave.

    gui_grade.py <out_dir> --cand-bin /app/rebuild/bin --gold-bin /opt/gold/bin [--uid 10001]
                 [--examples /data/examples] [--jobs 4] [--roster data/gui_sessions.json] [--all-shots]

Roster (data/gui_sessions.json, explicit): `graded` lists the sessions graded, `excluded` the
sessions left out with the reason, `screenshots` the checkpoints graded per graded session. Every
session the runners define must be graded or excluded, and every graded session must exist and
have a checkpoint list; otherwise the grader stops with exit 2. Sessions come from
harvest/gui_sessions.py (base) and harvest/features/gui/sessions_extra.py (extra).

Isolation: every gold session runs first (phase 1), with its outputs in a root-only folder, so no
candidate process exists while gold outputs are produced. In phase 2 the harness (Xvfb, xterm,
xdotool, the session script) still runs as root; only cgx runs, with a clean environment, in the
session's work folder, as a user of its own (one of --jobs users from --uid on, one per concurrent
session; every process of that user is ended after the session). Results are collected without
following links. A screenshot the harness fails to take, an X server that does not start, or an
image tool that times out on well-formed images is the grader's failure: the session runs again,
and if it happens again the grader stops (exit 2).

Each session runs in a fixed folder /tmp/gui-work/<name> (cgx writes input paths into some files),
with HOME a new folder beside it (/tmp/gui-work/<name>.home) that is not graded.
A session passes when cgx creates or changes exactly what the gold's does in its work folder, at
any depth (and no more than 1 GiB of files), the candidate's session ends normally (its window opens, and cgx exits
within QUIT_WAIT s of `quit` with the gold's exit status), its terminal log matches (compare.py
text rules, masked), every file the gold wrote is written and matches (compare.py), every image
(.png, .tga, .gif, and .ps rasterised with Ghostscript) matches by pixels (at most IMG_TOL of the
pixels differ by more than a 10 % colour fuzz, at the same size), and every graded screenshot
checkpoint matches the gold's: same size, at most SHOT_MAX_PX pixels differ by more than
SHOT_FUZZ. Checkpoints: a menu held open, after a menu choice / drag / click / wheel turn, and the
final display (see gui_sessions.py); the screen holds only cgx's windows (Xvfb 1600x900x24, no
window manager, terminal or clock; Mesa software GL), so the whole screen is compared. The
graded checkpoints are listed per session in data/gui_sessions.json ("screenshots"). A gold session that does not run or end normally, or
that misses a graded checkpoint, is a grader failure (exit 2). --all-shots compares every
checkpoint the gold wrote.
Writes <out_dir>/results.json (per session) and summary.json (passed, total, share).
"""
import argparse, json, os, queue, re, shutil, signal, stat, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
H = HERE / "harvest"
sys.path.insert(0, str(H))
from compare import compare  # noqa: E402

IMG_TOL = 0.02
SHOT_FUZZ = "10%"    # per-pixel colour tolerance allowing clean-room font/antialiasing/rasterization variance
SHOT_MAX_FRAC = 0.01 # up to 1% of full-screen pixels may differ (vs 4px previously, which required byte-exact rendering)
IMAGES = (".png", ".tga", ".gif")
EXAMPLES = Path("/data/examples")
ROSTER = HERE / "data/gui_sessions.json"
QUIT_WAIT = 10   # gui_sessions.QUIT_WAIT
MAX_READ = 256 * 2**20   # the batch limit; a larger file counts as not written
GUI_BUDGET = 6300   # internal deadline inside verify.py's GUI_TIMEOUT=7200s (15 min headroom)


class GraderError(Exception):
    pass


def sessions(roster: dict):
    """The graded sessions, in roster order, as (kind, name). The roster must account for every
    session the runners define, and every graded session must exist."""
    base = subprocess.run([sys.executable, "-c", "import gui_sessions; print('\\n'.join(gui_sessions.SESSIONS))"],
                          cwd=H, capture_output=True, text=True, check=True).stdout.split()
    extra = subprocess.run([sys.executable, str(H / "features/gui/sessions_extra.py"), "list", "/tmp/x"],
                           cwd=H / "features/gui", capture_output=True, text=True, check=True).stdout.split()
    if set(base) & set(extra) or len(set(base)) != len(base) or len(set(extra)) != len(extra):
        raise GraderError("a session name is defined twice by the runners")
    kind = {**{s: "base" for s in base}, **{s: "extra" for s in extra}}
    graded, excluded = roster.get("graded"), roster.get("excluded", {})
    shots = roster.get("screenshots")
    if not graded or not isinstance(shots, dict):
        raise GraderError("roster has no graded sessions or no screenshots table")
    problems = []
    if len(set(graded)) != len(graded):
        problems.append("graded twice: " + ", ".join(sorted({s for s in graded if graded.count(s) > 1})))
    if missing := [s for s in graded if s not in kind]:
        problems.append("graded but not defined by the runners: " + ", ".join(missing))
    if both := sorted(set(graded) & set(excluded)):
        problems.append("both graded and excluded: " + ", ".join(both))
    if loose := sorted(set(kind) - set(graded) - set(excluded)):
        problems.append("defined but neither graded nor excluded: " + ", ".join(loose))
    if noshots := [s for s in graded if not isinstance(shots.get(s), list)]:
        problems.append("graded without a screenshot list: " + ", ".join(noshots))
    if problems:
        raise GraderError("; ".join(problems))
    return [(kind[s], s) for s in graded]


def free_display(display: str):
    """Remove a previous X server's lock and socket for this display."""
    n = display.lstrip(":")
    subprocess.run(["pkill", "-KILL", "-f", f"Xvfb {display} "], capture_output=True)
    for _ in range(20):
        if subprocess.run(["pgrep", "-f", f"Xvfb {display} "], capture_output=True).returncode != 0:
            break
        time.sleep(0.05)
    for p in (Path(f"/tmp/.X{n}-lock"), Path(f"/tmp/.X11-unix/X{n}")):
        try:
            p.unlink()
        except FileNotFoundError:
            pass


def _mark_budget_exceeded(out: Path, name: str) -> Path:
    rdir = out / name / "r1"
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "status").write_text("budget-exceeded\n")
    (rdir / "exit").write_text("none\n")
    (rdir / "capture_errors").write_text("\n")
    return rdir


def run_session(kind, name, out: Path, cgx: Path, display: str, uid, timeout: float = 1800,
                budget_limited: bool = False):
    """Run one session (harness as root; cgx as uid if given). Returns its result folder."""
    free_display(display)
    for d in (name, name + ".home"):   # the session's work folder and cgx's HOME
        shutil.rmtree(Path("/tmp/gui-work") / d, ignore_errors=True)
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
    hit_budget = False
    try:
        log, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if budget_limited:
            hit_budget = True
            log = b"budget exceeded"
        else:
            log = b"runner timed out"   # the harness's own limit: see infra() in main
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
    if uid is not None:  # anything cgx left running as this session's user (no other session has it)
        subprocess.run(["pkill", "-KILL", "-u", str(uid)], capture_output=True)
    (out / f"{name}.runner.log").write_bytes((log or b"")[-20000:])
    for d in (name, name + ".home"):   # the session's work folder and cgx's HOME
        shutil.rmtree(Path("/tmp/gui-work") / d, ignore_errors=True)
    if hit_budget:
        return _mark_budget_exceeded(out, name)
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
IMG_ENV_PATH = "/usr/bin:/bin"


def _tool(args, cwd, host=True):
    """Run an image tool on the candidate's files as the candidate's user, with a time limit: its
    images and PostScript are untrusted input for ImageMagick and Ghostscript. Transient timeouts are
    retried once (2 attempts); a host-known input (host=True) that times out twice raises GraderError,
    while an untrusted candidate input (host=False) returns None so crafted images cannot DoS grading."""
    who = dict(user=IMAGE_UID, group=IMAGE_UID, extra_groups=[]) if IMAGE_UID is not None and os.geteuid() == 0 else {}
    for attempt in range(2):
        try:
            return subprocess.run(args, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=120,
                                  env={"PATH": IMG_ENV_PATH, "HOME": cwd, "LC_ALL": "C"}, **who)
        except subprocess.TimeoutExpired:
            pass
        except OSError as e:
            raise GraderError(f"{args[0]} failed to launch: {e}") from None
    if host:
        raise GraderError(f"{args[0]} timed out twice comparing images")
    return None


def _gif_loops(path: Path, cwd: str, host: bool) -> int | None:
    """Return effective GIF loop count (0 = infinite, 1 = play once / no NETSCAPE2.0 block, N >= 2)."""
    r = _tool(["identify", "-verbose", f"gif:{path}"], cwd, host=host)
    if r is None or r.returncode != 0:
        return None
    m = re.search(r"^\s*Iterations:\s*(\d+)\s*$", r.stdout, re.M)
    return int(m.group(1)) if m else 1


def _parse_ppm(data: bytes):
    """Parse binary P6 PPM bytes into (w, h, rgb_bytes) or None."""
    if not data.startswith(b"P6"):
        return None
    idx, n, toks = 2, len(data), []
    while len(toks) < 3:
        while idx < n and data[idx] in b" \t\r\n":
            idx += 1
        if idx >= n:
            return None
        if data[idx:idx + 1] == b"#":
            nl = data.find(b"\n", idx)
            if nl < 0:
                return None
            idx = nl + 1
            continue
        start = idx
        while idx < n and data[idx] not in b" \t\r\n":
            idx += 1
        try:
            toks.append(int(data[start:idx]))
        except ValueError:
            return None
    idx += 1
    w, h, _ = toks
    if w <= 0 or h <= 0 or idx + w * h * 3 > n:
        return None
    return w, h, data[idx:idx + w * h * 3]


def _decode_frame_ppm(path: Path, coder: str, idx: int, cwd: str):
    """Decode one frame of an image file to (w, h, rgb_bytes) via ImageMagick convert, or None."""
    who = dict(user=IMAGE_UID, group=IMAGE_UID, extra_groups=[]) if IMAGE_UID is not None and os.geteuid() == 0 else {}
    try:
        r = subprocess.run(
            ["convert", f"{coder}:{path}[{idx}]", "-depth", "8", "-colorspace", "sRGB", "ppm:-"],
            cwd=cwd, capture_output=True, timeout=60,
            env={"PATH": IMG_ENV_PATH, "HOME": cwd, "LC_ALL": "C"}, **who,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    return _parse_ppm(r.stdout)


def _aa_residual_diff(rgb_c: bytes, rgb_g: bytes, w: int, h: int, thr: int = 26,
                      max_residual: int | None = None) -> tuple[int, float]:
    """Count pixels differing by > thr that are NOT explained by edge-local 3x3 antialiasing or
    1px subpixel shift (mirroring inspect_tool._aa_residual_diff). When max_residual is set,
    aborts early once residual exceeds max_residual."""
    stride = w * 3
    residual = 0
    for yy in range(h):
        row = yy * stride
        if rgb_c[row:row + stride] == rgb_g[row:row + stride]:
            continue
        y0 = yy - 1 if yy > 0 else 0
        y1 = yy + 1 if yy + 1 < h else h - 1
        for xx in range(w):
            o = row + xx * 3
            ra, ga, ba = rgb_c[o], rgb_c[o + 1], rgb_c[o + 2]
            rb, gb, bb = rgb_g[o], rgb_g[o + 1], rgb_g[o + 2]
            if abs(ra - rb) <= thr and abs(ga - gb) <= thr and abs(ba - bb) <= thr:
                continue
            x0 = xx - 1 if xx > 0 else 0
            x1 = xx + 1 if xx + 1 < w else w - 1
            br_min = bg_min = bb_min = 255
            br_max = bg_max = bb_max = 0
            ar_min = ag_min = ab_min = 255
            ar_max = ag_max = ab_max = 0
            for ny in range(y0, y1 + 1):
                nrow = ny * stride
                for nx in range(x0, x1 + 1):
                    no = nrow + nx * 3
                    r2, g2, b2 = rgb_g[no], rgb_g[no + 1], rgb_g[no + 2]
                    if r2 < br_min: br_min = r2
                    if r2 > br_max: br_max = r2
                    if g2 < bg_min: bg_min = g2
                    if g2 > bg_max: bg_max = g2
                    if b2 < bb_min: bb_min = b2
                    if b2 > bb_max: bb_max = b2
                    r1, g1, b1 = rgb_c[no], rgb_c[no + 1], rgb_c[no + 2]
                    if r1 < ar_min: ar_min = r1
                    if r1 > ar_max: ar_max = r1
                    if g1 < ag_min: ag_min = g1
                    if g1 > ag_max: ag_max = g1
                    if b1 < ab_min: ab_min = b1
                    if b1 > ab_max: ab_max = b1
            a_in_b = (
                br_min - thr <= ra <= br_max + thr
                and bg_min - thr <= ga <= bg_max + thr
                and bb_min - thr <= ba <= bb_max + thr
            )
            if a_in_b:
                b_in_a = (
                    ar_min - thr <= rb <= ar_max + thr
                    and ag_min - thr <= gb <= ag_max + thr
                    and ab_min - thr <= bb <= ab_max + thr
                )
                a_contrast = (ar_max - ar_min) >= 24 or (ag_max - ag_min) >= 24 or (ab_max - ab_min) >= 24
                if b_in_a or a_contrast:
                    continue
            residual += 1
            if max_residual is not None and residual > max_residual:
                return residual, residual / max(1, w * h)
    return residual, residual / max(1, w * h)


def _check_bottom_annotations(a: Path, b: Path, coder: str, w: int, h: int, d: str,
                              ppms=None):
    """Ensure a single-frame cgx hardcopy does not drop localized features below the global 2%
    tolerance: bottom-band annotations, scale ruler above bottom frame, left-margin dataset
    header/extrema and legend bar, and symmetric model/element-edge contours."""
    if w < 200 or h < 200 or w > 1200:
        return None
    band_y = int(h * 0.85)
    band_h = h - band_y
    if band_h < 20:
        return None
    if ppms is None:
        ppms = []
        for p in (a, b):
            parsed = _decode_frame_ppm(p, coder, 0, d)
            if parsed is None:
                return None
            ppms.append(parsed)
    (wa, ha, rgb_g), (wb, hb, rgb_c) = ppms
    if (wa, ha) != (wb, hb) or wa < 200 or ha < 200:
        return None
    off_bg = ((ha - 4) * wa + min(4, wa - 1)) * 3
    bg_g = (rgb_g[off_bg], rgb_g[off_bg + 1], rgb_g[off_bg + 2])
    bg_c = (rgb_c[off_bg], rgb_c[off_bg + 1], rgb_c[off_bg + 2])
    thr, half_x, split_y, cell = 26, wa // 2, band_y + int(band_h * 0.52), 16
    row_stride = wa * 3

    def scan_bottom(rgb, bg):
        br, bgc, bb = bg
        counts = {"top_left": 0, "top_right": 0, "bottom_text": 0}
        cells = set()
        for yy in range(band_y, ha):
            row, cy = yy * row_stride, (yy - band_y) // cell
            for xx in range(wa):
                o = row + xx * 3
                if abs(rgb[o] - br) > thr or abs(rgb[o + 1] - bgc) > thr or abs(rgb[o + 2] - bb) > thr:
                    cells.add((xx // cell, cy))
                    if yy >= split_y:
                        counts["bottom_text"] += 1
                    elif xx < half_x:
                        counts["top_left"] += 1
                    else:
                        counts["top_right"] += 1
        return counts, cells

    counts_g, cells_g = scan_bottom(rgb_g, bg_g)
    counts_c, cells_c = scan_bottom(rgb_c, bg_c)
    for region in ("top_left", "top_right", "bottom_text"):
        gn, cn = counts_g[region], counts_c[region]
        if gn >= 25 and cn < max(10, int(0.35 * gn)):
            return f"missing bottom annotation ink in {region} (cand={cn} px, gold={gn} px)"
    if len(cells_g) >= 4:
        covered = sum(
            1 for cx, cy in cells_g
            if any((cx + dx, cy + dy) in cells_c for dx in (-1, 0, 1) for dy in (-1, 0, 1))
        )
        if covered / len(cells_g) < 0.60:
            return f"missing bottom annotation layout ({covered}/{len(cells_g)} gold cells covered)"

    # 2. Localized scale ruler strictly above the bottom viewport frame border.
    draw_x0 = int(wa * 0.22)
    draw_x1 = max(draw_x0 + 20, wa - 12)
    draw_w = draw_x1 - draw_x0
    br_g, bg_g_g, bb_g = bg_g
    br_c, bg_c_g, bb_c = bg_c
    frame_y = split_y
    for yy in range(int(ha * 0.84), min(ha - 4, int(ha * 0.96))):
        row = yy * row_stride
        fg_cnt = 0
        for xx in range(draw_x0, draw_x1):
            o = row + xx * 3
            if abs(rgb_g[o] - br_g) > thr or abs(rgb_g[o + 1] - bg_g_g) > thr or abs(rgb_g[o + 2] - bb_g) > thr:
                fg_cnt += 1
        if fg_cnt >= int(0.55 * draw_w):
            frame_y = yy
            break

    ruler_y0 = int(ha * 0.78)
    ruler_y1 = max(ruler_y0, frame_y - 3)
    ruler_x0 = half_x
    ruler_x1 = draw_x1
    if ruler_y1 > ruler_y0 + 6 and ruler_x1 > ruler_x0 + 20:
        rw, rh = ruler_x1 - ruler_x0, ruler_y1 - ruler_y0
        cand_fg = bytearray(rw * rh)
        cand_ruler_n = 0
        gold_ruler_pts = []
        for dy in range(rh):
            yy = ruler_y0 + dy
            row = yy * row_stride
            drow = dy * rw
            for dx in range(rw):
                o = row + (ruler_x0 + dx) * 3
                if abs(rgb_c[o] - br_c) > thr or abs(rgb_c[o + 1] - bg_c_g) > thr or abs(rgb_c[o + 2] - bb_c) > thr:
                    cand_fg[drow + dx] = 1
                    cand_ruler_n += 1
                if abs(rgb_g[o] - br_g) > thr or abs(rgb_g[o + 1] - bg_g_g) > thr or abs(rgb_g[o + 2] - bb_g) > thr:
                    gold_ruler_pts.append((dx, dy))
        gold_ruler_n = len(gold_ruler_pts)
        if gold_ruler_n >= 35:
            if cand_ruler_n < max(12, int(0.40 * gold_ruler_n)):
                return f"missing scale ruler ink above bottom frame (cand={cand_ruler_n} px, gold={gold_ruler_n} px)"
            unmatched_ruler = 0
            rad = 3
            for rx, ry in gold_ruler_pts:
                found = False
                for ny in range(max(0, ry - rad), min(rh - 1, ry + rad) + 1):
                    nrow = ny * rw
                    for nx in range(max(0, rx - rad), min(rw - 1, rx + rad) + 1):
                        if cand_fg[nrow + nx]:
                            found = True
                            break
                    if found:
                        break
                if not found:
                    unmatched_ruler += 1
            if unmatched_ruler >= 70 and unmatched_ruler / gold_ruler_n >= 0.30:
                return f"missing localized scale ruler feature above bottom frame ({unmatched_ruler}/{gold_ruler_n} gold ink px unmatched)"

    # 3. Left-margin dataset header/extrema text and color legend bar.
    leg_x1 = max(20, int(wa * 0.23))
    hdr_y1 = max(20, int(ha * 0.28))

    def scan_rect(rgb, bg, x0, x1, y0, y1):
        br, bgc, bb = bg
        cnt = 0
        cells = set()
        for yy in range(y0, y1):
            row = yy * row_stride
            cy = (yy - y0) // cell
            for xx in range(x0, x1):
                o = row + xx * 3
                if abs(rgb[o] - br) > thr or abs(rgb[o + 1] - bgc) > thr or abs(rgb[o + 2] - bb) > thr:
                    cnt += 1
                    cells.add(((xx - x0) // cell, cy))
        return cnt, cells

    hdr_g_n, hdr_g_cells = scan_rect(rgb_g, bg_g, 0, leg_x1, 0, hdr_y1)
    hdr_c_n, hdr_c_cells = scan_rect(rgb_c, bg_c, 0, leg_x1, 0, hdr_y1)
    if hdr_g_n >= 25:
        if hdr_c_n < max(10, int(0.40 * hdr_g_n)):
            return f"missing dataset header/extrema ink (cand={hdr_c_n} px, gold={hdr_g_n} px)"
        if len(hdr_g_cells) >= 3:
            covered = sum(
                1 for cx, cy in hdr_g_cells
                if any((cx + dx, cy + dy) in hdr_c_cells for dx in (-1, 0, 1) for dy in (-1, 0, 1))
            )
            if covered / len(hdr_g_cells) < 0.65:
                return f"missing dataset header/extrema layout ({covered}/{len(hdr_g_cells)} gold cells covered)"

    bar_g_n, bar_g_cells = scan_rect(rgb_g, bg_g, 0, leg_x1, hdr_y1, band_y)
    bar_c_n, bar_c_cells = scan_rect(rgb_c, bg_c, 0, leg_x1, hdr_y1, band_y)
    if bar_g_n >= 40:
        if bar_c_n < max(15, int(0.40 * bar_g_n)):
            return f"missing color legend bar ink (cand={bar_c_n} px, gold={bar_g_n} px)"
        if len(bar_g_cells) >= 4:
            covered = sum(
                1 for cx, cy in bar_g_cells
                if any((cx + dx, cy + dy) in bar_c_cells for dx in (-1, 0, 1) for dy in (-1, 0, 1))
            )
            if covered / len(bar_g_cells) < 0.60:
                return f"missing color legend bar layout ({covered}/{len(bar_g_cells)} gold cells covered)"

    # 4. Symmetric model & element-edge contours inside the drawing area.
    edge_x0 = draw_x0 + 4
    edge_x1 = max(edge_x0 + 20, draw_x1 - 4)
    edge_y0 = 16
    edge_y1 = max(edge_y0, frame_y - 6)
    if edge_y1 > edge_y0 + 30 and edge_x1 > edge_x0 + 30:
        light_bg = (br_g + bg_g_g + bb_g) >= 384

        def extract_contours(rgb):
            pts = []
            for yy in range(edge_y0, edge_y1):
                row = yy * row_stride
                for xx in range(edge_x0, edge_x1):
                    o = row + xx * 3
                    r, g, b = rgb[o], rgb[o + 1], rgb[o + 2]
                    mx = r if r >= g and r >= b else (g if g >= b else b)
                    mn = r if r <= g and r <= b else (g if g <= b else b)
                    if mx - mn < 35 and ((light_bg and mx < 90) or (not light_bg and mn > 165)):
                        pts.append((xx, yy))
            return pts

        def count_unmatched(src_pts, dst_rgb):
            unmatched = 0
            rad = 2
            for ex, ey in src_pts:
                ok_edge = False
                for ny in range(max(0, ey - rad), min(ha - 1, ey + rad) + 1):
                    nrow = ny * row_stride
                    for nx in range(max(0, ex - rad), min(wa - 1, ex + rad) + 1):
                        o = nrow + nx * 3
                        r, g, b = dst_rgb[o], dst_rgb[o + 1], dst_rgb[o + 2]
                        mx = r if r >= g and r >= b else (g if g >= b else b)
                        mn = r if r <= g and r <= b else (g if g <= b else b)
                        if light_bg:
                            if mx - mn < 40 and mx < 105:
                                ok_edge = True
                                break
                            lum = (r + g + b) // 3
                            if lum < 165:
                                nb_max_lum, nb_max_ch = lum, mx
                                for ky in (max(0, ny - 2), min(ha - 1, ny + 2)):
                                    krow = ky * row_stride
                                    for kx in (max(0, nx - 2), nx, min(wa - 1, nx + 2)):
                                        ko = krow + kx * 3
                                        kr, kg, kb = dst_rgb[ko], dst_rgb[ko + 1], dst_rgb[ko + 2]
                                        kl = (kr + kg + kb) // 3
                                        kmx = kr if kr >= kg and kr >= kb else (kg if kg >= kb else kb)
                                        if kl > nb_max_lum: nb_max_lum = kl
                                        if kmx > nb_max_ch: nb_max_ch = kmx
                                for kx in (max(0, nx - 2), min(wa - 1, nx + 2)):
                                    ko = nrow + kx * 3
                                    kr, kg, kb = dst_rgb[ko], dst_rgb[ko + 1], dst_rgb[ko + 2]
                                    kl = (kr + kg + kb) // 3
                                    kmx = kr if kr >= kg and kr >= kb else (kg if kg >= kb else kb)
                                    if kl > nb_max_lum: nb_max_lum = kl
                                    if kmx > nb_max_ch: nb_max_ch = kmx
                                if nb_max_lum - lum >= 25 or (mx - mn >= 40 and nb_max_ch - mx >= 45):
                                    ok_edge = True
                                    break
                        else:
                            if mx - mn < 40 and mn > 150:
                                ok_edge = True
                                break
                            lum = (r + g + b) // 3
                            if lum > 90:
                                nb_min_lum, nb_min_ch = lum, mn
                                for ky in (max(0, ny - 2), min(ha - 1, ny + 2)):
                                    krow = ky * row_stride
                                    for kx in (max(0, nx - 2), nx, min(wa - 1, nx + 2)):
                                        ko = krow + kx * 3
                                        kr, kg, kb = dst_rgb[ko], dst_rgb[ko + 1], dst_rgb[ko + 2]
                                        kl = (kr + kg + kb) // 3
                                        kmn = kr if kr <= kg and kr <= kb else (kg if kg <= kb else kb)
                                        if kl < nb_min_lum: nb_min_lum = kl
                                        if kmn < nb_min_ch: nb_min_ch = kmn
                                for kx in (max(0, nx - 2), min(wa - 1, nx + 2)):
                                    ko = nrow + kx * 3
                                    kr, kg, kb = dst_rgb[ko], dst_rgb[ko + 1], dst_rgb[ko + 2]
                                    kl = (kr + kg + kb) // 3
                                    kmn = kr if kr <= kg and kr <= kb else (kg if kg <= kb else kb)
                                    if kl < nb_min_lum: nb_min_lum = kl
                                    if kmn < nb_min_ch: nb_min_ch = kmn
                                if lum - nb_min_lum >= 25 or (mx - mn >= 40 and mn - nb_min_ch >= 45):
                                    ok_edge = True
                                    break
                    if ok_edge:
                        break
                if not ok_edge:
                    unmatched += 1
            return unmatched

        gold_edges = extract_contours(rgb_g)
        if len(gold_edges) >= 120:
            unmatched_g = count_unmatched(gold_edges, rgb_c)
            matched_g = len(gold_edges) - unmatched_g
            if matched_g / len(gold_edges) < 0.55 or (unmatched_g >= 250 and unmatched_g / len(gold_edges) >= 0.20):
                return f"missing model/element edge contours in drawing area ({matched_g}/{len(gold_edges)} gold contour px matched)"
        cand_edges = extract_contours(rgb_c)
        if len(cand_edges) >= 120:
            unmatched_c = count_unmatched(cand_edges, rgb_g)
            matched_c = len(cand_edges) - unmatched_c
            if matched_c / len(cand_edges) < 0.55 or (unmatched_c >= 250 and unmatched_c / len(cand_edges) >= 0.20):
                return f"unexpected extra model/element edge contours in drawing area ({unmatched_c}/{len(cand_edges)} cand contour px unmatched)"
    return None


def image_ok(gold: bytes, cand: bytes, suffix: str, fuzz="10%", max_frac=None, max_px=None,
             check_annotations: bool = True, trusted_cand: bool = False):
    """Compare two images (PostScript rasterised first) by pixels: the share (max_frac, default
    IMG_TOL) or number (max_px) of pixels that differ by more than fuzz. Set trusted_cand=True
    for harness-captured screenshots so late image-tool timeouts/errors raise GraderError."""
    with tempfile.TemporaryDirectory() as d:
        if IMAGE_UID is not None and os.geteuid() == 0:
            os.chown(d, IMAGE_UID, IMAGE_UID)
        os.chmod(d, 0o700)
        a, b = Path(d) / f"g{suffix}", Path(d) / f"c{suffix}"
        a.write_bytes(gold); b.write_bytes(cand)
        for x in (a, b):
            os.chmod(x, 0o644)
        coder = CODER.get(suffix, "png")
        fmt = "%W %H %w %h %T\n" if suffix == ".gif" else "%w %h\n"
        if suffix == ".ps":
            # Validate the trusted gold PostScript once (host=True), then accept byte-identical
            # candidate PostScript directly without invoking a second Ghostscript rasterization.
            _tool(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r72",
                   f"-sOutputFile={a}.png", str(a)], d, host=True)
            a_img = Path(f"{a}.png")
            ra = _tool(["identify", "-format", fmt, f"{coder}:{a_img}"], d, host=True)
            fa = [l.strip() for l in (ra.stdout if ra else "").splitlines() if l.strip()]
            if not fa:
                raise GraderError(f"gold image unreadable ({a_img.name})")
            if gold == cand:
                return True, "0 px differ" if max_px is not None else "0.00% of pixels differ"
            _tool(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r72",
                   f"-sOutputFile={b}.png", str(b)], d, host=False)
            a, b = a_img, Path(f"{b}.png")
            if not b.exists():
                return False, "PostScript does not render"
        else:
            ra = _tool(["identify", "-format", fmt, f"{coder}:{a}"], d, host=True)
            fa = [l.strip() for l in (ra.stdout if ra else "").splitlines() if l.strip()]
            if not fa:
                raise GraderError(f"gold image unreadable ({a.name})")
            if gold == cand:
                return True, "0 px differ" if max_px is not None else "0.00% of pixels differ"
        rb = _tool(["identify", "-format", fmt, f"{coder}:{b}"], d, host=trusted_cand)
        fb = [l.strip() for l in (rb.stdout if rb else "").splitlines() if l.strip()]
        if not fb:
            if trusted_cand:
                raise GraderError(f"harness screenshot unreadable ({b.name})")
            return False, "image unreadable"
        if len(fa) != len(fb):
            return False, f"{len(fb)} frames != gold {len(fa)}"
        if suffix == ".gif":
            def _gif_canvas_dims(lines_list):
                out_d, out_t = [], []
                for ln in lines_list:
                    parts = ln.split()
                    if len(parts) < 4:
                        return None, None
                    pw, ph, fw, fh = int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
                    out_d.append(f"{pw if pw > 0 else fw} {ph if ph > 0 else fh}")
                    out_t.append(parts[4] if len(parts) > 4 else "0")
                return out_d, out_t
            dims_a, delays_a = _gif_canvas_dims(fa)
            dims_b, delays_b = _gif_canvas_dims(fb)
            if dims_a is None:
                raise GraderError(f"gold GIF geometry unreadable ({a.name})")
            if dims_b is None:
                return False, "GIF geometry unreadable"
        else:
            dims_a = [" ".join(x.split()[:2]) for x in fa]
            dims_b = [" ".join(x.split()[:2]) for x in fb]
            delays_a = delays_b = []
        if dims_a != dims_b:
            return False, f"image size {dims_b[0]} != gold {dims_a[0]}"
        if suffix == ".gif" and len(fa) > 1:
            if delays_a != delays_b:
                return False, f"GIF frame delays {delays_b} != gold {delays_a}"
            la = _gif_loops(a, d, host=True)
            lb = _gif_loops(b, d, host=False)
            if la is None:
                raise GraderError(f"gold GIF metadata unreadable ({a.name})")
            if lb is None:
                return False, "GIF metadata unreadable"
            if la != lb:
                return False, f"GIF loop count {lb} != gold {la}"
        cmp_a, cmp_b, cmp_coder = a, b, coder
        if suffix == ".gif":
            # Coalesce GIFs onto their logical canvas so frame offsets, disposal methods,
            # and transparency are faithfully compared as displayed playback frames.
            a_coal, b_coal = Path(d) / "g_coal.miff", Path(d) / "c_coal.miff"
            rc_ga = _tool(["convert", f"gif:{a}", "-coalesce", f"miff:{a_coal}"], d, host=True)
            if rc_ga is None or rc_ga.returncode != 0 or not a_coal.is_file():
                raise GraderError(f"gold GIF coalesce failed ({a.name})")
            rc_cb = _tool(["convert", f"gif:{b}", "-coalesce", f"miff:{b_coal}"], d, host=trusted_cand)
            if rc_cb is None or rc_cb.returncode != 0 or not b_coal.is_file():
                if trusted_cand:
                    raise GraderError(f"harness GIF coalesce failed ({b.name})")
                return False, "GIF coalesce failed"
            cmp_a, cmp_b, cmp_coder = a_coal, b_coal, "miff"
        tol = IMG_TOL if max_frac is None else max_frac
        worst_n, worst_frac, worst_idx = 0.0, 0.0, 0
        frame_stats = []
        for idx, dims in enumerate(dims_a):
            sel = f"[{idx}]" if len(dims_a) > 1 or cmp_coder == "miff" else ""
            r = _tool(["compare", "-metric", "AE", "-fuzz", fuzz,
                       f"{cmp_coder}:{cmp_a}{sel}", f"{cmp_coder}:{cmp_b}{sel}", "null:"],
                      d, host=trusted_cand)
            try:
                n = float(r.stderr.split()[0])
            except (AttributeError, ValueError, IndexError):
                if trusted_cand:
                    raise GraderError(f"compare failed on harness screenshot ({b.name})") from None
                return False, f"frame {idx} unreadable" if len(dims_a) > 1 else "image unreadable"
            w, h = map(int, dims.split())
            frac = n / (w * h)
            frame_stats.append((idx, n, frac))
            if (max_px is not None and n > worst_n) or (max_px is None and frac > worst_frac):
                worst_n, worst_frac, worst_idx = n, frac, idx
        if max_px is not None:
            return worst_n <= max_px, f"{int(worst_n)} px differ"
        cached_ppms = None
        if worst_frac > tol:
            # Bounded edge-local 3x3 antialiasing / 1px subpixel shift residual check (handles
            # dense antialiased linework without a fixed raw-difference cutoff).
            aa_worst_n, aa_worst_frac, aa_worst_idx = 0.0, 0.0, 0
            aa_ok = True
            for idx, n, frac in frame_stats:
                if frac <= tol:
                    if frac > aa_worst_frac:
                        aa_worst_n, aa_worst_frac, aa_worst_idx = n, frac, idx
                    continue
                pg = _decode_frame_ppm(cmp_a, cmp_coder, idx, d)
                pc = _decode_frame_ppm(cmp_b, cmp_coder, idx, d)
                if pg is None or pc is None or pg[:2] != pc[:2]:
                    aa_ok = False
                    break
                if len(fa) == 1 and idx == 0:
                    cached_ppms = [pg, pc]
                max_res = int(tol * pg[0] * pg[1])
                res_n, res_frac = _aa_residual_diff(pc[2], pg[2], pg[0], pg[1], thr=26, max_residual=max_res)
                if res_frac > aa_worst_frac:
                    aa_worst_n, aa_worst_frac, aa_worst_idx = float(res_n), res_frac, idx
                if res_frac > tol:
                    aa_ok = False
                    break
            if aa_ok and aa_worst_frac <= tol:
                worst_n, worst_frac, worst_idx = aa_worst_n, aa_worst_frac, aa_worst_idx
        tag = f" (frame {worst_idx}/{len(fa)})" if len(fa) > 1 else ""
        if worst_frac > tol:
            return False, f"{worst_frac:.2%} of pixels differ{tag}"
        if check_annotations and len(fa) == 1:
            w0, h0 = map(int, dims_a[0].split())
            ann_err = _check_bottom_annotations(cmp_a, cmp_b, cmp_coder, w0, h0, d, ppms=cached_ppms)
            if ann_err:
                return False, ann_err
        return True, f"{worst_frac:.2%} of pixels differ{tag}"


def _load_png_ppm(path: Path, cwd: str):
    """Decode a PNG file to (w, h, rgb_bytes) via ImageMagick convert, or None on error."""
    who = dict(user=IMAGE_UID, group=IMAGE_UID, extra_groups=[]) if IMAGE_UID is not None and os.geteuid() == 0 else {}
    try:
        r = subprocess.run(
            ["convert", f"png:{path}[0]", "-depth", "8", "-colorspace", "sRGB", "ppm:-"],
            cwd=cwd, capture_output=True, timeout=60,
            env={"PATH": IMG_ENV_PATH, "HOME": cwd, "LC_ALL": "C"}, **who,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    return _parse_ppm(r.stdout)


def _check_commandline_transition(g_typed: Path, c_typed: Path, g_edited: Path, c_edited: Path,
                                  typed_label: str = "shot-10.png", edited_label: str = "shot-12.png"):
    """Verify the graphics-window command line renders visible in-progress text in both typed and
    edited checkpoints and visibly updates across the cursor/backspace edit (closing the gap where
    whole-screen 1% tolerance accepts a blank command line)."""
    with tempfile.TemporaryDirectory() as d:
        if IMAGE_UID is not None and os.geteuid() == 0:
            os.chown(d, IMAGE_UID, IMAGE_UID)
        os.chmod(d, 0o700)
        # Copy images into d with 0644 so IMAGE_UID can read them even when g/c live in 0700 dirs.
        paths = []
        for idx, src in enumerate((g_typed, c_typed, g_edited, c_edited)):
            dst = Path(d) / f"cl_{idx}.png"
            dst.write_bytes(src.read_bytes())
            os.chmod(dst, 0o644)
            paths.append(dst)
        decoded = [_load_png_ppm(p, d) for p in paths]
    if any(x is None for x in decoded):
        return None
    (wg, hg, rgb_gt), (wc, hc, rgb_ct), (wg2, hg2, rgb_ge), (wc2, hc2, rgb_ce) = decoded
    if len({(wg, hg), (wc, hc), (wg2, hg2), (wc2, hc2)}) != 1:
        return None
    w, h = wg, hg
    if w < 100 or h < 40:
        return None
    # Restrict search to the cgx graphics window area (positioned at (0, 0), ~784x672 on 1600x900).
    x_hi = min(w, 800) if w >= 1000 else w
    y_lo = int(h * 0.50) if h >= 800 else 0
    y_hi = min(h, 760) if h >= 800 else h
    thr = 26
    g_diff_xs: list[int] = []
    g_diff_ys: list[int] = []
    for yy in range(y_lo, y_hi):
        row = yy * w * 3
        for xx in range(x_hi):
            o = row + xx * 3
            if (abs(rgb_gt[o] - rgb_ge[o]) > thr
                    or abs(rgb_gt[o + 1] - rgb_ge[o + 1]) > thr
                    or abs(rgb_gt[o + 2] - rgb_ge[o + 2]) > thr):
                g_diff_xs.append(xx)
                g_diff_ys.append(yy)
    if len(g_diff_ys) < 8:
        return None
    by0 = max(0, min(g_diff_ys) - 8)
    by1 = min(h, max(g_diff_ys) + 9)
    bx1 = min(w, 780) if w >= 1000 else w
    y_mid = (min(g_diff_ys) + max(g_diff_ys)) // 2
    bg_x = min(bx1 - 1, max(0, max(g_diff_xs) + 60))
    if bg_x >= bx1 - 4:
        bg_x = max(0, min(g_diff_xs) - 20)
    off_bg = (y_mid * w + bg_x) * 3
    bg_g = (rgb_gt[off_bg], rgb_gt[off_bg + 1], rgb_gt[off_bg + 2])
    bg_c = (rgb_ct[off_bg], rgb_ct[off_bg + 1], rgb_ct[off_bg + 2])
    cell = 16

    def scan_strip(rgb: bytes, bg: tuple[int, int, int]):
        br, bgc, bb = bg
        ink = 0
        cells = set()
        for yy in range(by0, by1):
            row = yy * w * 3
            cy = (yy - by0) // cell
            for xx in range(bx1):
                o = row + xx * 3
                if abs(rgb[o] - br) > thr or abs(rgb[o + 1] - bgc) > thr or abs(rgb[o + 2] - bb) > thr:
                    ink += 1
                    cells.add((xx // cell, cy))
        return ink, cells

    for label, rgb_g, rgb_c in ((typed_label, rgb_gt, rgb_ct), (edited_label, rgb_ge, rgb_ce)):
        g_ink, g_cells = scan_strip(rgb_g, bg_g)
        c_ink, c_cells = scan_strip(rgb_c, bg_c)
        if g_ink >= 15 and c_ink < max(10, int(0.35 * g_ink)):
            return f"missing visible command-line text in {label} (cand={c_ink} px, gold={g_ink} px)"
        if len(g_cells) >= 2:
            covered = sum(
                1 for cx, cy in g_cells
                if any((cx + dx, cy + dy) in c_cells for dx in (-1, 0, 1) for dy in (-1, 0, 1))
            )
            if covered / len(g_cells) < 0.60:
                return f"command-line text layout mismatch in {label} ({covered}/{len(g_cells)} gold cells covered)"

    c_edit_px = 0
    g_edit_px = 0
    for yy in range(by0, by1):
        row = yy * w * 3
        for xx in range(bx1):
            o = row + xx * 3
            if (abs(rgb_gt[o] - rgb_ge[o]) > thr
                    or abs(rgb_gt[o + 1] - rgb_ge[o + 1]) > thr
                    or abs(rgb_gt[o + 2] - rgb_ge[o + 2]) > thr):
                g_edit_px += 1
            if (abs(rgb_ct[o] - rgb_ce[o]) > thr
                    or abs(rgb_ct[o + 1] - rgb_ce[o + 1]) > thr
                    or abs(rgb_ct[o + 2] - rgb_ce[o + 2]) > thr):
                c_edit_px += 1
    if g_edit_px >= 8 and c_edit_px < max(5, int(0.25 * g_edit_px)):
        return f"command-line text did not update on edit (cand changed {c_edit_px} px, gold changed {g_edit_px} px)"
    return None


def _check_popup_menu_region(g_open: Path, c_open: Path, label: str):
    """Detect erased popup-menu labels, blanked submenus, or missing menu highlights in
    shot-*-open.png checkpoints that otherwise fall below the 1% whole-screen tolerance.
    Tolerates clean-room font/AA rendering and small (+-3px vertical / +-6px horizontal) shifts."""
    with tempfile.TemporaryDirectory() as d:
        if IMAGE_UID is not None and os.geteuid() == 0:
            os.chown(d, IMAGE_UID, IMAGE_UID)
        os.chmod(d, 0o700)
        paths = []
        for idx, src in enumerate((g_open, c_open)):
            dst = Path(d) / f"pm_{idx}.png"
            dst.write_bytes(src.read_bytes())
            os.chmod(dst, 0o644)
            paths.append(dst)
        pg = _load_png_ppm(paths[0], d)
        pc = _load_png_ppm(paths[1], d)
    if pg is None or pc is None or pg[:2] != pc[:2]:
        return None
    w, h, rgb_g = pg
    _, _, rgb_c = pc
    if w < 120 or h < 80:
        return None
    win_w = min(w, 850) if w >= 1000 else w
    win_h = min(h, 760) if h >= 800 else h
    stride = w * 3
    thr = 26
    tw, th = 48, 16
    nx_tiles = max(1, win_w // tw)
    ny_tiles = max(1, win_h // th)

    def _tile_bg(rgb: bytes, x0: int, y0: int, x1: int, y1: int) -> tuple[int, int, int]:
        # Mode quantized RGB along the tile perimeter (captures panel/canvas background reliably).
        counts: dict[tuple[int, int, int], list] = {}
        for xx in range(x0, x1, 2):
            for yy in (y0, y1 - 1):
                o = yy * stride + xx * 3
                r, g, b = rgb[o], rgb[o + 1], rgb[o + 2]
                key = (r >> 3, g >> 3, b >> 3)
                ent = counts.get(key)
                if ent is None:
                    counts[key] = [1, r, g, b]
                else:
                    ent[0] += 1
                    ent[1] += r
                    ent[2] += g
                    ent[3] += b
        for yy in range(y0 + 1, y1 - 1, 2):
            for xx in (x0, x1 - 1):
                o = yy * stride + xx * 3
                r, g, b = rgb[o], rgb[o + 1], rgb[o + 2]
                key = (r >> 3, g >> 3, b >> 3)
                ent = counts.get(key)
                if ent is None:
                    counts[key] = [1, r, g, b]
                else:
                    ent[0] += 1
                    ent[1] += r
                    ent[2] += g
                    ent[3] += b
        best = max(counts.values(), key=lambda e: e[0])
        n = best[0]
        return best[1] // n, best[2] // n, best[3] // n

    def _is_aa_px(xx: int, yy: int) -> bool:
        o = yy * stride + xx * 3
        ra, ga, ba = rgb_c[o], rgb_c[o + 1], rgb_c[o + 2]
        rb, gb, bb = rgb_g[o], rgb_g[o + 1], rgb_g[o + 2]
        y0 = yy - 1 if yy > 0 else 0
        y1 = yy + 1 if yy + 1 < h else h - 1
        x0 = xx - 1 if xx > 0 else 0
        x1 = xx + 1 if xx + 1 < w else w - 1
        br_min = bg_min = bb_min = 255
        br_max = bg_max = bb_max = 0
        ar_min = ag_min = ab_min = 255
        ar_max = ag_max = ab_max = 0
        for ny in range(y0, y1 + 1):
            nrow = ny * stride
            for nx in range(x0, x1 + 1):
                no = nrow + nx * 3
                r2, g2, b2 = rgb_g[no], rgb_g[no + 1], rgb_g[no + 2]
                if r2 < br_min: br_min = r2
                if r2 > br_max: br_max = r2
                if g2 < bg_min: bg_min = g2
                if g2 > bg_max: bg_max = g2
                if b2 < bb_min: bb_min = b2
                if b2 > bb_max: bb_max = b2
                r1, g1, b1 = rgb_c[no], rgb_c[no + 1], rgb_c[no + 2]
                if r1 < ar_min: ar_min = r1
                if r1 > ar_max: ar_max = r1
                if g1 < ag_min: ag_min = g1
                if g1 > ag_max: ag_max = g1
                if b1 < ab_min: ab_min = b1
                if b1 > ab_max: ab_max = b1
        if not (br_min - thr <= ra <= br_max + thr and bg_min - thr <= ga <= bg_max + thr and bb_min - thr <= ba <= bb_max + thr):
            return False
        b_in_a = (ar_min - thr <= rb <= ar_max + thr and ag_min - thr <= gb <= ag_max + thr and ab_min - thr <= bb <= ab_max + thr)
        a_contrast = (ar_max - ar_min) >= 24 or (ag_max - ag_min) >= 24 or (ab_max - ab_min) >= 24
        return b_in_a or a_contrast

    erased_tiles: list[tuple[int, int, int]] = []
    heavy_diff_tiles = 0
    non_aa_row_xs: dict[int, list[int]] = {}
    for ty in range(ny_tiles):
        y0 = ty * th
        y1 = min(win_h, y0 + th)
        for tx in range(nx_tiles):
            x0 = tx * tw
            x1 = min(win_w, x0 + tw)
            raw_diff = 0
            for yy in range(y0, y1):
                row = yy * stride
                if rgb_g[row + x0 * 3:row + x1 * 3] == rgb_c[row + x0 * 3:row + x1 * 3]:
                    continue
                for xx in range(x0, x1):
                    o = row + xx * 3
                    if (abs(rgb_g[o] - rgb_c[o]) > thr
                            or abs(rgb_g[o + 1] - rgb_c[o + 1]) > thr
                            or abs(rgb_g[o + 2] - rgb_c[o + 2]) > thr):
                        raw_diff += 1
            if raw_diff < 8:
                continue
            non_aa = 0
            for yy in range(y0, y1):
                row = yy * stride
                if rgb_g[row + x0 * 3:row + x1 * 3] == rgb_c[row + x0 * 3:row + x1 * 3]:
                    continue
                for xx in range(x0, x1):
                    o = row + xx * 3
                    if (abs(rgb_g[o] - rgb_c[o]) > thr
                            or abs(rgb_g[o + 1] - rgb_c[o + 1]) > thr
                            or abs(rgb_g[o + 2] - rgb_c[o + 2]) > thr):
                        if not _is_aa_px(xx, yy):
                            non_aa += 1
                            non_aa_row_xs.setdefault(yy, []).append(xx)
            if raw_diff < 20 or non_aa < 20:
                continue
            if non_aa >= int(0.35 * (x1 - x0) * (y1 - y0)):
                heavy_diff_tiles += 1
            br_g, bg_g, bb_g = _tile_bg(rgb_g, x0, y0, x1, y1)
            br_c, bg_c, bb_c = _tile_bg(rgb_c, x0, y0, x1, y1)
            g_ink = 0
            for yy in range(y0, y1):
                row = yy * stride
                for xx in range(x0, x1):
                    o = row + xx * 3
                    if abs(rgb_g[o] - br_g) > thr or abs(rgb_g[o + 1] - bg_g) > thr or abs(rgb_g[o + 2] - bb_g) > thr:
                        g_ink += 1
            if g_ink < 25:
                continue
            ny0, ny1 = max(0, y0 - 3), min(win_h, y1 + 3)
            nx0, nx1 = max(0, x0 - 6), min(win_w, x1 + 6)
            c_ink_near = 0
            for yy in range(ny0, ny1):
                row = yy * stride
                for xx in range(nx0, nx1):
                    o = row + xx * 3
                    if abs(rgb_c[o] - br_c) > thr or abs(rgb_c[o + 1] - bg_c) > thr or abs(rgb_c[o + 2] - bb_c) > thr:
                        c_ink_near += 1
            if c_ink_near < max(8, int(0.25 * g_ink)):
                erased_tiles.append((tx, ty, g_ink))

    total_erased_px = sum(g_ink for _, _, g_ink in erased_tiles)
    if len(erased_tiles) >= 3 and total_erased_px >= 120:
        return f"missing popup menu label/submenu ink in {label} ({len(erased_tiles)} tiles, {total_erased_px} gold ink px erased)"
    by_row: dict[int, int] = {}
    for _, ty, g_ink in erased_tiles:
        by_row[ty] = by_row.get(ty, 0) + g_ink
    if any(v >= 140 for v in by_row.values()):
        return f"missing popup menu row label in {label} ({max(by_row.values())} gold ink px erased)"
    if heavy_diff_tiles >= 4:
        return f"popup menu panel/highlight mismatch in {label} ({heavy_diff_tiles} localized tiles differ heavily)"

    # Localized row-band identity & order check (catches swapped or replaced visible menu rows
    # such as FILL <-> LINES or Toggle Model Edges <-> Toggle Element Edges that keep total ink
    # intact and fall below 0.1% global diff, while permitting clean-room font/AA and +-3px shifts).
    if non_aa_row_xs:
        ys_sorted = sorted(non_aa_row_xs)
        vbands: list[tuple[int, int]] = []
        b0 = b1 = ys_sorted[0]
        for yy in ys_sorted[1:]:
            if yy <= b1 + 2:
                b1 = yy
            else:
                vbands.append((b0, b1))
                b0 = b1 = yy
        vbands.append((b0, b1))

        # Split any tall vertical band (> 24px, e.g. adjacent rows whose glyphs/highlights touch)
        # into ~17px row strips so swapped adjacent rows remain separate bands.
        split_vbands: list[tuple[int, int]] = []
        for vy0, vy1 in vbands:
            if vy1 - vy0 + 1 > 24:
                step = 17
                cur = vy0
                while cur <= vy1:
                    nxt = min(vy1, cur + step - 1)
                    if nxt - cur + 1 >= 5:
                        split_vbands.append((cur, nxt))
                    cur += step
            else:
                split_vbands.append((vy0, vy1))

        row_boxes: list[tuple[int, int, int, int, int]] = []
        for vy0, vy1 in split_vbands:
            xs_all: list[int] = []
            for yy in range(vy0, vy1 + 1):
                xs_all.extend(non_aa_row_xs.get(yy, ()))
            if len(xs_all) < 16:
                continue
            xs_u = sorted(set(xs_all))
            hclusters: list[tuple[int, int]] = []
            c0 = c1 = xs_u[0]
            for xx in xs_u[1:]:
                if xx <= c1 + 24:
                    c1 = xx
                else:
                    hclusters.append((c0, c1))
                    c0 = c1 = xx
            hclusters.append((c0, c1))
            for hx0, hx1 in hclusters:
                cnt = sum(1 for xx in xs_all if hx0 <= xx <= hx1)
                if cnt < 16 or (hx1 - hx0 + 1) < 8 or (vy1 - vy0 + 1) < 5:
                    continue
                px0 = max(0, hx0 - 8)
                px1 = min(win_w, hx1 + 9)
                py0 = max(0, vy0 - 3)
                py1 = min(win_h, vy1 + 4)
                if px1 - px0 >= 12 and py1 - py0 >= 9:
                    row_boxes.append((px0, px1, py0, py1, cnt))

        def _box_perimeter_bg(rgb: bytes, x0: int, x1: int, y0: int, y1: int):
            counts: dict[tuple[int, int, int], list] = {}
            total = 0
            for xx in range(x0, x1, 2):
                for yy in (y0, y1 - 1):
                    o = yy * stride + xx * 3
                    r, g, b = rgb[o], rgb[o + 1], rgb[o + 2]
                    k = (r >> 3, g >> 3, b >> 3)
                    ent = counts.get(k)
                    if ent is None:
                        counts[k] = [1, r, g, b]
                    else:
                        ent[0] += 1
                        ent[1] += r
                        ent[2] += g
                        ent[3] += b
                    total += 1
            for yy in range(y0 + 1, y1 - 1, 2):
                for xx in (x0, x1 - 1):
                    o = yy * stride + xx * 3
                    r, g, b = rgb[o], rgb[o + 1], rgb[o + 2]
                    k = (r >> 3, g >> 3, b >> 3)
                    ent = counts.get(k)
                    if ent is None:
                        counts[k] = [1, r, g, b]
                    else:
                        ent[0] += 1
                        ent[1] += r
                        ent[2] += g
                        ent[3] += b
                    total += 1
            if not counts or total == 0:
                return (0, 0, 0), 0.0
            best = max(counts.values(), key=lambda e: e[0])
            n = best[0]
            return (best[1] // n, best[2] // n, best[3] // n), n / total

        def _box_ink_mask(rgb: bytes, x0: int, x1: int, y0: int, y1: int):
            rw, rh = x1 - x0, y1 - y0
            bg, frac = _box_perimeter_bg(rgb, x0, x1, y0, y1)
            br, bgc, bb = bg
            mask = bytearray(rw * rh)
            cnt = 0
            for dy in range(rh):
                row = (y0 + dy) * stride
                drow = dy * rw
                for dx in range(rw):
                    o = row + (x0 + dx) * 3
                    if abs(rgb[o] - br) > thr or abs(rgb[o + 1] - bgc) > thr or abs(rgb[o + 2] - bb) > thr:
                        mask[drow + dx] = 1
                        cnt += 1
            return mask, cnt, frac

        def _dilate1(mask: bytearray, rw: int, rh: int) -> bytearray:
            out = bytearray(rw * rh)
            for y in range(rh):
                y0_d = y - 1 if y > 0 else 0
                y1_d = y + 1 if y + 1 < rh else rh - 1
                row = y * rw
                for x in range(rw):
                    if mask[row + x]:
                        x0_d = x - 1 if x > 0 else 0
                        x1_d = x + 1 if x + 1 < rw else rw - 1
                        for ny in range(y0_d, y1_d + 1):
                            nrow = ny * rw
                            for nx in range(x0_d, x1_d + 1):
                                out[nrow + nx] = 1
            return out

        def _ink_box_score(gx0: int, gx1: int, gy0: int, gy1: int,
                           cx0: int, cx1: int, cy0: int, cy1: int) -> tuple[float, int, int, bool]:
            rw, rh = gx1 - gx0, gy1 - gy0
            if rw != (cx1 - cx0) or rh != (cy1 - cy0) or rw <= 0 or rh <= 0:
                return 1.0, 0, 0, False
            mg, ng, fg = _box_ink_mask(rgb_g, gx0, gx1, gy0, gy1)
            mc, nc, fc = _box_ink_mask(rgb_c, cx0, cx1, cy0, cy1)
            uniform_bg = (fg >= 0.45 and fc >= 0.45)
            if not uniform_bg or (ng < 15 and nc < 15):
                return 1.0, ng, nc, uniform_bg
            dg = _dilate1(mg, rw, rh)
            dc = _dilate1(mc, rw, rh)
            best = 0.0
            for sdy in range(-3, 4):
                for sdx in range(-4, 5):
                    hg = hc = 0
                    for y in range(rh):
                        cy = y + sdy
                        if 0 <= cy < rh:
                            grow = y * rw
                            crow = cy * rw
                            for x in range(rw):
                                cx = x + sdx
                                if 0 <= cx < rw:
                                    if mg[grow + x] and dc[crow + cx]:
                                        hg += 1
                                    if mc[crow + cx] and dg[grow + x]:
                                        hc += 1
                    sc = min(hg / max(1, ng), hc / max(1, nc))
                    if sc > best:
                        best = sc
                        if best >= 0.995:
                            return best, ng, nc, True
            return best, ng, nc, True

        panel_boxes: list[tuple[int, int, int, int, float]] = []
        low_match_rows = 0
        for px0, px1, py0, py1, _cnt in row_boxes[:24]:
            sc, ng, nc, uni = _ink_box_score(px0, px1, py0, py1, px0, px1, py0, py1)
            if not uni or ng < 20 or nc < 20:
                continue
            panel_boxes.append((px0, px1, py0, py1, sc))
            if sc < 0.68:
                return f"popup menu row label mismatch in {label} (y={py0}..{py1}, ink match={sc:.2f})"
            if sc < 0.74:
                low_match_rows += 1
        if low_match_rows >= 2:
            return f"popup menu row label mismatch in {label} ({low_match_rows} rows below ink match threshold)"

        # Cross-row swap / cyclic reorder detector: if >= 2 differing rows in the same menu panel
        # each match a DIFFERENT row position significantly better than their own position, the
        # menu entries were swapped or reordered.
        if len(panel_boxes) >= 2:
            reordered_rows: set[int] = set()
            n_pb = len(panel_boxes)
            for i in range(n_pb):
                x0_i, x1_i, y0_i, y1_i, _ = panel_boxes[i]
                ymid_i = (y0_i + y1_i) // 2
                for j in range(n_pb):
                    if i == j:
                        continue
                    x0_j, x1_j, y0_j, y1_j, _ = panel_boxes[j]
                    if min(x1_i, x1_j) <= max(x0_i, x0_j) and abs(x0_i - x0_j) > 32:
                        continue
                    ymid_j = (y0_j + y1_j) // 2
                    if abs(ymid_i - ymid_j) < 8 or abs(ymid_i - ymid_j) > 280:
                        continue
                    ux0 = min(x0_i, x0_j)
                    ux1 = max(x1_i, x1_j)
                    rh = max(y1_i - y0_i, y1_j - y0_j)
                    half_h = rh // 2
                    gi0 = max(0, min(win_h - rh, ymid_i - half_h))
                    gj0 = max(0, min(win_h - rh, ymid_j - half_h))
                    if gi0 < 0 or gj0 < 0 or gi0 + rh > win_h or gj0 + rh > win_h:
                        continue
                    s_ii, ng_i, nc_i, uni_i = _ink_box_score(ux0, ux1, gi0, gi0 + rh, ux0, ux1, gi0, gi0 + rh)
                    if not uni_i or ng_i < 20 or nc_i < 20:
                        continue
                    s_ij, _, _, uni_j = _ink_box_score(ux0, ux1, gi0, gi0 + rh, ux0, ux1, gj0, gj0 + rh)
                    if uni_j and s_ij >= 0.85 and s_ij >= s_ii + 0.08:
                        reordered_rows.add(i)
                        break
            if len(reordered_rows) >= 2:
                return (
                    f"reordered/swapped popup menu rows in {label} "
                    f"({len(reordered_rows)} rows match other menu row positions)"
                )
    return None


def _check_screenshot_viewport_contours(g_shot: Path, c_shot: Path, label: str):
    """Verify ordinary (non-open-menu) GUI screenshots do not drop the entire wireframe or model
    contours inside the graphics viewport while falling below the 1% global pixel allowance
    (AUD-001). Excludes desktop/terminal chrome outside the graphics window, left legend margin,
    and bottom frame/ruler/commandline band, and allows +-3px spatial tolerance for AA/shifts."""
    with tempfile.TemporaryDirectory() as d:
        if IMAGE_UID is not None and os.geteuid() == 0:
            os.chown(d, IMAGE_UID, IMAGE_UID)
        os.chmod(d, 0o700)
        paths = []
        for idx, src in enumerate((g_shot, c_shot)):
            dst = Path(d) / f"vp_{idx}.png"
            dst.write_bytes(src.read_bytes())
            os.chmod(dst, 0o644)
            paths.append(dst)
        pg = _load_png_ppm(paths[0], d)
        pc = _load_png_ppm(paths[1], d)
    if pg is None or pc is None or pg[:2] != pc[:2]:
        return None
    w, h, rgb_g = pg
    _, _, rgb_c = pc
    if w < 200 or h < 200:
        return None
    stride = w * 3
    thr_g = 30
    thr_c = 22

    # Locate the cgx graphics window anchored at (0, 0) on full-desktop (e.g. 1600x900) captures,
    # excluding desktop/terminal chrome to the right or below.
    if w >= 1200 and h >= 800:
        lim_w = min(w, 850)
        lim_h = min(h, 760)
        ro = (h - 4) * stride + (w - 4) * 3
        r_bg = (rgb_g[ro], rgb_g[ro + 1], rgb_g[ro + 2])
        cw = lim_w
        found_x = 0
        for yy in (100, 200, 300, 400, 500, 600):
            if yy >= lim_h:
                continue
            row = yy * stride
            for xx in range(lim_w - 1, 200, -1):
                o = row + xx * 3
                if abs(rgb_g[o] - r_bg[0]) > 12 or abs(rgb_g[o + 1] - r_bg[1]) > 12 or abs(rgb_g[o + 2] - r_bg[2]) > 12:
                    if xx + 1 > found_x:
                        found_x = xx + 1
                    break
        if found_x >= 400:
            cw = found_x
        ch = lim_h
        found_y = 0
        for xx in (100, 250, 400, 550, 700):
            if xx >= cw:
                continue
            for yy in range(lim_h - 1, 200, -1):
                o = yy * stride + xx * 3
                if abs(rgb_g[o] - r_bg[0]) > 12 or abs(rgb_g[o + 1] - r_bg[1]) > 12 or abs(rgb_g[o + 2] - r_bg[2]) > 12:
                    if yy + 1 > found_y:
                        found_y = yy + 1
                    break
        if found_y >= 300:
            ch = found_y
    else:
        cw, ch = w, h

    def _window_bg(rgb: bytes) -> tuple[int, int, int]:
        pts = (
            (4, 4), (cw - 5, 4), (4, ch - 5), (cw - 5, ch - 5),
            (cw // 2, 4), (cw // 2, ch - 5), (4, ch // 2), (cw - 5, ch // 2),
        )
        counts: dict[tuple[int, int, int], list] = {}
        for xx, yy in pts:
            o = yy * stride + xx * 3
            r, g, b = rgb[o], rgb[o + 1], rgb[o + 2]
            k = (r >> 3, g >> 3, b >> 3)
            ent = counts.get(k)
            if ent is None:
                counts[k] = [1, r, g, b]
            else:
                ent[0] += 1
                ent[1] += r
                ent[2] += g
                ent[3] += b
        best = max(counts.values(), key=lambda e: e[0])
        n = best[0]
        return best[1] // n, best[2] // n, best[3] // n

    bg_g = _window_bg(rgb_g)
    bg_c = _window_bg(rgb_c)
    br_g, bg_gg, bb_g = bg_g
    br_c, bg_cg, bb_c = bg_c

    draw_x0 = int(cw * 0.22)
    draw_x1 = max(draw_x0 + 20, cw - 12)
    draw_w = draw_x1 - draw_x0
    frame_y = int(ch * 0.86)
    for yy in range(int(ch * 0.84), min(ch - 4, int(ch * 0.96))):
        row = yy * stride
        fg_cnt = 0
        for xx in range(draw_x0, draw_x1):
            o = row + xx * 3
            if abs(rgb_g[o] - br_g) > thr_g or abs(rgb_g[o + 1] - bg_gg) > thr_g or abs(rgb_g[o + 2] - bb_g) > thr_g:
                fg_cnt += 1
        if fg_cnt >= int(0.55 * draw_w):
            frame_y = yy
            break

    vx0 = draw_x0 + 4
    vx1 = max(vx0 + 20, draw_x1 - 4)
    vy0 = max(16, int(ch * 0.03))
    vy1 = min(int(ch * 0.82), frame_y - 6)
    if vy1 <= vy0 + 30 or vx1 <= vx0 + 30:
        return None

    vw, vh = vx1 - vx0, vy1 - vy0
    cand_fg = bytearray(vw * vh)
    gold_fg_total = 0
    gold_miss: list[tuple[int, int]] = []
    for dy in range(vh):
        row = (vy0 + dy) * stride
        drow = dy * vw
        for dx in range(vw):
            o = row + (vx0 + dx) * 3
            c_is_fg = (
                abs(rgb_c[o] - br_c) > thr_c
                or abs(rgb_c[o + 1] - bg_cg) > thr_c
                or abs(rgb_c[o + 2] - bb_c) > thr_c
            )
            if c_is_fg:
                cand_fg[drow + dx] = 1
            g_is_fg = (
                abs(rgb_g[o] - br_g) > thr_g
                or abs(rgb_g[o + 1] - bg_gg) > thr_g
                or abs(rgb_g[o + 2] - bb_g) > thr_g
            )
            if g_is_fg:
                gold_fg_total += 1
                if not c_is_fg:
                    gold_miss.append((dx, dy))

    if gold_fg_total >= 120 and gold_miss:
        rad = 3
        unmatched_fg = 0
        for dx, dy in gold_miss:
            found = False
            for ny in range(max(0, dy - rad), min(vh - 1, dy + rad) + 1):
                nrow = ny * vw
                for nx in range(max(0, dx - rad), min(vw - 1, dx + rad) + 1):
                    if cand_fg[nrow + nx]:
                        found = True
                        break
                if found:
                    break
            if not found:
                unmatched_fg += 1
        matched_fg = gold_fg_total - unmatched_fg
        if matched_fg / gold_fg_total < 0.55 or (unmatched_fg >= 300 and unmatched_fg / gold_fg_total >= 0.30):
            return (
                f"missing viewport model foreground/wireframe in {label} "
                f"({matched_fg}/{gold_fg_total} gold foreground px matched)"
            )

    # Also check high-contrast achromatic model/element contours inside the viewport so missing
    # wireframe/element edges over colored fringes are caught too.
    light_bg = (br_g + bg_gg + bb_g) >= 384

    def _is_contour_px(rgb: bytes, o: int, lo_max: int, hi_min: int, sat_max: int) -> bool:
        r, g, b = rgb[o], rgb[o + 1], rgb[o + 2]
        mx = r if r >= g and r >= b else (g if g >= b else b)
        mn = r if r <= g and r <= b else (g if g <= b else b)
        return (mx - mn) < sat_max and ((light_bg and mx < lo_max) or (not light_bg and mn > hi_min))

    gold_edges: list[tuple[int, int]] = []
    for yy in range(vy0, vy1):
        row = yy * stride
        for xx in range(vx0, vx1):
            if _is_contour_px(rgb_g, row + xx * 3, 90, 165, 35):
                gold_edges.append((xx, yy))

    if len(gold_edges) >= 120:
        unmatched_g = 0
        rad = 3
        for ex, ey in gold_edges:
            if _is_contour_px(rgb_c, ey * stride + ex * 3, 105, 150, 40):
                continue
            ok_edge = False
            for ny in range(max(0, ey - rad), min(ch - 1, ey + rad) + 1):
                nrow = ny * stride
                for nx in range(max(0, ex - rad), min(cw - 1, ex + rad) + 1):
                    o = nrow + nx * 3
                    if _is_contour_px(rgb_c, o, 105, 150, 40):
                        ok_edge = True
                        break
                    r, g, b = rgb_c[o], rgb_c[o + 1], rgb_c[o + 2]
                    mx = r if r >= g and r >= b else (g if g >= b else b)
                    mn = r if r <= g and r <= b else (g if g <= b else b)
                    lum = (r + g + b) // 3
                    if light_bg and lum < 165:
                        nb_max_lum, nb_max_ch = lum, mx
                        for ky in (max(0, ny - 2), min(ch - 1, ny + 2)):
                            krow = ky * stride
                            for kx in (max(0, nx - 2), nx, min(cw - 1, nx + 2)):
                                ko = krow + kx * 3
                                kr, kg, kb = rgb_c[ko], rgb_c[ko + 1], rgb_c[ko + 2]
                                kl = (kr + kg + kb) // 3
                                kmx = kr if kr >= kg and kr >= kb else (kg if kg >= kb else kb)
                                if kl > nb_max_lum:
                                    nb_max_lum = kl
                                if kmx > nb_max_ch:
                                    nb_max_ch = kmx
                        if nb_max_lum - lum >= 25 or (mx - mn >= 40 and nb_max_ch - mx >= 45):
                            ok_edge = True
                            break
                    elif not light_bg and lum > 90:
                        nb_min_lum, nb_min_ch = lum, mn
                        for ky in (max(0, ny - 2), min(ch - 1, ny + 2)):
                            krow = ky * stride
                            for kx in (max(0, nx - 2), nx, min(cw - 1, nx + 2)):
                                ko = krow + kx * 3
                                kr, kg, kb = rgb_c[ko], rgb_c[ko + 1], rgb_c[ko + 2]
                                kl = (kr + kg + kb) // 3
                                kmn = kr if kr <= kg and kr <= kb else (kg if kg <= kb else kb)
                                if kl < nb_min_lum:
                                    nb_min_lum = kl
                                if kmn < nb_min_ch:
                                    nb_min_ch = kmn
                        if lum - nb_min_lum >= 25 or (mx - mn >= 40 and mn - nb_min_ch >= 45):
                            ok_edge = True
                            break
                if ok_edge:
                    break
            if not ok_edge:
                unmatched_g += 1
        matched_g = len(gold_edges) - unmatched_g
        if matched_g / len(gold_edges) < 0.55 or (unmatched_g >= 250 and unmatched_g / len(gold_edges) >= 0.25):
            return (
                f"missing viewport model/element contours in {label} "
                f"({matched_g}/{len(gold_edges)} gold contour px matched)"
            )
    return None


def judge(name, g: Path, c: Path, checkpoints):
    """checkpoints: the screenshot names graded (None: every one the gold wrote). Every graded
    checkpoint is compared (and reported in `shots`), even after another check failed."""
    res = {"session": name, "pass": True, "detail": "ok", "shots": {}}
    fails = []
    status = (read(c / "status") or b"").strip().decode(errors="replace")
    cap_errs = (read(c / "capture_errors") or b"").strip().decode(errors="replace")
    if status == "display-error" or not status or cap_errs:
        raise GraderError(
            f"session {name}: unresolved GUI infrastructure failure "
            f"(status={status or 'missing'}, capture_errors={cap_errs or 'none'})"
        )
    gexit, cexit = (read(g / "exit") or b"").strip(), (read(c / "exit") or b"").strip()
    if status != "ok":
        if status == "exited-early":
            fails.append("cgx exited early before quit")
        elif status == "budget-exceeded":
            fails.append("GUI grading time budget exceeded before session completed")
        else:
            fails.append(f"session did not end normally ({status or 'no status'}: no window, or cgx did not "
                         f"exit within {QUIT_WAIT} s of quit)")
    elif cexit != gexit:
        fails.append(f"exit status after quit {cexit.decode(errors='replace')} != gold {gexit.decode()}")
    if not fails and read(c / "toomuch") is not None:
        fails.append(f"cgx wrote {(read(c / 'toomuch') or b'').decode().strip()} of files (limit 1 GiB per run)")
    if not fails:   # what cgx created or changed in its work folder, at any depth, as the gold did
        gi = set((read(g / "inventory") or b"").decode(errors="replace").split("\n")) - {""}
        ci = set((read(c / "inventory") or b"").decode(errors="replace").split("\n")) - {""}
        gone = "(deleted) "   # gui_sessions.safe_collect: an entry of the work folder cgx removed
        if ci - gi:
            f = sorted(ci - gi)[0]
            fails.append(f"deleted {f[len(gone):]}, which the gold leaves in place" if f.startswith(gone)
                         else f"wrote {f}, which the gold does not write")
        elif gi - ci:
            f = sorted(gi - ci)[0]
            fails.append(f"{f[len(gone):]} not deleted (the gold removes it)" if f.startswith(gone)
                         else f"{f} not written")
    if not fails:
        collided = (read(c / "collided") or b"").decode(errors="replace").split()
        harness = lambda f: f.startswith("shot-") or f in ("status", "exit", "collided", "terminal.log", "inventory",
                                                           "toomuch", "capture_errors")
        extra = sorted({p.name for p in c.iterdir() if not harness(p.name)}
                       - {p.name for p in g.iterdir()}) + collided
        if extra:
            fails.append(f"wrote {extra[0]}, which the gold does not write")
    if not fails:
        for f in sorted(p.name for p in g.iterdir()):
            if f.startswith("shot-") or f in ("status", "exit", "collided", "inventory", "toomuch", "capture_errors"):
                continue
            gb, cb = (g / f).read_bytes(), read(c / f)
            if cb is None:
                fails.append(f"{f} not written"); break
            if f.endswith(IMAGES + (".ps",)):
                ok, msg = image_ok(gb, cb, Path(f).suffix)
            else:
                ok, msg = compare(f, gb, cb, "text" if f == "terminal.log" else None)
            if not ok:
                fails.append(f"{f}: {msg}"); break
    names = sorted(p.name for p in g.iterdir() if p.name.startswith("shot-")) if checkpoints is None else checkpoints
    for f in names:
        gb, cb = read(g / f), read(c / f)
        if gb is None:
            raise GraderError(f"gold session {name} did not write graded checkpoint {f}")
        if cb is None:
            ok, msg = False, "not taken (the session ended early)"
        else:
            ok, msg = image_ok(gb, cb, ".png", fuzz=SHOT_FUZZ, max_frac=SHOT_MAX_FRAC,
                               check_annotations=False, trusted_cand=True)
            if ok and gb != cb:
                if f.endswith("-open.png"):
                    pm_err = _check_popup_menu_region(g / f, c / f, f)
                    if pm_err:
                        ok, msg = False, pm_err
                else:
                    vp_err = _check_screenshot_viewport_contours(g / f, c / f, f)
                    if vp_err:
                        ok, msg = False, vp_err
        res["shots"][f] = msg if ok else f"FAIL {msg}"
        if not ok:
            fails.append(f"screenshot {f}: {msg}")
    if (name == "gui_commandline"
            and "shot-10.png" in names and "shot-12.png" in names
            and read(g / "shot-10.png") is not None and read(g / "shot-12.png") is not None
            and read(c / "shot-10.png") is not None and read(c / "shot-12.png") is not None):
        cl_err = _check_commandline_transition(
            g / "shot-10.png", c / "shot-10.png", g / "shot-12.png", c / "shot-12.png",
        )
        if cl_err:
            res["shots"]["shot-10.png"] = f"FAIL {cl_err}"
            fails.append(f"commandline: {cl_err}")
    if fails:
        res.update({"pass": False, "detail": fails[0] + (f" (+{len(fails) - 1} more)" if len(fails) > 1 else "")})
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--cand-bin", type=Path, required=True); ap.add_argument("--gold-bin", type=Path, required=True)
    ap.add_argument("--uid", type=int, default=20001, help="first of --jobs users, one per concurrent session")
    ap.add_argument("--examples", type=Path)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--roster", type=Path, default=ROSTER)
    ap.add_argument("--budget", type=int, default=GUI_BUDGET, help="internal wall-clock budget in seconds")
    ap.add_argument("--all-shots", action="store_true", help="grade every checkpoint the gold wrote")
    a = ap.parse_args()
    try:
        grade(a)
    except GraderError as e:
        print(f"GRADER ERROR: {e}", file=sys.stderr)
        sys.exit(2)


def _gold_loaded_state_ok(name: str, g: Path) -> bool:
    """Observable loaded-state postcondition on gold recordings (never imposed on candidate):
    reject a parallel gold run whose scripted first command arrived before cgx finished reading
    its startup model (e.g. mode_* printing all-zero entity counts or interleaving startup
    loader lines after the first `prnt se` output)."""
    if not name.startswith("mode_"):
        return True
    log_b = read(g / "terminal.log")
    if log_b is None:
        return False
    lines = log_b.decode("latin-1").splitlines()
    all_indices = []
    for idx, ln in enumerate(lines):
        if re.match(r"^\s*\d+\s+all\s+stat:", ln):
            counts = [int(m) for m in re.findall(r"\b(?:n|e|f|p|l|c|s|b):(\d+)", ln)]
            if not counts or all(v == 0 for v in counts):
                return False
            all_indices.append(idx)
    if not all_indices:
        return False
    # Startup loader messages must not interleave after the scripted `prnt se` output.
    # Note: `cgx -ng` itself prints a set summary before `gtol calculated:` during startup
    # when deleting shells/beams, so check for startup lines after the LAST `all stat:` line.
    last_all_idx = all_indices[-1]
    startup_re = re.compile(
        r"(?:gtol calculated:|reading Nodes|reading Elements|nodes reallocated|elements reallocated|"
        r"reading (?:frd|stl|foam|vtk|netgen|step)\b|open file )",
        re.I,
    )
    if any(startup_re.search(ln) for ln in lines[last_all_idx + 1:]):
        return False
    return True


def grade(a):
    global EXAMPLES, H
    # The session runners (run as root) and the files the sessions open, in a root-only folder: the
    # runner copies each session's inputs into the session's work folder for cgx.
    pub = Path("/tmp/gui-pub")
    shutil.rmtree(pub, ignore_errors=True)
    pub.mkdir(mode=0o700)
    # only the session runners and the files the sessions open (not the other test decks)
    keep = ["gui_sessions.py", "features/gui/sessions_extra.py", "features/gui/src", "features/gui/plate.fbd",
            "features/cgx_nz/cases/cube.stl", "features/cgx_nz/cases/two.vol",
            "features/cgx_gap/cases/xg_read_vtk.vtk"]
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
    roster = json.loads(a.roster.read_text())
    items = sessions(roster)
    displays = queue.Queue()
    for k in range(a.jobs):
        displays.put(k)
    uids = [a.uid + k for k in range(a.jobs)]   # one user per concurrent session (display slot)

    def with_display(fn, item):
        k = displays.get()
        try:
            return fn(item, f":{40 + k}", uids[k])
        finally:
            displays.put(k)
    gui_deadline = time.monotonic() + getattr(a, "budget", GUI_BUDGET)
    # phase 1: the gold, alone (retry any session that hit a transient Xvfb/capture/quit flake once alone on :40)
    with ThreadPoolExecutor(a.jobs) as ex:
        gold = dict(zip(items, ex.map(lambda it: with_display(
            lambda i, d, u: run_session(i[0], i[1], gold_dir, a.gold_bin / "cgx", d, None), it), items)))
    def gold_bad(name: str, g: Path) -> bool:
        return (
            (read(g / "status") or b"").strip() != b"ok"
            or bool((read(g / "capture_errors") or b"").strip())
            or not _gold_loaded_state_ok(name, g)
        )
    for k, n in [it for it in items if gold_bad(it[1], gold[it])]:
        gold[(k, n)] = run_session(k, n, gold_dir, a.gold_bin / "cgx", ":40", None)
    failed = [n for (k, n), g in gold.items() if gold_bad(n, g)]
    if failed:
        diag = {
            n: {
                "status": (read(gold[(k, n)] / "status") or b"").decode(errors="replace").strip(),
                "exit": (read(gold[(k, n)] / "exit") or b"").decode(errors="replace").strip(),
                "capture_errors": (read(gold[(k, n)] / "capture_errors") or b"").decode(errors="replace").strip(),
                "runner_tail": (read(gold_dir / f"{n}.runner.log") or b"").decode(errors="replace")[-300:].strip(),
            }
            for k, n in items if n in failed
        }
        raise GraderError(f"gold sessions did not run, end normally or get their screenshots: {failed} ({diag})")
    # Postcondition guard: verify gold menu-driven hardcopy session actually wrote every format
    # (prevents silent popup-coordinate drift from turning gui_hardcopy_menu into a no-op).
    hc_key = ("extra", "gui_hardcopy_menu")
    if hc_key in gold:
        hc_inv = {x.strip() for x in (read(gold[hc_key] / "inventory") or b"").decode(errors="replace").splitlines() if x.strip()}
        missing_fmts = [ext for ext in (".tga", ".png", ".gif", ".ps") if not any(f.endswith(ext) for f in hc_inv)]
        if missing_fmts:
            raise GraderError(f"gold gui_hardcopy_menu did not write {missing_fmts} (inventory={sorted(hc_inv)})")
    # phase 2: the candidate (bounded by gui_deadline so slow/broken candidates yield a partial score cleanly)
    def _run_cand(i, d, u):
        rem = gui_deadline - time.monotonic()
        if rem < 60:
            return _mark_budget_exceeded(cand_dir, i[1])
        return run_session(i[0], i[1], cand_dir, a.cand_bin / "cgx", d, u,
                           timeout=min(1800, rem), budget_limited=rem < 1800)

    with ThreadPoolExecutor(a.jobs) as ex:
        cand = dict(zip(items, ex.map(lambda it: with_display(_run_cand, it), items)))
    # a session whose X server did not start, or whose screenshots the harness could not take, is
    # the grader's failure, not the candidate's: run it again alone, and stop with a grader error
    # if that happens again
    def infra(n):
        log = read(cand_dir / f"{n}.runner.log") or b""
        st = (read(cand_dir / n / "r1" / "status") or b"").strip()
        return (not st
                or b"did not start" in log
                or log.strip() == b"runner timed out"
                or st == b"display-error"
                or bool((read(cand_dir / n / "r1" / "capture_errors") or b"").strip()))
    for k, n in [it for it in items if infra(it[1])]:
        rem = gui_deadline - time.monotonic()
        if rem < 60:
            raise GraderError(f"session {n}: GUI infrastructure failure could not be retried before budget expired")
        cand[(k, n)] = run_session(k, n, cand_dir, a.cand_bin / "cgx", ":40", uids[0],
                                   timeout=min(1800, rem), budget_limited=rem < 1800)
        if infra(n) or (read(cand[(k, n)] / "status") or b"").strip() == b"budget-exceeded":
            raise GraderError(f"session {n}: the X server did not start, a screenshot could not be taken "
                              "or the session's runner timed out")
    # also give any session that missed START_WAIT/QUIT_WAIT under 4-way load one clean solo retry
    # on :40 (still enforcing the exact public time limits; if it fails alone, it fails normally),
    # stopping before gui_deadline so retries on a slow/broken candidate never blow GUI_TIMEOUT
    for k, n in [it for it in items if not infra(it[1])
                 and (read(cand[it] / "status") or b"").strip() in (b"no-window", b"killed")]:
        rem = gui_deadline - time.monotonic()
        if rem < 60:
            break
        cand[(k, n)] = run_session(k, n, cand_dir, a.cand_bin / "cgx", ":40", uids[0],
                                   timeout=min(1800, rem), budget_limited=rem < 1800)
        if infra(n):
            raise GraderError(f"session {n}: the X server did not start, a screenshot could not be taken "
                              "or the session's runner timed out")
    # nothing of the candidate's may run while its images are inspected under its user
    subprocess.run(["pkill", "-KILL", "-u", ",".join(map(str, uids))], capture_output=True)
    global IMAGE_UID
    IMAGE_UID = a.uid
    results = [judge(n, gold[(k, n)], cand[(k, n)], None if a.all_shots else roster["screenshots"][n])
               for k, n in items]
    if [r["session"] for r in results] != [n for _, n in items]:
        raise GraderError("not every rostered session was judged")
    passed = sum(1 for r in results if r["pass"])
    (a.out / "results.json").write_text(json.dumps(results, indent=1))
    summary = {"passed": passed, "total": len(results), "share": passed / len(results) if results else 0.0}
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Drive one Gmsh GUI session on $DISPLAY from a step list, with screenshots at checkpoints.

  gui_session.py [--child-uid UID] [--driver-uid UID] [--shot-dir DIR] [--ctrl-xauth PATH] steps.json -- <gmsh command ...>

steps.json: {"settle": seconds after the window appears, "steps": [...]}; each step is one of
  {"key": "ctrl+shift+n"}               a key combination (xdotool names), sent to the focused window
  {"type": "text"}                      typed text
  {"click": [x, y], "button": 1}        click at window-relative coordinates (floats below 1 are
                                        fractions of the window's width and height)
  {"drag": [x0, y0, x1, y1], "button": 1, "mods": "shift"}
  {"scroll": [x, y], "dir": "up"|"down", "n": 3}
  {"wait": seconds}
  {"shot": "name"}                      screenshot of the whole screen -> shot_<name>.png
Each action is followed by a short pause so the GUI can redraw. At the end Gmsh is asked to quit
(ctrl+q), then stopped. Prints one line per step and propagates abnormal early child exits or
screenshot failures.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PAUSE = 0.4


def _parse_args(argv):
    if "--" not in argv:
        raise SystemExit("usage: gui_session.py [options] steps.json -- <cmd...>")
    sep = argv.index("--")
    ap = argparse.ArgumentParser()
    ap.add_argument("--child-uid", type=int, default=None)
    ap.add_argument("--driver-uid", type=int, default=None)
    ap.add_argument("--shot-dir", type=Path, default=Path("."))
    ap.add_argument("--ctrl-xauth", type=Path, default=None)
    ap.add_argument("steps_file", type=Path)
    opts = ap.parse_args(argv[:sep])
    cmd = argv[sep + 1:]
    if not cmd:
        raise SystemExit("gui_session.py: empty command")
    return opts, cmd


opts, cmd = _parse_args(sys.argv[1:])
steps = json.loads(opts.steps_file.read_text())
shot_dir = opts.shot_dir.resolve()
is_root = os.geteuid() == 0
driver_kw = {}
if opts.driver_uid is not None:
    driver_kw["cwd"] = "/"
    if is_root:
        driver_kw.update(user=opts.driver_uid, group=opts.driver_uid, extra_groups=[])
child_kw = (
    dict(user=opts.child_uid, group=opts.child_uid, extra_groups=[])
    if (opts.child_uid is not None and is_root)
    else {}
)
driver_env = dict(os.environ)
if opts.ctrl_xauth is not None:
    driver_env["XAUTHORITY"] = str(opts.ctrl_xauth)
if opts.driver_uid is not None:
    driver_home = (opts.ctrl_xauth.resolve().parent if opts.ctrl_xauth is not None else shot_dir.parent) / "home"
    if not driver_home.exists():
        driver_home.mkdir(mode=0o700, parents=True, exist_ok=True)
        if is_root:
            os.chown(driver_home, opts.driver_uid, opts.driver_uid)
            os.chmod(driver_home, 0o700)
    driver_env["HOME"] = str(driver_home)
    driver_env["TMPDIR"] = str(driver_home)


def xdo(*a, check_log=False):
    r = subprocess.run(["xdotool", *map(str, a)], capture_output=True, text=True, env=driver_env, **driver_kw)
    if check_log and r.returncode != 0:
        print(f"xdotool err ({a[0]}): rc={r.returncode}", flush=True)
    return r


proc = subprocess.Popen(cmd, **child_kw)
wid = ""
for k in range(120):
    r = xdo("search", "--onlyvisible", "--pid", proc.pid)
    ids = r.stdout.split()
    if not ids and k >= 8:
        # a launcher (a script, an interpreter) may own the window through a child process: the
        # display is the case's own, so any visible window on it is the program's
        ids = xdo("search", "--onlyvisible", "--name", ".").stdout.split()
    if ids:
        wid = ids[0]
        break
    if proc.poll() is not None:
        break
    time.sleep(0.25)
print("window", "found" if wid else "missing", flush=True)
if not wid:
    proc.wait(timeout=30)
    sys.exit(3)
time.sleep(steps.get("settle", 2.0))
xdo("windowactivate", "--sync", wid)
xdo("windowfocus", "--sync", wid)
geo = dict(line.split("=", 1) for line in xdo("getwindowgeometry", "--shell", wid).stdout.split() if "=" in line)
W, H = int(geo.get("WIDTH", 800)), int(geo.get("HEIGHT", 600))
print("geometry", W, H, flush=True)


def px(x, y):
    if isinstance(x, float) and x < 1 and isinstance(y, float) and y < 1:
        return int(x * W), int(y * H)
    return int(x), int(y)


step_list = steps["steps"]
exit_err = 0
for i, s in enumerate(step_list):
    if proc.poll() is not None:
        early_rc = proc.returncode
        print(f"{i} gmsh exited rc={early_rc}", flush=True)
        if early_rc != 0:
            exit_err = early_rc if early_rc > 0 else (128 - early_rc)
        elif any("shot" in rem for rem in step_list[i:]):
            # Exited before capturing remaining requested screenshots
            exit_err = 5
        break
    if "key" in s:
        xdo("key", "--clearmodifiers", s["key"], check_log=True)
    elif "type" in s:
        xdo("type", "--delay", 30, s["type"], check_log=True)
    elif "click" in s:
        x, y = px(*s["click"])
        xdo("mousemove", "--window", wid, x, y, check_log=True)
        xdo("click", s.get("button", 1), check_log=True)
    elif "drag" in s:
        (x0, y0), (x1, y1) = px(*s["drag"][:2]), px(*s["drag"][2:])
        mods = s.get("mods")
        xdo("mousemove", "--window", wid, x0, y0, check_log=True)
        if mods:
            xdo("keydown", mods, check_log=True)
        xdo("mousedown", s.get("button", 1), check_log=True)
        for k in range(1, 9):
            xdo("mousemove", "--window", wid, x0 + (x1 - x0) * k // 8, y0 + (y1 - y0) * k // 8)
            time.sleep(0.03)
        xdo("mouseup", s.get("button", 1), check_log=True)
        if mods:
            xdo("keyup", mods, check_log=True)
    elif "scroll" in s:
        x, y = px(*s["scroll"])
        xdo("mousemove", "--window", wid, x, y, check_log=True)
        xdo("click", "--repeat", s.get("n", 1), 4 if s.get("dir", "up") == "up" else 5, check_log=True)
    elif "wait" in s:
        time.sleep(s["wait"])
    elif "shot" in s:
        time.sleep(0.3)
        shot_path = shot_dir / f"shot_{s['shot']}.png"
        ir = subprocess.run(["import", "-window", "root", str(shot_path)], capture_output=True, env=driver_env, **driver_kw)
        if ir.returncode != 0 or not shot_path.is_file() or shot_path.stat().st_size == 0:
            print(f"{i} shot failed ({s['shot']}): rc={ir.returncode}", flush=True)
            exit_err = 4
    print(i, json.dumps(s), flush=True)
    time.sleep(PAUSE)

if proc.poll() is None:
    xdo("key", "--window", wid, "ctrl+q")
    time.sleep(1.0)
terminated = False
if proc.poll() is None:
    terminated = True
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
final_rc = proc.wait()
print("gmsh rc", final_rc, flush=True)
if exit_err:
    sys.exit(exit_err)
if not terminated and final_rc != 0:
    sys.exit(final_rc if final_rc > 0 else (128 - final_rc))

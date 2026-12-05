#!/usr/bin/env python3
"""Drive one Gmsh GUI session on $DISPLAY from a step list, with screenshots at checkpoints.

  gui_session.py steps.json -- <gmsh command ...>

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
(ctrl+q), then stopped. Prints one line per step.
"""
import json, subprocess, sys, time

steps = json.load(open(sys.argv[1]))
cmd = sys.argv[sys.argv.index("--") + 1:]
PAUSE = 0.4


def xdo(*a):
    return subprocess.run(["xdotool", *map(str, a)], capture_output=True, text=True)


proc = subprocess.Popen(cmd)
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
xdo("windowactivate", "--sync", wid); xdo("windowfocus", "--sync", wid)
geo = dict(l.split("=", 1) for l in xdo("getwindowgeometry", "--shell", wid).stdout.split() if "=" in l)
W, H = int(geo.get("WIDTH", 800)), int(geo.get("HEIGHT", 600))
print("geometry", W, H, flush=True)


def px(x, y):
    if isinstance(x, float) and x < 1 and isinstance(y, float) and y < 1:
        return int(x * W), int(y * H)
    return int(x), int(y)


for i, s in enumerate(steps["steps"]):
    if proc.poll() is not None:
        print(f"{i} gmsh exited rc={proc.returncode}", flush=True)
        break
    if "key" in s:
        xdo("key", "--clearmodifiers", s["key"])
    elif "type" in s:
        xdo("type", "--delay", 30, s["type"])
    elif "click" in s:
        x, y = px(*s["click"])
        xdo("mousemove", "--window", wid, x, y); xdo("click", s.get("button", 1))
    elif "drag" in s:
        (x0, y0), (x1, y1) = px(*s["drag"][:2]), px(*s["drag"][2:])
        mods = s.get("mods")
        xdo("mousemove", "--window", wid, x0, y0)
        if mods:
            xdo("keydown", mods)
        xdo("mousedown", s.get("button", 1))
        for k in range(1, 9):
            xdo("mousemove", "--window", wid, x0 + (x1 - x0) * k // 8, y0 + (y1 - y0) * k // 8); time.sleep(0.03)
        xdo("mouseup", s.get("button", 1))
        if mods:
            xdo("keyup", mods)
    elif "scroll" in s:
        x, y = px(*s["scroll"])
        xdo("mousemove", "--window", wid, x, y)
        xdo("click", "--repeat", s.get("n", 1), 4 if s.get("dir", "up") == "up" else 5)
    elif "wait" in s:
        time.sleep(s["wait"])
    elif "shot" in s:
        time.sleep(0.3)
        subprocess.run(["import", "-window", "root", f"shot_{s['shot']}.png"], capture_output=True)
    print(i, json.dumps(s), flush=True)
    time.sleep(PAUSE)

if proc.poll() is None:
    xdo("key", "--window", wid, "ctrl+q"); time.sleep(1.0)
if proc.poll() is None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
print("gmsh rc", proc.wait(), flush=True)

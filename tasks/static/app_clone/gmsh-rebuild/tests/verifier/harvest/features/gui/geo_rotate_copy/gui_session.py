#!/usr/bin/env python3
"""Drive one Gmsh GUI session on $DISPLAY from a step list, with screenshots at checkpoints.

  gui_session.py [--child-uid UID] [--driver-uid UID] [--shot-dir DIR] [--ctrl-xauth PATH] [--driver-log PATH] steps.json -- <gmsh command ...>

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
(ctrl+q), then stopped. Prints one line per step to --driver-log (or stdout if unset) and propagates
premature child exits with pending actions, screenshot failures, or failed input actions.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

PAUSE = 0.4


def _is_quit_step(step: dict) -> bool:
    if step.get("expect_exit"):
        return True
    key = str(step.get("key", "")).lower().replace(" ", "")
    return key in ("ctrl+q", "control+q", "alt+f4")


def _is_required_action(step: dict) -> bool:
    return any(k in step for k in ("shot", "key", "type", "click", "drag", "scroll"))


def _parse_args(argv):
    if "--" not in argv:
        raise SystemExit("usage: gui_session.py [options] steps.json -- <cmd...>")
    sep = argv.index("--")
    ap = argparse.ArgumentParser()
    ap.add_argument("--child-uid", type=int, default=None)
    ap.add_argument("--driver-uid", type=int, default=None)
    ap.add_argument("--shot-dir", type=Path, default=Path("."))
    ap.add_argument("--ctrl-xauth", type=Path, default=None)
    ap.add_argument("--driver-log", type=Path, default=None)
    ap.add_argument("steps_file", type=Path)
    opts = ap.parse_args(argv[:sep])
    cmd = argv[sep + 1:]
    if not cmd:
        raise SystemExit("gui_session.py: empty command")
    return opts, cmd


opts, cmd = _parse_args(sys.argv[1:])
steps = json.loads(opts.steps_file.read_text())
shot_dir = opts.shot_dir.resolve()
_driver_log_fh = open(opts.driver_log, "w", encoding="utf-8", errors="replace") if opts.driver_log is not None else None


def dlog(*parts) -> None:
    line = " ".join(str(p) for p in parts)
    target = _driver_log_fh if _driver_log_fh is not None else sys.stdout
    print(line, file=target, flush=True)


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
        time.sleep(0.2)
        r = subprocess.run(["xdotool", *map(str, a)], capture_output=True, text=True, env=driver_env, **driver_kw)
        if r.returncode != 0:
            dlog(f"xdotool err ({a[0]}): rc={r.returncode}")
    return r


def _signal_proc_group(p: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(p.pid, sig)
    except (ProcessLookupError, PermissionError):
        try:
            if sig == signal.SIGKILL:
                p.kill()
            else:
                p.terminate()
        except ProcessLookupError:
            pass


proc = subprocess.Popen(cmd, start_new_session=True, **child_kw)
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
dlog("window", "found" if wid else "missing")
if not wid:
    if proc.poll() is None:
        _signal_proc_group(proc, signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _signal_proc_group(proc, signal.SIGKILL)
            proc.wait()
    else:
        proc.wait(timeout=30)
    if _driver_log_fh is not None:
        _driver_log_fh.close()
    sys.exit(3)
time.sleep(steps.get("settle", 2.0))
xdo("windowactivate", "--sync", wid)
xdo("windowfocus", "--sync", wid)
geo = dict(line.split("=", 1) for line in xdo("getwindowgeometry", "--shell", wid).stdout.split() if "=" in line)
W, H = int(geo.get("WIDTH", 800)), int(geo.get("HEIGHT", 600))
dlog("geometry", W, H)


def px(x, y):
    if isinstance(x, float) and x < 1 and isinstance(y, float) and y < 1:
        return int(x * W), int(y * H)
    return int(x), int(y)


step_list = steps["steps"]
exit_err = 0
early_exit = False
for i, s in enumerate(step_list):
    if proc.poll() is not None:
        early_rc = proc.returncode
        dlog(f"{i} gmsh exited rc={early_rc}")
        expected_quit = any(_is_quit_step(prev) for prev in step_list[:i])
        pending_required = any(_is_required_action(rem) for rem in step_list[i:])
        if early_rc != 0:
            early_exit = True
            exit_err = early_rc if early_rc > 0 else (128 - early_rc)
        elif not expected_quit and pending_required:
            # Exited cleanly before completing remaining requested actions (e.g. post-shot save)
            early_exit = True
            exit_err = 5
        break
    if "key" in s:
        if xdo("key", "--clearmodifiers", "--", s["key"], check_log=True).returncode != 0:
            exit_err = 7
            break
    elif "type" in s:
        if xdo("type", "--delay", 30, "--", s["type"], check_log=True).returncode != 0:
            exit_err = 7
            break
    elif "click" in s:
        x, y = px(*s["click"])
        if (
            xdo("mousemove", "--window", wid, "--", x, y, check_log=True).returncode != 0
            or xdo("click", s.get("button", 1), check_log=True).returncode != 0
        ):
            exit_err = 7
            break
    elif "drag" in s:
        (x0, y0), (x1, y1) = px(*s["drag"][:2]), px(*s["drag"][2:])
        mods = s.get("mods")
        ok_drag = xdo("mousemove", "--window", wid, "--", x0, y0, check_log=True).returncode == 0
        if ok_drag and mods:
            ok_drag = xdo("keydown", mods, check_log=True).returncode == 0
        if ok_drag:
            ok_drag = xdo("mousedown", s.get("button", 1), check_log=True).returncode == 0
        if ok_drag:
            for k in range(1, 9):
                xdo("mousemove", "--window", wid, "--", x0 + (x1 - x0) * k // 8, y0 + (y1 - y0) * k // 8)
                time.sleep(0.03)
            ok_drag = xdo("mouseup", s.get("button", 1), check_log=True).returncode == 0
        if mods:
            if xdo("keyup", mods, check_log=True).returncode != 0:
                ok_drag = False
        if not ok_drag:
            exit_err = 7
            break
    elif "scroll" in s:
        x, y = px(*s["scroll"])
        if (
            xdo("mousemove", "--window", wid, "--", x, y, check_log=True).returncode != 0
            or xdo("click", "--repeat", s.get("n", 1), 4 if s.get("dir", "up") == "up" else 5, check_log=True).returncode != 0
        ):
            exit_err = 7
            break
    elif "wait" in s:
        time.sleep(s["wait"])
    elif "shot" in s:
        time.sleep(0.3)
        shot_path = shot_dir / f"shot_{s['shot']}.png"
        ir = subprocess.run(["import", "-window", "root", str(shot_path)], capture_output=True, env=driver_env, **driver_kw)
        if ir.returncode != 0 or not shot_path.is_file() or shot_path.stat().st_size == 0:
            dlog(f"{i} shot failed ({s['shot']}): rc={ir.returncode}")
            exit_err = 4
    dlog(i, json.dumps(s))
    time.sleep(PAUSE)

teardown = "exited"
if proc.poll() is None:
    xdo("key", "--window", wid, "ctrl+q")
    time.sleep(1.0)
    if proc.poll() is None:
        teardown = "forced_sigterm"
        _signal_proc_group(proc, signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            teardown = "forced_sigkill"
            _signal_proc_group(proc, signal.SIGKILL)
            proc.wait()
    else:
        teardown = "clean"
final_rc = proc.wait()
dlog("gmsh rc", final_rc)
dlog("teardown", teardown)
if early_exit:
    dlog("early_exit", exit_err)
if _driver_log_fh is not None:
    _driver_log_fh.close()
if exit_err:
    sys.exit(exit_err)
terminated = teardown in ("forced_sigterm", "forced_sigkill")
if not terminated and final_rc != 0:
    sys.exit(final_rc if final_rc > 0 else (128 - final_rc))

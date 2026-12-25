"""Run one scripted OpenSCAD GUI session under Xvfb with xdotool.

usage: gui_driver.py SESSION OUTDIR --openscad BIN --gen GENDIR [--display :N]

The session starts in a fresh HOME and a fresh work folder holding copies of
GENDIR/models; it records screenshots (OUTDIR/shots/NN-name.png), every file the
session wrote in the work folder (OUTDIR/files/), OpenSCAD's settings file and its
stdout/stderr, and the captures the session asks for (OUTDIR/state/: clipboard contents
after the program's Copy actions, window titles, the widgets its accessibility interface reports).
It ends with File > Quit (discarding unsaved changes), so a gcov build writes its counters.

Each session has its own D-Bus session bus and accessibility (AT-SPI) bus, started as the
program's user; the program gets QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1, and a11y_dump.py, also run as
that user, reads the widget tree for ("tree", ...) captures.
"""

import argparse
import os
import secrets
import shutil
import stat
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nonet
import safeio

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gui_sessions import LIVE_SESSIONS, SESSIONS

W, H = 1280, 800
CLIP_MAX = 20_000_000
with open(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "a11y_dump.py")
) as _a11y_fh:
    A11Y_SOURCE = _a11y_fh.read()


def start_buses(root, run_as, env):
    """A D-Bus session bus and the AT-SPI bus for one session, as the program's user. Returns the
    processes and the bus address."""
    os.makedirs(f"{root}/bus", exist_ok=True)
    if run_as:
        os.chown(f"{root}/bus", run_as, run_as)
    addr = f"unix:path={root}/bus/session"
    kw = (
        {
            "user": run_as,
            "group": run_as,
            "extra_groups": [],
            "preexec_fn": nonet.install,
        }
        if run_as
        else {}
    )
    benv = dict(env, DBUS_SESSION_BUS_ADDRESS=addr)
    procs = [
        subprocess.Popen(
            [
                "dbus-daemon",
                "--session",
                "--nofork",
                "--nopidfile",
                f"--address={addr}",
            ],
            env=benv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **kw,
        )
    ]
    for _ in range(50):
        if os.path.exists(f"{root}/bus/session"):
            break
        time.sleep(0.1)
    procs.append(
        subprocess.Popen(
            ["/usr/libexec/at-spi-bus-launcher", "--launch-immediately"],
            env=benv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **kw,
        )
    )
    time.sleep(1.5)
    return procs, addr


def x_ready(display, xauth=None, timeout=30):
    env = {"DISPLAY": display, "PATH": "/usr/bin:/bin"}
    if xauth:
        env["XAUTHORITY"] = xauth
    t = time.time()
    while time.time() - t < timeout:
        if (
            subprocess.run(
                ["xdpyinfo"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            ).returncode
            == 0
        ):
            return True
        time.sleep(0.2)
    return False


class Driver:
    def __init__(self, args, out, xauth=None):
        self.args, self.out = args, out
        self.env = dict(os.environ, DISPLAY=args.display)
        if xauth:
            self.env["XAUTHORITY"] = xauth
        self.n = 0
        self.log = []
        self.base = set()
        self.win = None
        self.run_as = 0
        self.a11y_env = {}

    def x(self, *a, check=False):
        return subprocess.run(
            ["xdotool", *a], env=self.env, capture_output=True, text=True, check=check
        ).stdout.strip()

    def main_window(self, timeout=120):
        """The editor window ("<file> — OpenSCAD"); the welcome screen is titled "OpenSCAD"."""
        t = time.time()
        while time.time() - t < timeout:
            for w in self.x("search", "--onlyvisible", "--class", "openscad").split():
                if "— OpenSCAD" in self.x("getwindowname", w):
                    return w
            time.sleep(0.5)
        raise RuntimeError("no OpenSCAD main window")

    def any_window(self, timeout=120):
        t = time.time()
        while time.time() - t < timeout:
            for w in self.x("search", "--onlyvisible", "--class", "openscad").split():
                if self.x("getwindowname", w):
                    return w
            time.sleep(0.5)
        raise RuntimeError("no OpenSCAD window")

    def focus_main(self):
        w = self.win
        self.x("windowactivate", "--sync", w)
        self.x("windowfocus", "--sync", w)

    def windows(self):
        return set(self.x("search", "--onlyvisible", "--class", "openscad").split())

    def active(self):
        """The newest titled OpenSCAD window other than the main one (a dialog), or the
        main one. Popups (menus, completion lists, tooltips) have no title."""
        others = [
            w
            for w in self.windows()
            if w not in self.base and self.x("getwindowname", w)
        ]
        return max(others, key=int) if others else self.win

    def wait_dialog(self, timeout=8):
        """Wait for a new top-level window (dialog), focus it; True if one appeared."""
        t = time.time()
        while time.time() - t < timeout:
            a = self.active()
            if a != self.win:
                time.sleep(0.6)
                a = self.active()
                self.x("windowfocus", "--sync", a)
                return True
            time.sleep(0.25)
        return False

    def wait_main(self, timeout=10):
        t = time.time()
        while time.time() - t < timeout:
            if self.active() == self.win:
                return True
            time.sleep(0.25)
        return False

    def shot(self, name):
        self.n += 1
        p = f"{self.out}/shots/{self.n:02d}-{name}.png"
        subprocess.run(
            ["import", "-window", "root", p],
            env=self.env,
            capture_output=True,
            check=False,
        )

    def clip(self, name, kind="txt", clear=True):
        """Save the clipboard (text, or the PNG image the program offers) as state/NAME.KIND, then
        optionally replace it with a marker so a later capture cannot pick up stale content."""
        time.sleep(0.5)
        cmd = ["xclip", "-selection", "clipboard", "-o"] + (
            ["-t", "image/png"] if kind == "png" else []
        )
        p = subprocess.Popen(
            cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        timer = __import__("threading").Timer(15, p.kill)
        timer.start()
        data = p.stdout.read(
            CLIP_MAX
        )  # at most CLIP_MAX bytes: a capture cannot fill the disk
        p.kill()
        p.wait()
        timer.cancel()
        os.makedirs(f"{self.out}/state", exist_ok=True)
        with open(f"{self.out}/state/{name}.{kind}", "wb") as fh:
            fh.write(data)
        if clear:
            subprocess.Popen(
                ["xclip", "-selection", "clipboard", "-i"],
                env=self.env,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).communicate(b"<cleared>", timeout=15)

    def tree(self, name, scope):
        """The visible widgets in SCOPE (a11y_dump.py), read as the program's user over the
        session's bus; saved as state/tree-NAME.txt."""
        time.sleep(0.8)
        kw = (
            {
                "user": self.run_as,
                "group": self.run_as,
                "extra_groups": [],
                "preexec_fn": nonet.install,
            }
            if self.run_as
            else {}
        )
        try:
            # The script's text, read here: the grader's folders are not readable by the program's user.
            r = subprocess.run(
                ["/usr/bin/python3", "-I", "-c", A11Y_SOURCE, scope],
                env=self.a11y_env,
                capture_output=True,
                timeout=40,
                check=False,
                **kw,
            )
            data = r.stdout[:CLIP_MAX]
            if not data.strip():
                self.log.append(
                    f"tree {name}: empty (rc={r.returncode}) "
                    + r.stderr.decode("utf-8", "replace")
                    .strip()
                    .splitlines()[-1:][0][:200]
                    if r.stderr.strip()
                    else f"tree {name}: empty (rc={r.returncode})"
                )
        except subprocess.TimeoutExpired:
            data = b""
            self.log.append(f"tree {name}: timeout")
        os.makedirs(f"{self.out}/state", exist_ok=True)
        with open(f"{self.out}/state/tree-{name}.txt", "wb") as fh:
            fh.write(data)

    def titles(self, name):
        """The titles of the program's visible windows, sorted (dialogs and main windows)."""
        t = sorted({self.x("getwindowname", w) for w in self.windows()} - {""})
        os.makedirs(f"{self.out}/state", exist_ok=True)
        with open(f"{self.out}/state/{name}.txt", "w") as fh:
            fh.write("\n".join(t) + "\n")

    def run(self, ops, work):
        for op in ops:
            kind, *a = op
            if kind == "key":
                if self.active() != self.win:
                    self.x("windowfocus", "--sync", self.active())
                for k in a:
                    self.x("key", "--delay", "60", k)
                    time.sleep(0.25)
            elif kind == "mkey":  # keys sent after focusing the main window
                self.focus_main()
                for k in a:
                    self.x("key", "--delay", "60", k)
                    time.sleep(0.25)
            elif kind == "type":
                self.x("type", "--delay", "15", a[0])
                time.sleep(0.3)
            elif (
                kind == "menu"
            ):  # alt+<menu letter>, then accelerator letters, Return if asked
                self.focus_main()
                self.x("key", "alt+" + a[0])
                time.sleep(0.6)
                for k in a[1:]:
                    self.x("key", k)
                    time.sleep(0.4)
                time.sleep(0.4)
                # a menu still open (ambiguous letter, disabled item): close it
                popups = [
                    w
                    for w in self.windows() - self.base
                    if not self.x("getwindowname", w)
                ]
                if popups and self.active() == self.win:
                    self.log.append(f"menu left open after {a}")
                    self.x("key", "Escape")
                    self.x("key", "Escape")
                    self.x("key", "Escape")
            elif (
                kind == "dock"
            ):  # Window menu: Next, Previous, Jump To, then the dock toggles
                order = [
                    "Editor",
                    "Console",
                    "Customizer",
                    "Error Log",
                    "Animate",
                    "Font List",
                    "Color List",
                    "Viewport Control",
                ]
                self.focus_main()
                self.x("key", "alt+w")
                time.sleep(0.6)
                for _ in range(3 + order.index(a[0])):
                    self.x("key", "Down")
                    time.sleep(0.1)
                self.x("key", "Return")
                time.sleep(0.8)
            elif kind == "wait":
                time.sleep(a[0])
            elif kind == "shot":
                self.shot(a[0])
            elif kind == "click":
                x, y = a[0], a[1]
                btn = a[2] if len(a) > 2 else 1
                self.x("mousemove", "--sync", str(x), str(y))
                self.x("click", str(btn))
                time.sleep(0.4)
            elif kind == "dclick":
                self.x("mousemove", "--sync", str(a[0]), str(a[1]))
                self.x("click", "--repeat", "2", "--delay", "80", "1")
                time.sleep(0.4)
            elif kind == "drag":
                x1, y1, x2, y2 = a[:4]
                btn = a[4] if len(a) > 4 else 1
                self.x("mousemove", "--sync", str(x1), str(y1))
                self.x("mousedown", str(btn))
                for i in range(1, 11):
                    self.x(
                        "mousemove",
                        "--sync",
                        str(x1 + (x2 - x1) * i // 10),
                        str(y1 + (y2 - y1) * i // 10),
                    )
                    time.sleep(0.03)
                self.x("mouseup", str(btn))
                time.sleep(0.4)
            elif kind == "scroll":
                x, y, n = a
                self.x("mousemove", "--sync", str(x), str(y))
                self.x(
                    "click",
                    "--repeat",
                    str(abs(n)),
                    "--delay",
                    "50",
                    "4" if n > 0 else "5",
                )
                time.sleep(0.4)
            elif kind == "path":  # wait for a file dialog, replace the name and accept
                if not self.wait_dialog():
                    self.log.append(f"no dialog for {a[0]}")
                    continue
                self.log.append(
                    f"path {a[0]}: windows "
                    + "; ".join(
                        f"{w}={self.x('getwindowname', w)!r}"
                        for w in sorted(self.windows() - self.base)
                    )
                )
                self.x("key", "ctrl+a")
                self.x("type", "--delay", "10", a[0].replace("{WORK}", work))
                self.x("key", "Return")
                if not self.wait_main(8):  # e.g. an options dialog or a confirmation
                    self.x("key", "Return")
                    self.wait_main(6)
                time.sleep(0.8)
            elif kind == "dialog":  # wait for a dialog (and fail softly)
                if not self.wait_dialog(a[0] if a else 8):
                    self.log.append(f"no dialog at op {self.n}")
            elif kind == "gl":  # focus the 3D view by clicking an empty corner of it
                self.focus_main()
                self.x("mousemove", "--sync", "1260", "520")
                self.x("click", "1")
                time.sleep(0.3)
            elif (
                kind == "shell"
            ):  # edits in the submission's folder: as its user, never as root
                run_as = self.run_as if os.geteuid() == 0 else 0
                subprocess.run(
                    a[0].replace("{WORK}", work),
                    shell=True,
                    cwd=work,
                    timeout=60,
                    env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
                    check=False,
                    **(
                        {"user": run_as, "group": run_as, "extra_groups": []}
                        if run_as
                        else {}
                    ),
                )
            elif kind == "clip":  # ("clip", name[, "png"[, clear]])
                self.clip(
                    a[0],
                    a[1] if len(a) > 1 else "txt",
                    clear=bool(a[2]) if len(a) > 2 else True,
                )
            elif (
                kind == "editor"
            ):  # the editor's whole text: click into it, select all, copy
                self.focus_main()
                self.x("mousemove", "--sync", "450", "740")
                self.x("click", "1")
                time.sleep(0.3)
                self.x("key", "ctrl+a")
                self.x("key", "ctrl+c")
                self.clip(a[0])
            elif (
                kind == "console"
            ):  # ("console", name[, x, y]): the console's whole text
                self.focus_main()
                cx, cy = (a[1], a[2]) if len(a) > 2 else (1000, 700)
                self.x("mousemove", "--sync", str(cx), str(cy))
                self.x("click", "1")
                time.sleep(0.3)
                self.x("key", "ctrl+a")
                self.x("key", "ctrl+c")
                self.clip(
                    "console-" + a[0]
                )  # compared without timings, caches and backup files
            elif (
                kind == "dlgtext"
            ):  # the text of the dialog that has focus (AST, CSG tree, About)
                if self.active() != self.win:
                    self.x("windowfocus", "--sync", self.active())
                self.x("key", "ctrl+a")
                self.x("key", "ctrl+c")
                self.clip(a[0])
            elif kind == "titles":
                self.titles(a[0])
            elif (
                kind == "tree"
            ):  # ("tree", name, scope): the visible widgets (a11y_dump.py)
                self.tree(a[0], a[1])
            elif (
                kind == "openmenu"
            ):  # ("openmenu", letter[, keys...]): open a menu and leave it open
                self.focus_main()
                self.x("key", "alt+" + a[0])
                time.sleep(0.8)
                for k in a[1:]:
                    self.x("key", k)
                    time.sleep(0.5)
            elif kind == "close_dialog":  # Escape on whatever window has focus
                self.x("key", "Escape")
                time.sleep(0.5)
            else:
                raise ValueError(kind)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session")
    ap.add_argument("outdir")
    ap.add_argument("--openscad", default="/opt/openscad/bin/openscad")
    ap.add_argument("--gen", required=True)
    ap.add_argument("--display", default=":99")
    ap.add_argument("--uid", type=int, default=None)
    args = ap.parse_args()
    s = SESSIONS.get(args.session) or LIVE_SESSIONS[args.session]
    out = os.path.abspath(args.outdir)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(f"{out}/shots")
    # fixed paths, so files that record a path (recent files, settings) compare equal
    root = f"/tmp/gui/{args.session}"
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root)
    work, home = f"{root}/work", f"{root}/home"
    shutil.copytree(f"{args.gen}/models", work)
    for sub in ("imports", "params"):
        if os.path.isdir(f"{args.gen}/{sub}"):
            shutil.copytree(f"{args.gen}/{sub}", f"{root}/{sub}")
    for sub in ("Documents", ".config", ".local/share", ".cache"):
        os.makedirs(f"{home}/{sub}")
    if s.get("conf"):  # preset settings (INI text)
        os.makedirs(f"{home}/.config/OpenSCAD", exist_ok=True)
        with open(f"{home}/.config/OpenSCAD/OpenSCAD.conf", "w") as fh:
            fh.write(s["conf"])
    server_xauth = f"{out}/server.xauth"
    if os.path.exists(server_xauth):
        os.unlink(server_xauth)
    subprocess.run(
        [
            "xauth",
            "-q",
            "-f",
            server_xauth,
            "add",
            args.display,
            ".",
            secrets.token_hex(16),
        ],
        check=True,
    )
    os.chmod(server_xauth, 0o600)
    sub_xauth = f"{home}/.Xauthority"
    shutil.copyfile(server_xauth, sub_xauth)
    os.chmod(sub_xauth, 0o600)
    disp_num = args.display.lstrip(":")
    for lock_path in (f"/tmp/.X{disp_num}-lock", f"/tmp/.X11-unix/X{disp_num}"):
        try:
            if os.path.isdir(lock_path) and not os.path.islink(lock_path):
                shutil.rmtree(lock_path, ignore_errors=True)
            else:
                os.unlink(lock_path)
        except OSError:
            pass
    for _ in range(
        3
    ):  # the session's own authenticated X server, up and answering before the program starts
        xvfb = subprocess.Popen(
            [
                "Xvfb",
                args.display,
                "-screen",
                "0",
                f"{W}x{H}x24",
                "-auth",
                server_xauth,
                "-nolisten",
                "tcp",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if x_ready(args.display, server_xauth):
            break
        xvfb.kill()
        xvfb.wait()
    else:  # the grader's failure, not the program's
        with open(f"{out}/status", "w") as fh:
            fh.write(f"grader-error: X server {args.display} did not start\n")
        sys.exit(3)
    # Only what the program needs: nothing of the grader's environment (no credentials) reaches it.
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "DISPLAY": args.display,
        "XAUTHORITY": sub_xauth,
        "HOME": home,
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "OPENSCAD_FONT_PATH": "",
        "XDG_CONFIG_HOME": f"{home}/.config",
        "XDG_DATA_HOME": f"{home}/.local/share",
        "XDG_CACHE_HOME": f"{home}/.cache",
        "XDG_RUNTIME_DIR": f"{home}/.cache",
    }
    run_as = (
        (
            args.uid
            if args.uid is not None
            else int(os.environ.get("OPENSCAD_RUN_AS", "0"))
        )
        if os.geteuid() == 0
        else 0
    )
    if run_as:
        for dd, ds, fs in os.walk(root):
            for n in ds + fs:
                os.lchown(os.path.join(dd, n), run_as, run_as)
        os.chown(root, run_as, run_as)
        os.chmod(root, 0o700)
    buses, bus = start_buses(root, run_as, env)
    env.update(DBUS_SESSION_BUS_ADDRESS=bus, QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1")
    argv = [args.openscad] + [a.replace("{WORK}", work) for a in s.get("argv", [])]
    log = open(f"{out}/openscad.log", "w")  # noqa: SIM115
    before = {
        os.path.relpath(os.path.join(dd, f), work): os.stat(
            os.path.join(dd, f)
        ).st_mtime_ns
        for dd, _, fs in os.walk(work)
        for f in fs
    }
    try:
        p = subprocess.Popen(
            argv,
            cwd=work,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            **(
                {
                    "user": run_as,
                    "group": run_as,
                    "extra_groups": [],
                    "preexec_fn": nonet.install,
                }
                if run_as
                else {}
            ),
        )
    except OSError as e:  # the program cannot start: a failed session, not a hang
        log.close()
        for b in buses:
            b.kill()
        xvfb.terminate()
        with open(f"{out}/status", "w") as fh:
            fh.write(f"error: cannot start {argv[0]}: {e} rc=None\n")
        print(args.session, "error: cannot start", e)
        return
    d = Driver(args, out, xauth=server_xauth)
    d.run_as = run_as
    d.a11y_env = {
        k: env[k]
        for k in (
            "PATH",
            "DISPLAY",
            "XAUTHORITY",
            "HOME",
            "LC_ALL",
            "LANG",
            "XDG_RUNTIME_DIR",
            "DBUS_SESSION_BUS_ADDRESS",
        )
    }
    status = "ok"
    try:
        for op in s.get("before_main", []):  # e.g. the welcome screen
            w = d.any_window()
            d.x("windowfocus", "--sync", w)
            time.sleep(1)
            d.run([op], work)
        d.win = d.main_window()
        time.sleep(1)
        d.base = d.windows()  # the main window and its helper windows
        d.x("windowsize", d.win, str(W), str(H))
        d.x("windowmove", d.win, "0", "0")
        time.sleep(s.get("startup", 4))
        d.focus_main()
        d.run(s["ops"], work)
        d.shot("end")
        # quit: close menus and dialogs, File > Quit, answer "Discard" to unsaved changes
        for _ in range(4):
            if d.active() == d.win:
                break
            d.x("key", "Escape")
            time.sleep(0.5)
        d.focus_main()
        d.x("key", "Escape")
        d.x("key", "ctrl+q")
        for _ in range(4):
            try:
                p.wait(4)
                break
            except subprocess.TimeoutExpired:
                d.shot("quit-question")
                d.x("key", "Tab")  # Save All (default) -> Discard
                d.x("key", "space")
        else:
            status = "killed"
    except Exception as e:  # noqa: BLE001
        status = f"error: {e}"
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
        status = status if status != "ok" else "killed"
    for b in buses:
        b.kill()
    xvfb.terminate()
    try:
        os.unlink(server_xauth)
    except OSError:
        pass
    if status == "ok" and p.returncode != 0:
        status = f"exit {p.returncode}"
    # files the session wrote, read as the program's user (its folders may hold links it planted)
    snap = safeio.snapshot(work, uid=run_as)
    changed = [
        f
        for f, (_, mtime, kind) in snap.items()
        if kind == stat.S_IFREG and before.get(os.path.relpath(f, work)) != mtime
    ]
    conf = f"{home}/.config/OpenSCAD/OpenSCAD.conf"
    # Read OpenSCAD.conf FIRST so large workspace exports cannot starve it via MAX_TOTAL_READ.
    got = safeio.read_files([conf] + changed, uid=run_as)
    for full in changed:
        if got.get(full) is not None:
            dst = f"{out}/files/{os.path.relpath(full, work)}"
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as fh:
                fh.write(got[full])
    if got.get(conf) is not None:
        with open(f"{out}/OpenSCAD.conf", "wb") as fh:
            fh.write(got[conf])
    with open(f"{out}/status", "w") as fh:
        fh.write(f"{status} rc={p.returncode}\n" + "\n".join(d.log) + "\n")
    log.close()
    shutil.rmtree(root, ignore_errors=True)
    print(args.session, status, p.returncode)


if __name__ == "__main__":
    main()

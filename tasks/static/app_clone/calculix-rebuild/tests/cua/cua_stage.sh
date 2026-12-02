#!/usr/bin/env bash
# CUA stage: prepares the models and the folders the agent works in, then runs cua_verifier.py
# from the Computer1 venv. Exit 0: /logs/verifier/ux/reward.json holds the CUA reward. Exit
# non-zero: grader failure (the trial errors). A submission that does not start is a 0, not a
# grader failure: the agent reports it and the judge fails the criteria.
#
# Display isolation: this script starts the desktop X server (:1) itself, before Computer1 (which
# reuses an existing :1), without TCP and without the abstract socket, and makes its socket file
# root-only: only root's clients (Computer1, XFCE, the reference, Xephyr) can connect. The submission
# gets its own nested X server (Xephyr :2, a window on the desktop titled "SUBMISSION display").
# A watchdog also lists the desktop's clients (X-Resource PIDs, from the kernel's peer credentials)
# every two seconds; a client owned by the submission's user voids the CUA stage (reward 0).
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
UX=/logs/verifier/ux
mkdir -p "$UX" && chmod 700 "$UX"   # holds the rubric trajectory; root only
rm -rf /cua && mkdir -p /cua/models /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/bin
cp /data/examples/result.frd /data/examples/geometry.fbd /cua/models/
cp /cua/models/* /cua/sub/; cp /cua/models/* /cua/ref/
chmod 644 /cua/models/* /cua/sub/* /cua/ref/*   # /data is root-only: the copies keep its 0600 otherwise
# /cua/sub: root-owned, world-writable and sticky. With the kernel's protected_symlinks (recorded
# below), root never follows a link the submission's user plants there (e.g. to /cua/ref).
chown root:root /cua/sub && chmod 1777 /cua/sub && chown -R 10001:10001 /cua/home-sub
echo "protected_symlinks=$(cat /proc/sys/fs/protected_symlinks 2>/dev/null || echo unknown)" > "$UX/isolation.txt"
chmod 700 /cua/ref /cua/home-ref   # the reference's files: not readable by the submission's user
# Launchers. cgx reads its command line from the terminal it was started in, so each program opens
# with its own xterm. The submission runs as the agent's user, with nothing of this environment (no
# credentials), on the nested display; the reference on the desktop with its own empty home.
cat > /cua/bin/run-submission <<'EOF'
#!/bin/sh
cd "${PWD:-/cua/sub}"
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY="${DISPLAY:-:1}" Xephyr :2 -screen 790x880 -title "SUBMISSION display" -nolisten tcp -noreset \
    >/tmp/xephyr.log 2>&1 &
  for i in $(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.5; done
  DISPLAY="${DISPLAY:-:1}" xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1
fi
exec setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 \
  HOME=/cua/home-sub LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 \
  xterm -geometry 100x14+0+640 -T "SUBMISSION terminal" -e /app/rebuild/bin/cgx "$@"
EOF
cat > /cua/bin/run-reference <<'EOF'
#!/bin/sh
cd "${PWD:-/cua/ref}"
exec env -i PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" HOME=/cua/home-ref LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  xterm -geometry 100x14+800+640 -T "REFERENCE terminal" -e /opt/gold/bin/cgx "$@"
EOF
cat > /cua/bin/run-submission-ccx <<'EOF'
#!/bin/sh
exec setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin HOME=/cua/home-sub \
  LC_ALL=C.UTF-8 OMP_NUM_THREADS=1 /app/rebuild/bin/ccx "$@"
EOF
cat > /cua/bin/run-reference-ccx <<'EOF'
#!/bin/sh
exec env -i PATH=/usr/bin:/bin HOME=/cua/home-ref LC_ALL=C.UTF-8 OMP_NUM_THREADS=1 /opt/gold/bin/ccx "$@"
EOF
# Named screenshots of the whole desktop (both programs side by side) for the judge: the agent
# calls `/cua/bin/shot <criterion_id>-<label>` after each state it compares. Only this script writes
# /cua/shots (root only); cua_verifier.py moves them into each session's folder and shows the judge
# each criterion's own shots.
mkdir -p /cua/shots && chmod 700 /cua/shots
cat > /cua/bin/shot <<'EOF'
#!/bin/sh
case "$1" in
  *[!a-z0-9_-]*|"") echo "usage: shot <criterion_id>-<label> (lower-case letters, digits, _ and -)" >&2; exit 2;;
esac
f=/cua/shots/$1.png; n=2
while [ -e "$f" ]; do f=/cua/shots/$1-$n.png; n=$((n+1)); done   # a repeated name gets a suffix
DISPLAY=:1 import -window root "$f" 2>/dev/null || { echo "screenshot failed" >&2; exit 1; }
echo "saved $f"
EOF
# Exact pointer and key input in one program's graphics window, at window-relative pixels, so the
# same pick or menu lands on the same spot in both programs:
#   /cua/bin/at sub|ref STEP...   with STEP one of  move:X,Y  key:K  click:B  down:B  up:B
#                                 sleep:SEC  shot:<criterion_id>-<label>
cat > /cua/bin/at <<'EOF'
#!/usr/bin/env python3
"""at sub|ref STEP...: input to that program's cgx graphics window at window-relative pixels.
STEP: move:X,Y  key:K  type:TEXT  click:B  down:B  up:B  drag:B:X1,Y1:X2,Y2  sleep:SEC
      shot:<criterion_id>-<label> (the whole desktop, as /cua/bin/shot)"""
import os, subprocess, sys, tempfile, time
if len(sys.argv) < 3 or sys.argv[1] not in ("sub", "ref"):
    sys.exit(__doc__)
tools = tempfile.mkdtemp(prefix="at-")          # root-only cwd and HOME for xdotool
env = {"PATH": "/usr/bin:/bin", "HOME": tools, "DISPLAY": ":2" if sys.argv[1] == "sub" else ":1"}
def xdo(*a):
    return subprocess.run(["xdotool", *map(str, a)], env=env, cwd=tools, capture_output=True, text=True)
wins = [w for w in xdo("search", "--onlyvisible", "--name", "^CalculiX GraphiX").stdout.split() if w]
if not wins:
    sys.exit(f"no cgx graphics window on the {sys.argv[1]} display")
win = wins[-1]
def move(x, y):
    xdo("mousemove", "--window", win, int(x), int(y))
for step in sys.argv[2:]:
    op, _, arg = step.partition(":")
    if op == "move":
        move(*arg.split(","))
    elif op == "key":
        xdo("key", arg)
    elif op == "type":
        xdo("type", "--delay", 20, arg)
    elif op in ("click", "down", "up"):
        xdo({"click": "click", "down": "mousedown", "up": "mouseup"}[op], arg)
    elif op == "drag":
        b, p1, p2 = arg.split(":")
        (x1, y1), (x2, y2) = [tuple(map(int, p.split(","))) for p in (p1, p2)]
        move(x1, y1); xdo("mousedown", b)
        for t in range(1, 11):
            move(x1 + (x2 - x1) * t // 10, y1 + (y2 - y1) * t // 10); time.sleep(0.05)
        xdo("mouseup", b)
    elif op == "sleep":
        time.sleep(float(arg))
    elif op == "shot":
        time.sleep(0.5)
        r = subprocess.run(["/cua/bin/shot", arg], capture_output=True, text=True)
        print((r.stdout + r.stderr).strip())
    else:
        sys.exit(f"unknown step {step}\n{__doc__}")
    time.sleep(0.15)
g = " ".join(xdo("getwindowgeometry", win).stdout.split())
print(f"done in window {win}: {g}")
EOF
chmod 755 /cua/bin/*
python3 "$here/make_models.py" /cua/models || { echo "model generation failed" >&2; exit 1; }
cp -n /cua/models/* /cua/sub/; cp -n /cua/models/* /cua/ref/; chmod 644 /cua/sub/* /cua/ref/*
# The desktop X server, as Computer1 would start it (cua_config.json's desktop size), locked down.
W=$(python3 -c "import json;c=json.load(open('$here/cua_config.json'));print(c['desktop_width'])")
H=$(python3 -c "import json;c=json.load(open('$here/cua_config.json'));print(c['desktop_height'])")
# The submission's user ran earlier (build, batch and GUI grading): nothing it may have left in the
# shared X folders is reused. Its processes are gone (verify.py kills them before this stage).
pkill -KILL -u 10001 2>/dev/null; pkill -KILL -x Xvfb 2>/dev/null; pkill -KILL -x Xephyr 2>/dev/null; sleep 1
if [ -L /tmp/.X11-unix ] || { [ -e /tmp/.X11-unix ] && [ "$(stat -c %u /tmp/.X11-unix)" != 0 ]; }; then
  rm -rf /tmp/.X11-unix
fi
mkdir -p /tmp/.X11-unix && chown root:root /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
rm -rf /tmp/.X11-unix/X1 /tmp/.X11-unix/X2 /tmp/.X1-lock /tmp/.X2-lock /tmp/xvfb-desktop.log /tmp/xephyr.log
# Xvfb keeps the desktop's framebuffer in a file: in a new root-only folder, not /var/tmp
fb=$(mktemp -d /run/cua-fb.XXXXXX) && chmod 700 "$fb"
setsid nohup Xvfb :1 -screen 0 "${W}x${H}x24" -fbdir "$fb" -nolisten tcp -nolisten local \
  >> /tmp/xvfb-desktop.log 2>&1 < /dev/null &
for i in $(seq 1 40); do [ -S /tmp/.X11-unix/X1 ] && break; sleep 0.25; done
[ -S /tmp/.X11-unix/X1 ] && [ "$(stat -c %u /tmp/.X11-unix/X1)" = 0 ] \
  || { echo "the desktop display did not start as root" >&2; exit 1; }
chmod 700 /tmp/.X11-unix/X1 || { echo "cannot lock the desktop display" >&2; exit 1; }
for i in $(seq 1 20); do [ -e "$fb/Xvfb_screen0" ] && break; sleep 0.25; done
chmod 600 "$fb/Xvfb_screen0" 2>/dev/null || true
# Watchdog: any client of the desktop display owned by the submission's user.
rm -f "$UX/display_violation.log"
(
  while sleep 2; do
    for pid in $(DISPLAY=:1 xrestop -b -m 1 2>/dev/null | sed -n 's/.*( PID: *\([0-9]*\) ).*/\1/p'); do
      if [ "$(stat -c %u /proc/$pid 2>/dev/null)" = 10001 ]; then
        echo "$(date -u +%T) pid $pid $(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | cut -c1-200)" >> "$UX/display_violation.log"
      fi
    done
  done
) &
watchdog=$!
export NO_PROXY="127.0.0.1,localhost,::1${NO_PROXY:+,$NO_PROXY}" no_proxy="127.0.0.1,localhost,::1${no_proxy:+,$no_proxy}"
/opt/cua-venv/bin/python "$here/cua_verifier.py" --config "$here/cua_config.json" --out-dir "$UX"
rc=$?
# Computer1 writes each step's full model request (all screenshots inlined) to episode-*/debug.json and
# prompt.txt: about 10 GB per run, too large for the trial archive. The screenshots, trajectories,
# reports and verdicts stay.
find "$UX" -path '*/episode-*' \( -name debug.json -o -name prompt.txt \) -delete 2>/dev/null
cp /cua/models/params.json "$UX/params.json" 2>/dev/null   # with the batches: lets --report re-judge the run
kill $watchdog 2>/dev/null
pkill -KILL -u 10001 2>/dev/null; pkill -f "Xephyr :2" 2>/dev/null
if [ $rc = 0 ] && [ -s "$UX/display_violation.log" ]; then
  echo '{"reward": 0.0, "voided": "the submission connected to the desktop display (see display_violation.log)"}' > "$UX/reward.json"
  echo "[cua] voided: the submission connected to the desktop display" >&2
fi
exit $rc

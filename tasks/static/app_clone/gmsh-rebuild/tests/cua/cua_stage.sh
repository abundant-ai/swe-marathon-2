#!/usr/bin/env bash
# CUA stage: prepares the models, the folders and the desktop the explorer works in, then runs the
# shared CUA verifier (cua-verify, from this repository's cua/ package): an explorer operates the
# submission and the reference side by side, one session per file in sessions/, and a judge grades
# each criterion from the saved screenshots, the action timeline and the output of /cua/bin/inspect.
# Exit 0: /logs/verifier/ux/reward.json holds the CUA reward. Exit non-zero: grader failure (the
# trial errors). A submission that does not start is a 0, not a grader failure: the screenshots
# show it and the judge fails the criteria.
#
# Display isolation: this script starts the desktop X server (:1) itself, without TCP and without
# the abstract socket, and makes its socket file root-only: only root's clients (the explorer's
# tools, XFCE, the reference, Xephyr) can connect. The submission
# gets its own nested X server (Xephyr :2, a window on the desktop titled "SUBMISSION display").
# A watchdog also lists the desktop's clients (X-Resource PIDs, from the kernel's peer credentials)
# every two seconds; a client owned by the submission's user voids the CUA stage (reward 0).
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
UX=/logs/verifier/ux
W=1680; H=950                       # the desktop: both programs side by side
mkdir -p "$UX" && chmod 700 "$UX"   # holds the rubric trajectory; root only
rm -rf /cua && mkdir -p /cua/models /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/bin /cua/api-sub /cua/api-ref
install -m 644 "$here/../verifier/nonet.py" /cua/bin/nonet.py
# Stage stock gmsh.py alongside each side's libgmsh.so.4.15 so interactive Python API sessions
# load the submission's library through stock gmsh.py without exposing /data or /opt/gold.
install -m 644 /data/api/gmsh.py /cua/api-sub/gmsh.py
ln -sfn /app/rebuild/lib/libgmsh.so.4.15 /cua/api-sub/libgmsh.so.4.15
chmod 755 /cua/api-sub
install -m 644 /data/api/gmsh.py /cua/api-ref/gmsh.py
ln -sfn /opt/gold/lib/libgmsh.so.4.15 /cua/api-ref/libgmsh.so.4.15
chmod 700 /cua/api-ref
T=/data/tree/tutorials
# This trial's models (a STEP bracket, a parametric heat sink, a cantilever's transient results, a
# script with an error), built now by the gold Gmsh with dimensions and values drawn per trial: none
# of them is in the agent's image. params.json (the values the rubric's steps use) stays root-only.
python3 -I "$here/make_models.py" /opt/gold/bin/gmsh /cua/models > "$UX/make_models.log" 2>&1 \
  || { echo "[cua] building the models failed (see make_models.log)" >&2; exit 1; }
mv /cua/models/params.json "$UX/params.json"
cp "$T/t1.geo" /cua/models/phys.geo   # a 2D plate model: the physical-groups criterion appends to it
: > /cua/models/new.geo
chmod 644 /cua/models/*   # /data is root-only: the copies keep its 0600 otherwise
# /cua/sub: root-owned, world-writable and sticky. With the kernel's protected_symlinks (recorded
# below), root never follows a link the submission's user plants there (e.g. to /cua/ref).
chown root:root /cua/sub && chmod 1777 /cua/sub && chown 10001:10001 /cua/home-sub
echo "protected_symlinks=$(cat /proc/sys/fs/protected_symlinks 2>/dev/null || echo unknown)" > "$UX/isolation.txt"
chmod 700 /cua/ref /cua/home-ref   # the reference's files: not readable by the submission's user
# Launchers. Each program opens with a terminal that shows what Gmsh prints. The submission runs as
# the agent's user, with nothing of this environment (no credentials), on the nested display; the
# reference on the desktop with its own empty home. Each starts its program detached and returns at
# once: a program that kept the caller's output open would hold the explorer's command until it
# timed out.
cat > /cua/bin/run-submission <<'X'
#!/bin/sh
cd /cua/sub || exit 1
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY="${DISPLAY:-:1}" Xephyr :2 -screen 830x930 -dpi 96 -title "SUBMISSION display" -no-host-grab -nolisten tcp -noreset \
    >/logs/verifier/ux/desktop/xephyr.log 2>&1 &
  for i in $(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.5; done
  printf 'Xft.dpi: 96\nXft.hintstyle: hintnone\nXft.rgba: none\n' | DISPLAY=:2 xrdb -merge >/dev/null 2>&1 || true
  DISPLAY="${DISPLAY:-:1}" xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1
fi
# no network for the submission: a network namespace where user namespaces work, else seccomp nonet.py
NS=""
if setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-current-user --net -- true 2>/dev/null; then
  NS="unshare --user --map-current-user --net --"
elif setpriv --reuid=10001 --regid=10001 --clear-groups python3 -I /cua/bin/nonet.py true 2>/dev/null; then
  NS="python3 -I /cua/bin/nonet.py"
elif ! { iptables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null && ip6tables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null; }; then
  echo "refused: the submission's network cannot be cut here" >&2; exit 1
fi
setsid setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 \
  HOME=/cua/home-sub TMPDIR=/cua/home-sub LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 \
  xterm -geometry 110x12+0+740 -T "SUBMISSION terminal" -e /app/rebuild/bin/gmsh "$@" >/dev/null 2>&1 </dev/null &
echo "started the submission in /cua/sub: $*"
X
cat > /cua/bin/run-reference <<'X'
#!/bin/sh
cd /cua/ref || exit 1
setsid env -i PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" HOME=/cua/home-ref TMPDIR=/cua/home-ref LC_ALL=C.UTF-8 \
  LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 \
  xterm -geometry 110x12+840+740 -T "REFERENCE terminal" -e /opt/gold/bin/gmsh "$@" >/dev/null 2>&1 </dev/null &
# its main window goes to the right half, at the size it opened with: both programs then draw in
# windows of the same size without the explorer moving or resizing anything
( for i in $(seq 1 60); do
    w=$(DISPLAY="${DISPLAY:-:1}" xdotool search --name '^Gmsh - ' 2>/dev/null)
    [ -n "$w" ] && { for x in $w; do DISPLAY="${DISPLAY:-:1}" xdotool windowmove "$x" 845 0; done; break; }
    sleep 0.5
  done ) >/dev/null 2>&1 </dev/null &
echo "started the reference in /cua/ref: $*"
X
cat > /cua/bin/run-submission-py <<'X'
#!/bin/sh
cd /cua/sub || exit 1
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY="${DISPLAY:-:1}" Xephyr :2 -screen 830x930 -dpi 96 -title "SUBMISSION display" -no-host-grab -nolisten tcp -noreset \
    >/logs/verifier/ux/desktop/xephyr.log 2>&1 &
  for i in $(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.5; done
  printf 'Xft.dpi: 96\nXft.hintstyle: hintnone\nXft.rgba: none\n' | DISPLAY=:2 xrdb -merge >/dev/null 2>&1 || true
  DISPLAY="${DISPLAY:-:1}" xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1
fi
NS=""
if setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-current-user --net -- true 2>/dev/null; then
  NS="unshare --user --map-current-user --net --"
elif setpriv --reuid=10001 --regid=10001 --clear-groups python3 -I /cua/bin/nonet.py true 2>/dev/null; then
  NS="python3 -I /cua/bin/nonet.py"
elif ! { iptables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null && ip6tables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null; }; then
  echo "refused: the submission's network cannot be cut here" >&2; exit 1
fi
setsid setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 \
  HOME=/cua/home-sub TMPDIR=/cua/home-sub PYTHONPATH=/cua/api-sub PYTHONDONTWRITEBYTECODE=1 \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 \
  xterm -geometry 110x12+0+740 -T "SUBMISSION terminal" -e python3 -u "$@" >/dev/null 2>&1 </dev/null &
echo "started the submission Python API script in /cua/sub: $*"
X
cat > /cua/bin/run-reference-py <<'X'
#!/bin/sh
cd /cua/ref || exit 1
setsid env -i PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" HOME=/cua/home-ref TMPDIR=/cua/home-ref \
  PYTHONPATH=/cua/api-ref PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 \
  xterm -geometry 110x12+840+740 -T "REFERENCE terminal" -e python3 -u "$@" >/dev/null 2>&1 </dev/null &
( for i in $(seq 1 60); do
    w=$(DISPLAY="${DISPLAY:-:1}" xdotool search --name '^Gmsh( - |$)' 2>/dev/null)
    [ -n "$w" ] && { for x in $w; do DISPLAY="${DISPLAY:-:1}" xdotool windowmove "$x" 845 0; done; break; }
    sleep 0.5
  done ) >/dev/null 2>&1 </dev/null &
echo "started the reference Python API script in /cua/ref: $*"
X
# Stops both programs (and their terminals).
cat > /cua/bin/stop-all <<'X'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null
# the reference and its terminal, by the start of their command lines: a pattern that matched
# anywhere would also kill the caller's shell when its command names them
pkill -KILL -f '^/opt/gold/bin/gmsh( |$)' 2>/dev/null
pkill -KILL -f '^python3 -u select_api\.py' 2>/dev/null
pkill -KILL -f '^xterm .*-T REFERENCE terminal ' 2>/dev/null
sleep 1; echo "stopped"
X
# One drag, done the same way in either program: press, a pause, the movement in ten steps, a
# pause, release (about two seconds). A fast drag loses part of its movement, and not the same
# part in the two programs (the reference sits under the window manager, the submission on its
# nested display), which would show as a difference between them.
cat > /cua/bin/drag <<'X'
#!/bin/sh
[ $# -ge 4 ] || { echo "usage: /cua/bin/drag X1 Y1 X2 Y2 [BUTTON]   (BUTTON: 1 left, 2 middle, 3 right)" >&2; exit 2; }
for v in "$1" "$2" "$3" "$4" "${5:-1}"; do
  case $v in ''|*[!0-9]*) echo "drag: whole pixel coordinates and a button number, got '$v'" >&2; exit 2;; esac
done
export DISPLAY="${DISPLAY:-:1}"
b=${5:-1}; n=10
xdotool mousemove "$1" "$2"; sleep 0.4
xdotool mousedown "$b"; sleep 0.3
i=1
while [ $i -le $n ]; do
  xdotool mousemove $(( $1 + ($3 - $1) * i / n )) $(( $2 + ($4 - $2) * i / n )); sleep 0.08
  i=$((i + 1))
done
sleep 0.3; xdotool mouseup "$b"; sleep 0.3
echo "dragged button $b from $1,$2 to $3,$4"
X
# Clean state for a session (run before each one, and before a retry): both programs stopped, the
# working folders back to this trial's models and both homes empty, so nothing a session wrote or
# saved (files, Gmsh's own option files) reaches the next. Entries the submission's user left in
# /cua/sub are removed without following links.
cat > /cua/bin/reset <<'X'
#!/bin/sh
/cua/bin/stop-all >/dev/null 2>&1
for d in /cua/sub /cua/ref /cua/home-sub /cua/home-ref; do
  find "$d" -mindepth 1 -xdev -delete || exit 1
done
cp /cua/models/* /cua/sub/ && cp /cua/models/* /cua/ref/ || exit 1
chmod 644 /cua/sub/* /cua/ref/*
chown 10001:10001 /cua/sub/*   # the programs rewrite their input files (Geometry > Add appends to new.geo)
X
# File inspection for the agent: the submission's files are never read by root's tools. Named files
# under /cua/{sub,ref,models} are opened via dir_fd + O_NOFOLLOW, copied into a private folder
# (in /cua/inspect: root's, not listable), and tools (including full-file `numdiff`) run there as
# uid 10002, so the submission's live processes (uid 10001) can neither read the reference's copies
# nor touch the tool.
mkdir -p /cua/inspect && chown root:root /cua/inspect && chmod 711 /cua/inspect
install -m 755 "$here/inspect_tool.py" /cua/bin/inspect
chmod 755 /cua/bin/run-submission /cua/bin/run-reference /cua/bin/run-submission-py /cua/bin/run-reference-py /cua/bin/stop-all /cua/bin/drag /cua/bin/reset
/cua/bin/reset || { echo "[cua] cannot prepare the working folders" >&2; exit 1; }
# The desktop X server, locked down.
# The submission's user ran earlier (build and case grading): nothing it may have left in the
# shared X folders is reused. Its processes are gone (verify.py kills them before this stage).
pkill -KILL -u 10001 2>/dev/null; pkill -KILL -x Xvfb 2>/dev/null; pkill -KILL -x Xephyr 2>/dev/null; sleep 1
if [ -L /tmp/.X11-unix ] || { [ -e /tmp/.X11-unix ] && [ "$(stat -c %u /tmp/.X11-unix)" != 0 ]; }; then
  rm -rf /tmp/.X11-unix
fi
mkdir -p /tmp/.X11-unix && chown root:root /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
rm -rf /tmp/.X11-unix/X1 /tmp/.X11-unix/X2 /tmp/.X1-lock /tmp/.X2-lock
# Nothing the submission's user left at the top of /tmp stays (a file or link placed where the
# desktop session keeps its sockets would stop it from starting), and the desktop's own logs go
# to a root-only folder, not to fixed names in /tmp.
find /tmp -mindepth 1 -maxdepth 1 ! -user root -exec rm -rf {} + 2>/dev/null
LOGS="$UX/desktop"; mkdir -p "$LOGS"
# Xvfb keeps the desktop's framebuffer in a file: in a new root-only folder, not /var/tmp
fb=$(mktemp -d /run/cua-fb.XXXXXX) && chmod 700 "$fb"
setsid nohup Xvfb :1 -screen 0 "${W}x${H}x24" -dpi 96 -fbdir "$fb" -nolisten tcp -nolisten local \
  >> "$LOGS/xvfb.log" 2>&1 < /dev/null &
for i in $(seq 1 40); do [ -S /tmp/.X11-unix/X1 ] && break; sleep 0.25; done
[ -S /tmp/.X11-unix/X1 ] && [ "$(stat -c %u /tmp/.X11-unix/X1)" = 0 ] \
  || { echo "the desktop display did not start as root" >&2; exit 1; }
chmod 700 /tmp/.X11-unix/X1 || { echo "cannot lock the desktop display" >&2; exit 1; }
for i in $(seq 1 20); do [ -e "$fb/Xvfb_screen0" ] && break; sleep 0.25; done
chmod 600 "$fb/Xvfb_screen0" 2>/dev/null || true
# The desktop session (window manager, title bars), without its panel.
DISPLAY=:1 setsid nohup startxfce4 >> "$LOGS/xfce4.log" 2>&1 < /dev/null &
for i in $(seq 1 40); do DISPLAY=:1 wmctrl -m >/dev/null 2>&1 && break; sleep 0.5; done
DISPLAY=:1 wmctrl -m >/dev/null 2>&1 || { echo "the desktop session did not start" >&2; exit 1; }
sleep 2; pkill -f xfce4-panel 2>/dev/null || true
# Watchdog: any client of the desktop display owned by the submission's user.
rm -f "$UX/display_violation.log"
(
  while sleep 2; do
    xr=$(DISPLAY=:1 xrestop -b -m 1 2>/dev/null)
    for pid in $(printf '%s\n' "$xr" | sed -n 's/.*( PID: *\([0-9]*\) ).*/\1/p'); do
      if [ "$(stat -c %u /proc/$pid 2>/dev/null)" = 10001 ]; then
        echo "$(date -u +%T) pid $pid $(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | cut -c1-200)" >> "$UX/display_violation.log"
        # first sighting of this process: what it is and how it got there (for diagnosing)
        if ! grep -q "^== pid $pid " "$UX/display_violation_detail.log" 2>/dev/null; then
          {
            echo "== pid $pid $(date -u +%T)"
            echo "env: $(tr '\0' '\n' < /proc/$pid/environ 2>/dev/null | grep -E '^(DISPLAY|XAUTHORITY|HOME)=' | tr '\n' ' ')"
            echo "netns: $(readlink /proc/$pid/ns/net) (root: $(readlink /proc/1/ns/net))"
            echo "socket X1: $(stat -c '%U %a' /tmp/.X11-unix/X1 2>&1)"
            p=$pid; for i in 1 2 3 4 5 6; do
              p=$(awk '/^PPid:/{print $2}' /proc/$p/status 2>/dev/null); [ -n "$p" ] && [ "$p" != 0 ] || break
              echo "parent $p uid $(stat -c %u /proc/$p 2>/dev/null): $(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | cut -c1-200)"
            done
            printf '%s\n' "$xr" | grep -B2 -A12 "PID: *$pid " | head -30
            ls -l /proc/$pid/fd 2>/dev/null | grep socket | head
          } >> "$UX/display_violation_detail.log" 2>&1
        fi
      fi
    done
  done
) &
watchdog=$!
export NO_PROXY="127.0.0.1,localhost,::1${NO_PROXY:+,$NO_PROXY}" no_proxy="127.0.0.1,localhost,::1${no_proxy:+,$no_proxy}"
[ -z "${SSL_CERT_FILE:-}" ] && [ -f /etc/ssl/certs/ca-certificates.crt ] && export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
# The explorer's shell commands: the submission starts only through its launcher, and its files are
# read only through /cua/bin/inspect (no links followed, a user of its own), never by root's tools.
# The judge reads the output of an inspect command run on its own, and of no other command.
# A criterion the explorer did not manage to show (the judge's "insufficient evidence", as opposed
# to a defect it saw) gets one more session from a clean state.
READERS='diff|cmp|cat|head|tail|less|more|identify|convert|compare|magick|display|file|strings|xxd|od|hexdump|md5sum|sha256sum|wc|grep|egrep|awk|sed|python3?|perl|feh|eog|gs|h5dump'
cd /cua
DISPLAY=:1 ANTHROPIC_API_KEY="${GMSH_CUA_API_KEY:?GMSH_CUA_API_KEY is not set}" /opt/cua-venv/bin/cua-verify run \
  --rubric "$here/sessions" --context-file "$here/context.md" --params "$UX/params.json" \
  --out-dir "$UX" --target-kind desktop --display :1 --width "$W" --height "$H" \
  --reset-cmd /cua/bin/reset --enable-bash \
  --block-pattern '/app/rebuild|rebuild/bin::refused: start the submission with /cua/bin/run-submission' \
  --block-pattern "^(?=[\\s\\S]*(/cua/sub|sub/))[\\s\\S]*(?<!/cua/bin/inspect )(?<![\\w/.-])($READERS)(?![\\w/.-])::refused: read files under /cua/sub with /cua/bin/inspect TOOL FILE... (e.g. /cua/bin/inspect diff /cua/sub/out.msh /cua/ref/out.msh)" \
  --judge-bash-output '^\s*/cua/bin/inspect (?:[^;&|<>`$\x27\n\r]|\x27[^\x27;&|<>`\n\r]*\x27)+$' \
  --evidence-reruns 1 \
  --explorer-model anthropic:claude-opus-5-5 --judge-model anthropic:claude-opus-5-5 \
  --judge-concurrency 8 \
  --timeout-s 2700 --infra-retries 5 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
  --trace-name swem2.gmsh-rebuild.test_accuracy.jugde.cua_rubric
rc=$?
kill $watchdog 2>/dev/null
pkill -KILL -u 10001 2>/dev/null; pkill -f "Xephyr :2" 2>/dev/null
# Keep the screenshots that are evidence (every saved shot and every screenshot a judge was shown)
# and drop the other per-action screenshots: a full run takes about 4,000 of them, near 1 GB. Then
# pack the session folders (screenshots, evidence, trajectories) into one archive: thousands of
# small files make the collection of /logs/verifier fail. `cua-verify rejudge` reads them back.
# After a grader failure everything is kept.
if [ $rc = 0 ]; then
  python3 -I - "$UX" <<'PY' || true
import json, sys
from pathlib import Path
ux = Path(sys.argv[1])
judged = {n for v in json.loads((ux / "reward-details.json").read_text())["verdicts"] for n in v["shots_judged"]}
dropped = 0
for shot in (ux / "cua_traces").rglob("step_*.png"):
    if shot.parent.name != "shots" and shot.name not in judged:
        shot.unlink(); dropped += 1
print(f"[cua] dropped {dropped} per-action screenshots no judge was shown")
PY
fi
( cd "$UX" && [ -d cua_traces ] && tar -czf sessions.tgz cua_traces && rm -rf cua_traces ) || true
if [ $rc = 0 ] && [ -s "$UX/display_violation.log" ]; then
  echo '{"reward": 0.0, "voided": "the submission connected to the desktop display (see display_violation.log)"}' > "$UX/reward.json"
  echo "[cua] voided: the submission connected to the desktop display" >&2
fi
exit $rc

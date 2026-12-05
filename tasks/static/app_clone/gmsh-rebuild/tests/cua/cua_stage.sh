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
T=/data/tree/tutorials
# This trial's models (a STEP bracket, a parametric heat sink, a cantilever's transient results, a
# script with an error), built now by the gold Gmsh with dimensions and values drawn per trial: none
# of them is in the agent's image. params.json (the values the rubric's steps use) stays root-only.
python3 -I "$here/make_models.py" /opt/gold/bin/gmsh /cua/models > "$UX/make_models.log" 2>&1 \
  || { echo "[cua] building the models failed (see make_models.log)" >&2; exit 1; }
mv /cua/models/params.json "$UX/params.json"
cp "$T/t1.geo" /cua/models/phys.geo   # a 2D plate model: the physical-groups criterion appends to it
: > /cua/models/new.geo
cp /cua/models/* /cua/sub/; cp /cua/models/* /cua/ref/
chmod 644 /cua/models/* /cua/sub/* /cua/ref/*   # /data is root-only: the copies keep its 0600 otherwise
# /cua/sub: root-owned, world-writable and sticky. With the kernel's protected_symlinks (recorded
# below), root never follows a link the submission's user plants there (e.g. to /cua/ref).
chown root:root /cua/sub && chmod 1777 /cua/sub && chown -R 10001:10001 /cua/home-sub
chown 10001:10001 /cua/sub/*   # the programs rewrite their input files (Geometry > Add appends to new.geo)
echo "protected_symlinks=$(cat /proc/sys/fs/protected_symlinks 2>/dev/null || echo unknown)" > "$UX/isolation.txt"
chmod 700 /cua/ref /cua/home-ref   # the reference's files: not readable by the submission's user
# Launchers. Each program opens with a terminal that shows what Gmsh prints. The submission runs as
# the agent's user, with nothing of this environment (no credentials), on the nested display; the
# reference on the desktop with its own empty home.
cat > /cua/bin/run-submission <<'X'
#!/bin/sh
cd "${PWD:-/cua/sub}"
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY="${DISPLAY:-:1}" Xephyr :2 -screen 830x930 -title "SUBMISSION display" -no-host-grab -nolisten tcp -noreset \
    >/tmp/xephyr.log 2>&1 &
  for i in $(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.5; done
  DISPLAY="${DISPLAY:-:1}" xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1
fi
# no network for the submission: a network namespace of its own where user namespaces work
NS=""
if setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-current-user --net -- true 2>/dev/null; then
  NS="unshare --user --map-current-user --net --"
elif ! iptables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null; then
  echo "refused: the submission's network cannot be cut here" >&2; exit 1
fi
exec setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 \
  HOME=/cua/home-sub TMPDIR=/cua/home-sub LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 \
  xterm -geometry 110x12+0+740 -T "SUBMISSION terminal" -e /app/rebuild/bin/gmsh "$@"
X
cat > /cua/bin/run-reference <<'X'
#!/bin/sh
cd "${PWD:-/cua/ref}"
exec env -i PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" HOME=/cua/home-ref TMPDIR=/cua/home-ref LC_ALL=C.UTF-8 \
  LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 \
  xterm -geometry 110x12+840+740 -T "REFERENCE terminal" -e /opt/gold/bin/gmsh "$@"
X
# Stops both programs (and their terminals) without pattern-matching the caller's own shell.
cat > /cua/bin/stop-all <<'X'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null
for p in $(pgrep -f "REFERENCE terminal|/opt/gold/bin/gmsh"); do
  [ "$p" = "$$" ] || kill -KILL "$p" 2>/dev/null
done
sleep 1; echo "stopped"
X
# File inspection for the agent: the submission's files are never read by root's tools. Named files
# under /cua/{sub,ref,models} are opened without following links, copied into a private folder
# (in /cua/inspect: root's, not listable), and the tool runs there as a user of its own (10002),
# so the submission's live processes (uid 10001) can neither read the reference's copies nor
# touch the tool.
mkdir -p /cua/inspect && chown root:root /cua/inspect && chmod 711 /cua/inspect
cat > /cua/bin/inspect <<'X'
#!/usr/bin/python3 -I
import os, shutil, stat, subprocess, sys, tempfile
TOOLS = {"diff", "cmp", "head", "tail", "cat", "wc", "file", "identify", "compare", "md5sum", "sha256sum", "grep", "ls"}
if len(sys.argv) < 3 or sys.argv[1] not in TOOLS:
    sys.exit(f"usage: inspect {{{','.join(sorted(TOOLS))}}} [options] FILE...")
td = tempfile.mkdtemp(prefix="i.", dir="/cua/inspect")
args = []
for a in sys.argv[2:]:
    p = os.path.normpath(os.path.join(os.getcwd(), a)) if not a.startswith("-") else ""
    parent, name = os.path.split(p)
    if parent in ("/cua/sub", "/cua/ref", "/cua/models") and name and os.path.lexists(p):
        side = os.path.basename(parent)
        os.makedirs(os.path.join(td, side), exist_ok=True)
        dst = os.path.join(td, side, name)
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as e:
            sys.exit(f"inspect: {a}: {e.strerror} (links are not followed)")
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 2**30:
            sys.exit(f"inspect: {a}: not a regular file (or over 1 GiB)")
        with os.fdopen(fd, "rb") as fi, open(dst, "wb") as fo:
            shutil.copyfileobj(fi, fo)
        args.append(os.path.join(side, name))
    else:
        args.append(a)
subprocess.run(["chown", "-R", "10002:10002", td], check=True)
try:
    r = subprocess.run(["setpriv", "--reuid=10002", "--regid=10002", "--clear-groups", "env", "-i",
                        "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", sys.argv[1], *args],
                       cwd=td, capture_output=True, timeout=120)
    sys.stdout.buffer.write(r.stdout[:1 << 20]); sys.stderr.buffer.write(r.stderr[:1 << 16])
    rc = r.returncode
except subprocess.TimeoutExpired:
    print("inspect: timed out", file=sys.stderr); rc = 124
shutil.rmtree(td, ignore_errors=True)
sys.exit(rc)
X
chmod 755 /cua/bin/*
# The desktop X server, as Computer1 would start it (cua_config.json's desktop size), locked down.
W=$(python3 -c "import json;c=json.load(open('$here/cua_config.json'));print(c['desktop_width'])")
H=$(python3 -c "import json;c=json.load(open('$here/cua_config.json'));print(c['desktop_height'])")
# The submission's user ran earlier (build and case grading): nothing it may have left in the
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
/opt/cua-venv/bin/python "$here/cua_verifier.py" --config "$here/cua_config.json" --out-dir "$UX" --params "$UX/params.json"
rc=$?
kill $watchdog 2>/dev/null
pkill -KILL -u 10001 2>/dev/null; pkill -f "Xephyr :2" 2>/dev/null
# pack the session folders (screenshots, trajectories) into one archive: thousands of small files
# make the collection of /logs/verifier fail. Computer1's per-step debug.json and prompt.txt each
# repeat the whole conversation so far (screenshots included): ~15 GB for 9 sessions, too large to
# store. trajectory.json keeps every step (it is what the judge reads).
find "$UX" -path "$UX/batch*" \( -name debug.json -o -name prompt.txt \) -type f -delete 2>/dev/null
( cd "$UX" && ls -d batch* > /dev/null 2>&1 && tar -czf sessions.tgz batch* && rm -rf batch* ) || true
if [ $rc = 0 ] && [ -s "$UX/display_violation.log" ]; then
  echo '{"reward": 0.0, "voided": "the submission connected to the desktop display (see display_violation.log)"}' > "$UX/reward.json"
  echo "[cua] voided: the submission connected to the desktop display" >&2
fi
exit $rc

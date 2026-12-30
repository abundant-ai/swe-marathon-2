#!/usr/bin/env bash
# CUA stage for godot-rebuild: prepares randomized 2D/3D projects, isolated Xephyr :2 for the
# submission, locked root-only Xvfb :1 desktop with X-Resource watchdog, safe /cua/bin/inspect,
# and invokes the repository's shared cua-verifier runtime.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
UX=/logs/verifier/ux
W=1920; H=1000
mkdir -p "$UX" && chmod 700 "$UX"
rm -rf /cua && mkdir -p /cua/projects /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/bin /cua/openbox-sub

# Stage read-only root-owned Openbox config once before any submission runs so run-submission
# never writes or runs chown inside submission-owned /cua/home-sub.
printf '<openbox_config xmlns="http://openbox.org/3.4/rc"><desktops><number>1</number></desktops><keyboard/><mouse/></openbox_config>\n' \
  > /cua/openbox-sub/rc.xml
printf '<openbox_menu xmlns="http://openbox.org/3.4/menu"><menu id="root-menu" label="Empty"/></openbox_menu>\n' \
  > /cua/openbox-sub/menu.xml
chown -R root:root /cua/openbox-sub && chmod 755 /cua/openbox-sub && chmod 644 /cua/openbox-sub/rc.xml /cua/openbox-sub/menu.xml

python3 -I "$here/make_projects.py" /cua/projects > "$UX/make_projects.log" 2>&1 \
  || { echo "[cua] failed to generate trial projects" >&2; exit 1; }
mv /cua/projects/params.json "$UX/params.json"
chmod -R a+rX /cua/projects

chown root:root /cua/sub && chmod 1777 /cua/sub && chown 10001:10001 /cua/home-sub
chmod 700 /cua/ref /cua/home-ref
echo "protected_symlinks=$(cat /proc/sys/fs/protected_symlinks 2>/dev/null || echo unknown)" > "$UX/isolation.txt"

cat > /cua/bin/run-submission <<'X'
#!/bin/sh
proj=${1:-demo_2d}
cd /cua/sub || exit 1
NS=""
if setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-current-user --net -- true 2>/dev/null; then
  NS="unshare --user --map-current-user --net --"
elif ! iptables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null; then
  echo "refused: cannot isolate submission network" >&2; exit 1
fi
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY="${DISPLAY:-:1}" Xephyr :2 -screen 950x980 -dpi 96 -title "SUBMISSION display" \
    -no-host-grab -nolisten tcp -noreset -extension XTEST \
    >/logs/verifier/ux/desktop/xephyr.log 2>&1 &
  for i in $(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.5; done
  DISPLAY="${DISPLAY:-:1}" xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1
fi
if ! pgrep -u 10001 -x openbox >/dev/null 2>&1; then
  printf 'Xft.dpi: 96\nXft.hintstyle: hintnone\nXft.rgba: none\n' \
    | setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub xrdb -merge >/dev/null 2>&1 || true
  setsid setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i \
    PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub XDG_CONFIG_HOME=/cua/openbox-sub \
    openbox --config-file /cua/openbox-sub/rc.xml \
    >/logs/verifier/ux/desktop/openbox2.log 2>&1 </dev/null &
  sleep 0.5
fi
setsid setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i \
  PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub TMPDIR=/cua/home-sub \
  XDG_CONFIG_HOME=/cua/home-sub/.config XDG_DATA_HOME=/cua/home-sub/.local/share \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1 \
  xterm -geometry 120x8+0+830 -T "SUBMISSION terminal" \
    -e /app/rebuild/bin/godot --editor --path "/cua/sub/$proj" --rendering-driver opengl3 --single-window --windowed --resolution 940x800 --position 0,0 \
    >/dev/null 2>&1 </dev/null &
( for i in $(seq 1 40); do
    w=$(setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool search --onlyvisible --name 'Godot' 2>/dev/null | head -1)
    [ -n "$w" ] && { setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool windowmove "$w" 0 0 windowsize "$w" 940 800; break; }
    sleep 0.5
  done ) >/dev/null 2>&1 </dev/null &
echo "started submission editor on /cua/sub/$proj"
X

cat > /cua/bin/run-reference <<'X'
#!/bin/sh
proj=${1:-demo_2d}
cd /cua/ref || exit 1
setsid env -i \
  PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" HOME=/cua/home-ref TMPDIR=/cua/home-ref \
  XDG_CONFIG_HOME=/cua/home-ref/.config XDG_DATA_HOME=/cua/home-ref/.local/share \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1 \
  xterm -geometry 120x8+960+830 -T "REFERENCE terminal" \
    -e /opt/gold/bin/godot --editor --path "/cua/ref/$proj" --rendering-driver opengl3 --single-window --windowed --resolution 940x800 --position 960,0 \
    >/dev/null 2>&1 </dev/null &
( for i in $(seq 1 40); do
    w=$(DISPLAY="${DISPLAY:-:1}" xdotool search --onlyvisible --name 'Godot' 2>/dev/null | tail -1)
    [ -n "$w" ] && { DISPLAY="${DISPLAY:-:1}" xdotool windowmove "$w" 960 0 windowsize "$w" 940 800; break; }
    sleep 0.5
  done ) >/dev/null 2>&1 </dev/null &
echo "started reference editor on /cua/ref/$proj"
X

cat > /cua/bin/stop-all <<'X'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null
pkill -KILL -f '^/opt/gold/bin/godot( |$)' 2>/dev/null
pkill -KILL -f '^xterm .*-T REFERENCE terminal ' 2>/dev/null
sleep 1; echo "stopped"
X

cat > /cua/bin/drag <<'X'
#!/bin/sh
[ $# -ge 4 ] || { echo "usage: /cua/bin/drag X1 Y1 X2 Y2 [BUTTON]" >&2; exit 2; }
for v in "$1" "$2" "$3" "$4" "${5:-1}"; do
  case $v in ''|*[!0-9]*) echo "drag: integer coordinates required, got '$v'" >&2; exit 2;; esac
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

cat > /cua/bin/reset <<'X'
#!/bin/sh
/cua/bin/stop-all >/dev/null 2>&1
for d in /cua/sub /cua/ref /cua/home-sub /cua/home-ref; do
  find "$d" -mindepth 1 -xdev -delete || exit 1
done
cp -a /cua/projects/demo_2d /cua/projects/demo_3d /cua/projects/demo_anim /cua/projects/demo_shader /cua/sub/ || exit 1
cp -a /cua/projects/demo_2d /cua/projects/demo_3d /cua/projects/demo_anim /cua/projects/demo_shader /cua/ref/ || exit 1
chown -R -h 10001:10001 /cua/sub/demo_2d /cua/sub/demo_3d /cua/sub/demo_anim /cua/sub/demo_shader
chown 10001:10001 /cua/home-sub
X

install -m 700 "$here/inspect.py" /cua/bin/inspect
chmod 700 /cua/bin /cua/bin/*
/cua/bin/reset || { echo "[cua] reset failed" >&2; exit 1; }

pkill -KILL -u 10001 2>/dev/null; pkill -KILL -x Xvfb 2>/dev/null; pkill -KILL -x Xephyr 2>/dev/null; sleep 1
if [ -L /tmp/.X11-unix ] || { [ -e /tmp/.X11-unix ] && [ "$(stat -c %u /tmp/.X11-unix)" != 0 ]; }; then
  rm -rf /tmp/.X11-unix
fi
mkdir -p /tmp/.X11-unix && chown root:root /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
rm -rf /tmp/.X11-unix/X1 /tmp/.X11-unix/X2 /tmp/.X1-lock /tmp/.X2-lock
for d in /tmp /var/tmp /dev/shm; do
  [ -d "$d" ] && find "$d" -mindepth 1 -maxdepth 1 ! -user root -exec rm -rf {} + 2>/dev/null
done

LOGS="$UX/desktop"; mkdir -p "$LOGS"
fb=$(mktemp -d /run/cua-fb.XXXXXX) && chmod 700 "$fb"
setsid nohup Xvfb :1 -screen 0 "${W}x${H}x24" -dpi 96 -fbdir "$fb" -nolisten tcp -nolisten local \
  >> "$LOGS/xvfb.log" 2>&1 < /dev/null &
for i in $(seq 1 40); do [ -S /tmp/.X11-unix/X1 ] && break; sleep 0.25; done
[ -S /tmp/.X11-unix/X1 ] && [ "$(stat -c %u /tmp/.X11-unix/X1)" = 0 ] || { echo "Xvfb :1 failed" >&2; exit 1; }
chmod 700 /tmp/.X11-unix/X1 || { echo "chmod X1 failed" >&2; exit 1; }
for i in $(seq 1 20); do [ -e "$fb/Xvfb_screen0" ] && break; sleep 0.25; done
chmod 600 "$fb/Xvfb_screen0" 2>/dev/null || true

DISPLAY=:1 setsid nohup startxfce4 >> "$LOGS/xfce4.log" 2>&1 < /dev/null &
for i in $(seq 1 40); do DISPLAY=:1 wmctrl -m >/dev/null 2>&1 && break; sleep 0.5; done
DISPLAY=:1 wmctrl -m >/dev/null 2>&1 || { echo "XFCE failed" >&2; exit 1; }
sleep 2; pkill -f xfce4-panel 2>/dev/null || true

rm -f "$UX/display_violation.log"
(
  while sleep 2; do
    xr=$(DISPLAY=:1 xrestop -b -m 1 2>/dev/null)
    for pid in $(printf '%s\n' "$xr" | sed -n 's/.*( PID: *\([0-9]*\) ).*/\1/p'); do
      if [ "$(stat -c %u /proc/$pid 2>/dev/null)" = 10001 ]; then
        echo "$(date -u +%T) pid $pid $(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | cut -c1-200)" >> "$UX/display_violation.log"
      fi
    done
  done
) &
watchdog=$!

export NO_PROXY="127.0.0.1,localhost,::1${NO_PROXY:+,$NO_PROXY}" no_proxy="127.0.0.1,localhost,::1${no_proxy:+,$no_proxy}"
READERS='diff|cmp|cat|head|tail|less|more|identify|convert|compare|magick|display|file|strings|xxd|od|hexdump|md5sum|sha256sum|wc|grep|egrep|awk|sed|python3?|perl'
cd /cua
DISPLAY=:1 ANTHROPIC_API_KEY="${GODOT_CUA_API_KEY:-${ANTHROPIC_API_KEY:?API key not set}}" /opt/cua-venv/bin/cua-verify run \
  --rubric "$here/sessions" --context-file "$here/context.md" --params "$UX/params.json" \
  --out-dir "$UX" --target-kind desktop --display :1 --width "$W" --height "$H" \
  --reset-cmd /cua/bin/reset --enable-bash \
  --block-pattern '/app/rebuild|rebuild/bin::refused: start the submission with /cua/bin/run-submission' \
  --block-pattern "^(?=[\\s\\S]*(/cua/sub|sub/))[\\s\\S]*(?<!/cua/bin/inspect )(?<![\\w/.-])($READERS)(?![\\w/.-])::refused: read files under /cua/sub with /cua/bin/inspect REL_PATH" \
  --judge-bash-output '^\s*/cua/bin/inspect [^;&|<>`$\n]+$' \
  --evidence-reruns 1 \
  --explorer-model anthropic:claude-opus-5-5 --judge-model anthropic:claude-opus-5-5 \
  --timeout-s 900 --infra-retries 3 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
  --trace-name swem2.godot-rebuild.test_accuracy.jugde.cua_rubric
rc=$?
kill $watchdog 2>/dev/null
pkill -KILL -u 10001 2>/dev/null; pkill -f "Xephyr :2" 2>/dev/null

if [ $rc = 0 ]; then
  python3 -I - "$UX" <<'PY' || true
import json, sys
from pathlib import Path
ux = Path(sys.argv[1])
judged = {n for v in json.loads((ux / "reward-details.json").read_text())["verdicts"] for n in v["shots_judged"]}
for shot in (ux / "cua_traces").rglob("step_*.png"):
    if shot.parent.name != "shots" and shot.name not in judged:
        shot.unlink()
PY
fi
( cd "$UX" && [ -d cua_traces ] && tar -czf sessions.tgz cua_traces && rm -rf cua_traces ) || true
if [ $rc = 0 ] && [ -s "$UX/display_violation.log" ]; then
  echo '{"reward": 0.0, "voided": "the submission connected to the desktop display"}' > "$UX/reward.json"
  echo "[cua] voided: submission touched desktop display" >&2
fi
exit $rc

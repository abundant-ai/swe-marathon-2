#!/usr/bin/env bash
# CUA stage for solidcraft-rebuild: prepares randomized SolidCraft .sc designs, isolated
# Xephyr :2 for the submission, locked root-only Xvfb :1 desktop with X-Resource watchdog,
# safe dir_fd /cua/bin/inspect (with gold `eval` cross-check for .sc/.step/.stl), and invokes
# the repository's shared cua-verifier runtime.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
UX=/logs/verifier/ux
W=1920; H=1000
mkdir -p "$UX" && chmod 700 "$UX"
rm -rf /cua && mkdir -p /cua/projects /cua/sub /cua/ref /cua/home-ref /cua/bin
install -d -m 700 -o 10001 -g 10001 /cua/home-sub

python3 -I "$here/make_projects.py" /cua/projects /opt/gold/bin/solidcraft-cli > "$UX/make_projects.log" 2>&1 \
  || { echo "[cua] failed to generate trial projects" >&2; exit 1; }
mv /cua/projects/params.json "$UX/params.json"
chmod -R a+rX /cua/projects

chown root:root /cua/sub && chmod 1777 /cua/sub
chmod 700 /cua/ref /cua/home-ref
echo "protected_symlinks=$(cat /proc/sys/fs/protected_symlinks 2>/dev/null || echo unknown)" > "$UX/isolation.txt"

cat > /cua/bin/run-submission <<'X'
#!/bin/sh
target=${1:-}
shift 2>/dev/null || true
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

setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin HOME=/cua/home-sub sh -c '
  umask 077
  mkdir -p "$HOME/.config/openbox" "$HOME/.local/share" "$HOME/.cache" "$HOME/xdg-rt"
  printf "<openbox_config xmlns=\"http://openbox.org/3.4/rc\"><desktops><number>1</number></desktops><keyboard/><mouse/></openbox_config>\n" \
    > "$HOME/.config/openbox/rc.xml"
  printf "<openbox_menu xmlns=\"http://openbox.org/3.4/menu\"><menu id=\"root-menu\" label=\"Empty\"/></openbox_menu>\n" \
    > "$HOME/.config/openbox/menu.xml"
'

if ! pgrep -u 10001 -x dbus-daemon >/dev/null 2>&1; then
  setsid setpriv --reuid=10001 --regid=10001 --clear-groups env -i \
    PATH=/usr/bin:/bin HOME=/cua/home-sub XDG_RUNTIME_DIR=/cua/home-sub/xdg-rt \
    dbus-daemon --session --nofork --address=unix:path=/cua/home-sub/dbus.sock \
    >/dev/null 2>&1 </dev/null &
  for i in $(seq 1 20); do [ -S /cua/home-sub/dbus.sock ] && break; sleep 0.1; done
fi

if ! pgrep -u 10001 -x openbox >/dev/null 2>&1; then
  setsid setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i \
    PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub XDG_CONFIG_HOME=/cua/home-sub/.config \
    openbox --config-file /cua/home-sub/.config/openbox/rc.xml \
    >/logs/verifier/ux/desktop/openbox2.log 2>&1 </dev/null &
  sleep 0.5
fi

arg_file=""
if [ -n "$target" ] && [ "${target#-}" = "$target" ]; then
  arg_file="/cua/sub/$target"
elif [ -n "$target" ]; then
  set -- "$target" "$@"
fi

setsid setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i \
  PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub TMPDIR=/cua/home-sub \
  XDG_CONFIG_HOME=/cua/home-sub/.config XDG_DATA_HOME=/cua/home-sub/.local/share \
  XDG_CACHE_HOME=/cua/home-sub/.cache XDG_RUNTIME_DIR=/cua/home-sub/xdg-rt \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/cua/home-sub/dbus.sock \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 LP_NUM_THREADS=1 \
  /app/rebuild/bin/solidcraft --new-instance "$@" ${arg_file:+"$arg_file"} \
  >/logs/verifier/ux/desktop/sub_solidcraft.log 2>&1 </dev/null &
( for i in $(seq 1 40); do
    w=$(setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool search --onlyvisible --name 'SolidCraft' 2>/dev/null | head -1)
    [ -n "$w" ] && { setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool windowmove "$w" 0 0 windowsize "$w" 940 940; break; }
    sleep 0.5
  done ) >/dev/null 2>&1 </dev/null &
echo "started submission solidcraft ${target}"
X

cat > /cua/bin/run-reference <<'X'
#!/bin/sh
target=${1:-}
shift 2>/dev/null || true
cd /cua/ref || exit 1
mkdir -p /cua/home-ref/.config /cua/home-ref/.local/share /cua/home-ref/.cache /cua/home-ref/xdg-rt
chmod 700 /cua/home-ref/xdg-rt
if [ ! -S /cua/home-ref/dbus.sock ]; then
  setsid env -i PATH=/usr/bin:/bin HOME=/cua/home-ref XDG_RUNTIME_DIR=/cua/home-ref/xdg-rt \
    dbus-daemon --session --nofork --address=unix:path=/cua/home-ref/dbus.sock \
    >/dev/null 2>&1 </dev/null &
  for i in $(seq 1 20); do [ -S /cua/home-ref/dbus.sock ] && break; sleep 0.1; done
fi
arg_file=""
if [ -n "$target" ] && [ "${target#-}" = "$target" ]; then
  arg_file="/cua/ref/$target"
elif [ -n "$target" ]; then
  set -- "$target" "$@"
fi
setsid env -i \
  PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" HOME=/cua/home-ref TMPDIR=/cua/home-ref \
  XDG_CONFIG_HOME=/cua/home-ref/.config XDG_DATA_HOME=/cua/home-ref/.local/share \
  XDG_CACHE_HOME=/cua/home-ref/.cache XDG_RUNTIME_DIR=/cua/home-ref/xdg-rt \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/cua/home-ref/dbus.sock \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 LP_NUM_THREADS=1 \
  /opt/gold/bin/solidcraft --new-instance "$@" ${arg_file:+"$arg_file"} \
  >/logs/verifier/ux/desktop/ref_solidcraft.log 2>&1 </dev/null &
( for i in $(seq 1 40); do
    w=$(DISPLAY="${DISPLAY:-:1}" xdotool search --onlyvisible --name 'SolidCraft' 2>/dev/null | tail -1)
    [ -n "$w" ] && { DISPLAY="${DISPLAY:-:1}" xdotool windowmove "$w" 960 0 windowsize "$w" 940 940; break; }
    sleep 0.5
  done ) >/dev/null 2>&1 </dev/null &
echo "started reference solidcraft ${target}"
X

cat > /cua/bin/quit-all <<'X'
#!/bin/sh
# Orderly GUI quit for both submission and reference (gives apps a clean shutdown callback to flush preferences).
w_sub=$(setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool search --onlyvisible --name 'SolidCraft' 2>/dev/null | head -1)
[ -n "$w_sub" ] && setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool windowfocus "$w_sub" key ctrl+q >/dev/null 2>&1 || true
w_ref=$(DISPLAY="${DISPLAY:-:1}" xdotool search --onlyvisible --name 'SolidCraft' 2>/dev/null | tail -1)
[ -n "$w_ref" ] && DISPLAY="${DISPLAY:-:1}" xdotool windowfocus "$w_ref" key ctrl+q >/dev/null 2>&1 || true
pkill -TERM -u 10001 -x solidcraft 2>/dev/null || true
pkill -TERM -f '^/opt/gold/bin/solidcraft( |$)' 2>/dev/null || true
for i in $(seq 1 20); do
  if ! pgrep -u 10001 -x solidcraft >/dev/null 2>&1 && ! pgrep -f '^/opt/gold/bin/solidcraft( |$)' >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done
/cua/bin/stop-all >/dev/null 2>&1
echo "quit cleanly"
X

cat > /cua/bin/stop-all <<'X'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null
pkill -KILL -f '^/opt/gold/bin/solidcraft( |$)' 2>/dev/null
pkill -KILL -f 'dbus-daemon.*home-ref/dbus.sock' 2>/dev/null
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
xdotool mousemove "$1" "$2"; sleep 0.3
xdotool mousedown "$b"; sleep 0.25
i=1
while [ $i -le $n ]; do
  xdotool mousemove $(( $1 + ($3 - $1) * i / n )) $(( $2 + ($4 - $2) * i / n )); sleep 0.06
  i=$((i + 1))
done
sleep 0.25; xdotool mouseup "$b"; sleep 0.25
echo "dragged button $b from $1,$2 to $3,$4"
X

cat > /cua/bin/reset <<'X'
#!/bin/sh
/cua/bin/stop-all >/dev/null 2>&1
for d in /cua/sub /cua/ref /cua/home-ref; do
  find "$d" -mindepth 1 -xdev -delete || exit 1
done
rm -rf /cua/home-sub && install -d -m 700 -o 10001 -g 10001 /cua/home-sub || exit 1
for p in part_blank part_param part_fillet part_sheet part_assembly; do
  cp -a "/cua/projects/$p" /cua/sub/ || exit 1
  cp -a "/cua/projects/$p" /cua/ref/ || exit 1
done
chown -R 10001:10001 /cua/sub/part_*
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
setsid nohup Xvfb :1 -screen 0 "${W}x${H}x24" -dpi 96 -fbdir "$fb" +extension GLX +render -nolisten tcp -nolisten local \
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
DISPLAY=:1 ANTHROPIC_API_KEY="${SOLIDCRAFT_CUA_API_KEY:-${ANTHROPIC_API_KEY:?API key not set}}" /opt/cua-venv/bin/cua-verify run \
  --rubric "$here/sessions" --context-file "$here/context.md" --params "$UX/params.json" \
  --out-dir "$UX" --target-kind desktop --display :1 --width "$W" --height "$H" \
  --reset-cmd /cua/bin/reset --enable-bash \
  --block-pattern '/app/rebuild|rebuild/bin::refused: start the submission with /cua/bin/run-submission' \
  --block-pattern "^(?=[\\s\\S]*(/cua/sub|sub/))[\\s\\S]*(?<!/cua/bin/inspect )(?<![\\w/.-])($READERS)(?![\\w/.-])::refused: read files under /cua/sub with /cua/bin/inspect REL_PATH" \
  --judge-bash-output '^\s*/cua/bin/inspect [^;&|<>`$\n]+$' \
  --evidence-reruns 1 \
  --explorer-model anthropic:claude-opus-5-5 --judge-model anthropic:claude-opus-5-5 \
  --timeout-s 900 --infra-retries 3 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
  --trace-name swem2.solidcraft-rebuild.test_accuracy.jugde.cua_rubric
rc=$?

kill "$watchdog" 2>/dev/null || true
/cua/bin/stop-all >/dev/null 2>&1 || true
pkill -KILL -x Xephyr 2>/dev/null || true
pkill -KILL -x Xvfb 2>/dev/null || true
rm -rf "$fb"
exit "$rc"

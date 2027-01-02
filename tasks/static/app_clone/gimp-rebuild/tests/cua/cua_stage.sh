#!/usr/bin/env bash
# Side-by-side desktop CUA stage for gimp-rebuild.
# Runs submission (uid 10001) on nested Xephyr :2 with no network and reference GIMP 3.0.8 on
# root-only desktop Xvfb :1, monitored by an xrestop display-isolation watchdog.
set -uo pipefail
export HOME=/root
export TMPDIR=/run/verifier/cua-tmp
mkdir -p "$TMPDIR" && chmod 0700 "$TMPDIR"

here=$(cd "$(dirname "$0")" && pwd)
UX=/logs/verifier/ux
W=1680
H=950

mkdir -p "$UX/desktop" && chmod 700 "$UX"
rm -rf /cua && mkdir -p /cua/models /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/bin /cua/inspect
install -m 644 "$here/../verifier/nonet.py" /cua/bin/nonet.py

# Generate per-trial CUA input images, multi-layer project.xcf, and params.json
/opt/cmp/bin/python -I "$here/make_models.py" /opt/gimp-gold/bin/gimp-console /cua/models \
  > "$UX/make_models.log" 2>&1 \
  || { echo "[cua] failed to generate trial models (see make_models.log)" >&2; exit 1; }
mv /cua/models/params.json "$UX/params.json"
chmod 644 /cua/models/*

# /cua/sub: root-owned sticky directory (protected_symlinks prevents root following candidate links)
# Pre-create empty home + XDG sibling dirs once before any UID 10001 process starts; never run
# privileged mkdir/chown inside live submission directories after startup.
chown root:root /cua/sub && chmod 1777 /cua/sub
mkdir -p /cua/home-sub /cua/xdg-sub/config /cua/xdg-sub/cache /cua/xdg-sub/data /cua/xdg-sub/tmp
chown -R 10001:10001 /cua/home-sub /cua/xdg-sub
chmod 700 /cua/home-sub /cua/xdg-sub /cua/xdg-sub/config /cua/xdg-sub/cache /cua/xdg-sub/data /cua/xdg-sub/tmp
chmod 700 /cua/ref /cua/home-ref
chown root:root /cua/inspect && chmod 711 /cua/inspect
echo "protected_symlinks=$(cat /proc/sys/fs/protected_symlinks 2>/dev/null || echo unknown)" > "$UX/isolation.txt"

# Helper: build network containment command for uid 10001
cat > /cua/bin/_netwrap <<'X'
#!/bin/sh
if setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-current-user --net -- true 2>/dev/null; then
  exec setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-current-user --net -- "$@"
elif setpriv --reuid=10001 --regid=10001 --clear-groups /usr/bin/python3 -I /cua/bin/nonet.py true 2>/dev/null; then
  exec setpriv --reuid=10001 --regid=10001 --clear-groups /usr/bin/python3 -I /cua/bin/nonet.py "$@"
elif iptables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null \
  && ip6tables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null; then
  exec setpriv --reuid=10001 --regid=10001 --clear-groups "$@"
else
  echo "refused: cannot isolate submission network" >&2
  exit 1
fi
X
chmod 755 /cua/bin/_netwrap

# Launcher: SUBMISSION GUI on nested Xephyr :2
# Keeps privileged parent cwd in root-owned /cua and performs no root mkdir/chown inside
# submission-owned directories; all workspace cd/mkdir happens strictly after UID 10001 drop.
cat > /cua/bin/run-submission <<'X'
#!/bin/sh
cd /cua || exit 1
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY="${DISPLAY:-:1}" Xephyr :2 -screen 830x900 -dpi 96 -title "SUBMISSION display" \
    -no-host-grab -nolisten tcp -noreset >/logs/verifier/ux/desktop/xephyr.log 2>&1 &
  for i in $(seq 1 30); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.25; done
  printf 'Xft.dpi: 96\nXft.hintstyle: hintnone\nXft.rgba: none\n' | DISPLAY=:2 xrdb -merge >/dev/null 2>&1 || true
  DISPLAY="${DISPLAY:-:1}" xdotool search --sync --onlyvisible --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1 || true
fi
# Start an unprivileged, network-isolated window manager inside nested Xephyr :2 (UID 10001)
# so submission windows and dialogs get title bars, resize handles, and symmetric WM behavior.
if ! pgrep -u 10001 -x xfwm4 >/dev/null 2>&1; then
  setsid /cua/bin/_netwrap env -i \
    PATH=/usr/bin:/bin DISPLAY=:2 \
    HOME=/cua/home-sub TMPDIR=/cua/xdg-sub/tmp \
    XDG_CONFIG_HOME=/cua/xdg-sub/config XDG_CACHE_HOME=/cua/xdg-sub/cache XDG_DATA_HOME=/cua/xdg-sub/data \
    LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    /bin/sh -c 'mkdir -p "$HOME" "$TMPDIR" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" && exec xfwm4 --compositor=off' \
    >/logs/verifier/ux/desktop/sub_xfwm4.log 2>&1 </dev/null &
  for i in $(seq 1 20); do
    setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 wmctrl -m >/dev/null 2>&1 && break
    sleep 0.2
  done
fi
setsid /cua/bin/_netwrap env -i \
  PATH=/usr/bin:/bin DISPLAY=:2 \
  HOME=/cua/home-sub TMPDIR=/cua/xdg-sub/tmp \
  XDG_CONFIG_HOME=/cua/xdg-sub/config XDG_CACHE_HOME=/cua/xdg-sub/cache XDG_DATA_HOME=/cua/xdg-sub/data \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  GEGL_USE_OPENCL=no OMP_NUM_THREADS=1 GEGL_THREADS=1 BABL_TOLERANCE=0.0 GDK_RENDERING=image \
  /bin/sh -c 'mkdir -p "$HOME" "$TMPDIR" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" && cd /cua/sub && exec /app/rebuild/bin/gimp --no-splash "$@"' _ "$@" \
  >/logs/verifier/ux/desktop/sub_gimp.log 2>&1 </dev/null &
echo "started submission GIMP in /cua/sub: $*"
X

# Launcher: REFERENCE GUI on desktop :1 (placed synchronously and verified on right half)
cat > /cua/bin/run-reference <<'X'
#!/bin/sh
cd /cua/ref || exit 1
mkdir -p /cua/home-ref/.config /cua/home-ref/.cache /cua/home-ref/.local/share /cua/home-ref/tmp
setsid env -i \
  PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" \
  HOME=/cua/home-ref TMPDIR=/cua/home-ref/tmp \
  XDG_CONFIG_HOME=/cua/home-ref/.config XDG_CACHE_HOME=/cua/home-ref/.cache XDG_DATA_HOME=/cua/home-ref/.local/share \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  GEGL_USE_OPENCL=no OMP_NUM_THREADS=1 GEGL_THREADS=1 BABL_TOLERANCE=0.0 GDK_RENDERING=image \
  /opt/gimp-gold/bin/gimp --no-splash "$@" >/logs/verifier/ux/desktop/ref_gimp.log 2>&1 </dev/null &
ref_pid=$!

export DISPLAY="${DISPLAY:-:1}"

_is_ref_main_win() {
  wid="$1"
  xwininfo -id "$wid" 2>/dev/null | grep -q "Map State: IsViewable" || return 1
  xprop -id "$wid" _NET_WM_WINDOW_TYPE 2>/dev/null | grep -q "_NET_WM_WINDOW_TYPE_NORMAL" || return 1
  wname=$(xprop -id "$wid" _NET_WM_NAME WM_NAME 2>/dev/null || true)
  printf '%s\n' "$wname" | grep -Eqi 'Welcome to GIMP|Convert to RGB|Keep the Embedded|Embedded Working Space|Color Profile|GIMP Message|Splash' && return 1
  wpid=$(xprop -id "$wid" _NET_WM_PID 2>/dev/null | awk '{print $NF}')
  if [ -n "$wpid" ] && [ "$wpid" != "found." ]; then
    case "$wpid" in
      *[!0-9]*) ;;
      *)
        if [ "$wpid" != "$ref_pid" ]; then
          wpgid=$(ps -o pgid= -p "$wpid" 2>/dev/null | tr -d ' ')
          [ "$wpgid" = "$ref_pid" ] || return 1
        fi
        ;;
    esac
  fi
  return 0
}

_place_ref_win() {
  wid="$1"
  wmctrl -i -r "$wid" -b remove,maximized_vert,maximized_horz >/dev/null 2>&1 || true
  wmctrl -i -r "$wid" -e 0,845,0,830,890 >/dev/null 2>&1 || true
  xdotool windowmove --sync "$wid" 845 0 windowsize --sync "$wid" 830 890 >/dev/null 2>&1 || true
}

_park_ref_dialogs() {
  for dw in $(xdotool search --onlyvisible --class 'gimp' 2>/dev/null || true); do
    [ "$dw" = "$main_w" ] && continue
    xwininfo -id "$dw" 2>/dev/null | grep -q "Map State: IsViewable" || continue
    # Park ONLY first-run startup dialogs (never move interactive color/filter/file dialogs mid-click)
    dname=$(xprop -id "$dw" _NET_WM_NAME WM_NAME 2>/dev/null || true)
    printf '%s\n' "$dname" | grep -Eqi 'Welcome to GIMP|Keep the Embedded|Embedded Working Space|Convert to RGB|Color Profile' || continue
    dx=$(xwininfo -id "$dw" 2>/dev/null | awk '/Absolute upper-left X:/ {print $4}')
    case "$dx" in
      ''|*[!0-9-]*) continue ;;
    esac
    if [ "$dx" -lt 840 ]; then
      xdotool windowmove "$dw" 880 80 >/dev/null 2>&1 || true
    fi
  done
}

main_w=""
for i in $(seq 1 60); do
  if ! kill -0 "$ref_pid" 2>/dev/null; then
    echo "error: reference GIMP exited prematurely (pid $ref_pid)" >&2
    exit 1
  fi
  for cand in $(xdotool search --onlyvisible --class 'gimp' 2>/dev/null || true); do
    if _is_ref_main_win "$cand"; then
      main_w="$cand"
      break
    fi
  done
  [ -n "$main_w" ] && break
  sleep 0.5
done

if [ -z "$main_w" ]; then
  echo "error: reference GIMP visible main editor window did not appear within 30s" >&2
  exit 1
fi

_place_ref_win "$main_w"
sleep 1.5
_place_ref_win "$main_w"
_park_ref_dialogs

ax=$(xwininfo -id "$main_w" 2>/dev/null | awk '/Absolute upper-left X:/ {print $4}')
aw=$(xwininfo -id "$main_w" 2>/dev/null | awk '/Width:/ {print $2}')
ah=$(xwininfo -id "$main_w" 2>/dev/null | awk '/Height:/ {print $2}')
case "$ax" in
  ''|*[!0-9-]*) ax=-1 ;;
esac
if [ "$ax" -lt 800 ]; then
  echo "error: reference GIMP window $main_w stayed on left half (x=$ax w=$aw h=$ah)" >&2
  exit 1
fi

(
  for j in $(seq 1 20); do
    sleep 1
    kill -0 "$ref_pid" 2>/dev/null || break
    cx=$(xwininfo -id "$main_w" 2>/dev/null | awk '/Absolute upper-left X:/ {print $4}')
    case "$cx" in
      ''|*[!0-9-]*) ;;
      *)
        if [ "$cx" -lt 800 ]; then
          _place_ref_win "$main_w"
        fi
        ;;
    esac
    _park_ref_dialogs
  done
) >/dev/null 2>&1 </dev/null &

echo "started reference GIMP in /cua/ref (win=$main_w pos=${ax},0 size=${aw}x${ah}): $*"
X

# Batch render helpers: prove shared persistent XCF state between GUI and headless CLI engine
# Uses the documented 120-second headless invocation limit and performs zero privileged writes
# into live candidate-owned directories.
cat > /cua/bin/run-submission-batch <<'X'
#!/bin/sh
[ $# -eq 2 ] || { echo "usage: /cua/bin/run-submission-batch INPUT.xcf OUTPUT.png" >&2; exit 2; }
case "$1" in */*|*..*) echo "invalid filename: $1" >&2; exit 2;; esac
case "$2" in */*|*..*) echo "invalid filename: $2" >&2; exit 2;; esac
cd /cua || exit 1
expr="(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE \"/cua/sub/$1\")))) (gimp-file-save RUN-NONINTERACTIVE img \"/cua/sub/$2\") (gimp-image-delete img))"
timeout --kill-after=5 120 /cua/bin/_netwrap env -i \
  PATH=/usr/bin:/bin HOME=/cua/home-sub TMPDIR=/cua/xdg-sub/tmp \
  XDG_CONFIG_HOME=/cua/xdg-sub/config XDG_CACHE_HOME=/cua/xdg-sub/cache XDG_DATA_HOME=/cua/xdg-sub/data \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 GEGL_USE_OPENCL=no OMP_NUM_THREADS=1 GEGL_THREADS=1 BABL_TOLERANCE=0.0 \
  /bin/sh -c 'mkdir -p "$HOME" "$TMPDIR" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" && cd /cua/sub && exec /app/rebuild/bin/gimp-console -i --batch-interpreter=plug-in-script-fu-eval -b "$1" --quit' _ "$expr"
rc=$?
echo "submission batch render rc=$rc ($1 -> $2)"
exit $rc
X

cat > /cua/bin/run-reference-batch <<'X'
#!/bin/sh
[ $# -eq 2 ] || { echo "usage: /cua/bin/run-reference-batch INPUT.xcf OUTPUT.png" >&2; exit 2; }
case "$1" in */*|*..*) echo "invalid filename: $1" >&2; exit 2;; esac
case "$2" in */*|*..*) echo "invalid filename: $2" >&2; exit 2;; esac
cd /cua/ref || exit 1
mkdir -p /cua/home-ref/.config /cua/home-ref/.cache /cua/home-ref/.local/share /cua/home-ref/tmp
expr="(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE \"/cua/ref/$1\")))) (gimp-file-save RUN-NONINTERACTIVE img \"/cua/ref/$2\") (gimp-image-delete img))"
timeout --kill-after=5 120 env -i \
  PATH=/usr/bin:/bin HOME=/cua/home-ref TMPDIR=/cua/home-ref/tmp \
  XDG_CONFIG_HOME=/cua/home-ref/.config XDG_CACHE_HOME=/cua/home-ref/.cache XDG_DATA_HOME=/cua/home-ref/.local/share \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 GEGL_USE_OPENCL=no OMP_NUM_THREADS=1 GEGL_THREADS=1 BABL_TOLERANCE=0.0 \
  /opt/gimp-gold/bin/gimp-console -i --batch-interpreter=plug-in-script-fu-eval -b "$expr" --quit
rc=$?
echo "reference batch render rc=$rc ($1 -> $2)"
exit $rc
X

cat > /cua/bin/stop-all <<'X'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null || true
pkill -KILL -f '^/opt/gimp-gold/bin/gimp' 2>/dev/null || true
sleep 1
echo "stopped"
X

cat > /cua/bin/drag <<'X'
#!/bin/sh
[ $# -ge 4 ] || { echo "usage: /cua/bin/drag X1 Y1 X2 Y2 [BUTTON]" >&2; exit 2; }
for v in "$1" "$2" "$3" "$4" "${5:-1}"; do
  case $v in ''|*[!0-9]*) echo "drag: integer coords required, got '$v'" >&2; exit 2;; esac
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

cat > /cua/bin/drag-path <<'X'
#!/bin/sh
[ $# -ge 6 ] || { echo "usage: /cua/bin/drag-path X1 Y1 X2 Y2 X3 Y3 [BUTTON]" >&2; exit 2; }
for v in "$1" "$2" "$3" "$4" "$5" "$6" "${7:-1}"; do
  case $v in ''|*[!0-9]*) echo "drag-path: integer coords required, got '$v'" >&2; exit 2;; esac
done
export DISPLAY="${DISPLAY:-:1}"
b=${7:-1}; n=10
xdotool mousemove "$1" "$2"; sleep 0.3
xdotool mousedown "$b"; sleep 0.25
i=1
while [ $i -le $n ]; do
  xdotool mousemove $(( $1 + ($3 - $1) * i / n )) $(( $2 + ($4 - $2) * i / n )); sleep 0.06
  i=$((i + 1))
done
i=1
while [ $i -le $n ]; do
  xdotool mousemove $(( $3 + ($5 - $3) * i / n )) $(( $4 + ($6 - $4) * i / n )); sleep 0.06
  i=$((i + 1))
done
sleep 0.25; xdotool mouseup "$b"; sleep 0.25
echo "dragged button $b along path $1,$2 -> $3,$4 -> $5,$6"
X

cat > /cua/bin/reset <<'X'
#!/bin/sh
/cua/bin/stop-all >/dev/null 2>&1
for d in /cua/sub /cua/ref /cua/home-sub /cua/xdg-sub /cua/home-ref /cua/inspect; do
  find "$d" -mindepth 1 -xdev -delete || exit 1
done
mkdir -p /cua/xdg-sub/config /cua/xdg-sub/cache /cua/xdg-sub/data /cua/xdg-sub/tmp || exit 1
chown -R 10001:10001 /cua/home-sub /cua/xdg-sub || exit 1
chmod 700 /cua/home-sub /cua/xdg-sub /cua/xdg-sub/config /cua/xdg-sub/cache /cua/xdg-sub/data /cua/xdg-sub/tmp || exit 1
cp /cua/models/* /cua/sub/ && cp /cua/models/* /cua/ref/ || exit 1
chmod 644 /cua/sub/* /cua/ref/*
chown 10001:10001 /cua/sub/*
echo "reset complete"
X

install -m 755 "$here/inspect_tool.py" /cua/bin/inspect
chmod 755 /cua/bin/run-submission /cua/bin/run-reference /cua/bin/run-submission-batch \
          /cua/bin/run-reference-batch /cua/bin/stop-all /cua/bin/drag /cua/bin/drag-path /cua/bin/reset
/cua/bin/reset || { echo "[cua] failed initial reset" >&2; exit 1; }

# Preflight smoke test of /cua/bin/inspect under UID 10002 (positive + negative + cleanup)
/cua/bin/inspect imginfo /cua/ref/scene.png >/dev/null \
  && /cua/bin/inspect imgdiff /cua/sub/scene.png /cua/ref/scene.png strict >/dev/null \
  && ! /cua/bin/inspect imgdiff /cua/sub/scene.png /cua/ref/badge.png strict >/dev/null \
  && /cua/bin/inspect xcfinfo /cua/ref/project.xcf >/dev/null \
  && /cua/bin/inspect xcfdiff /cua/sub/project.xcf /cua/ref/project.xcf >/dev/null \
  && [ -z "$(ls -A /cua/inspect 2>/dev/null)" ] \
  || { echo "[cua] inspector preflight smoke test failed" >&2; exit 1; }

# Start locked-down desktop Xvfb :1
pkill -KILL -u 10001 2>/dev/null || true
pkill -KILL -x Xvfb 2>/dev/null || true
pkill -KILL -x Xephyr 2>/dev/null || true
sleep 1
if [ -L /tmp/.X11-unix ] || { [ -e /tmp/.X11-unix ] && [ "$(stat -c %u /tmp/.X11-unix)" != 0 ]; }; then
  rm -rf /tmp/.X11-unix
fi
mkdir -p /tmp/.X11-unix && chown root:root /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
rm -rf /tmp/.X11-unix/X1 /tmp/.X11-unix/X2 /tmp/.X1-lock /tmp/.X2-lock
find /tmp -mindepth 1 -maxdepth 1 ! -user root -exec rm -rf {} + 2>/dev/null || true

LOGS="$UX/desktop"
fb=$(mktemp -d /run/cua-fb.XXXXXX) && chmod 700 "$fb"
setsid nohup Xvfb :1 -screen 0 "${W}x${H}x24" -dpi 96 -fbdir "$fb" -nolisten tcp -nolisten local \
  >> "$LOGS/xvfb.log" 2>&1 < /dev/null &
for i in $(seq 1 40); do [ -S /tmp/.X11-unix/X1 ] && break; sleep 0.25; done
[ -S /tmp/.X11-unix/X1 ] && [ "$(stat -c %u /tmp/.X11-unix/X1)" = 0 ] \
  || { echo "[cua] Xvfb :1 did not start as root" >&2; exit 1; }
chmod 700 /tmp/.X11-unix/X1 || { echo "[cua] cannot chmod X1 socket" >&2; exit 1; }
for i in $(seq 1 20); do [ -e "$fb/Xvfb_screen0" ] && break; sleep 0.25; done
chmod 600 "$fb/Xvfb_screen0" 2>/dev/null || true

DISPLAY=:1 setsid nohup startxfce4 >> "$LOGS/xfce4.log" 2>&1 < /dev/null &
for i in $(seq 1 40); do DISPLAY=:1 wmctrl -m >/dev/null 2>&1 && break; sleep 0.5; done
DISPLAY=:1 wmctrl -m >/dev/null 2>&1 || { echo "[cua] xfce4 did not start" >&2; exit 1; }
sleep 2; pkill -x xfce4-panel 2>/dev/null || true

# Display-isolation watchdog: any X1 client owned by uid 10001 voids the CUA score
rm -f "$UX/display_violation.log"
(
  while sleep 2; do
    xr=$(DISPLAY=:1 xrestop -b -m 1 2>/dev/null || true)
    for pid in $(printf '%s\n' "$xr" | sed -n 's/.*( PID: *\([0-9]*\) ).*/\1/p'); do
      if [ "$(stat -c %u "/proc/$pid" 2>/dev/null)" = 10001 ]; then
        echo "$(date -u +%T) pid $pid $(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | cut -c1-200)" >> "$UX/display_violation.log"
      fi
    done
  done
) &
watchdog=$!

export NO_PROXY="127.0.0.1,localhost,::1${NO_PROXY:+,$NO_PROXY}"
export no_proxy="$NO_PROXY"
[ -z "${SSL_CERT_FILE:-}" ] && [ -f /etc/ssl/certs/ca-certificates.crt ] && export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt

READERS='diff|cmp|cat|head|tail|less|more|identify|convert|compare|magick|display|file|strings|xxd|od|hexdump|md5sum|sha256sum|wc|grep|egrep|awk|sed|python3?|perl|feh|eog'
cd /cua
DISPLAY=:1 ANTHROPIC_API_KEY="${GIMP_CUA_API_KEY:?GIMP_CUA_API_KEY is not set}" \
  /opt/cua-venv/bin/python -I /opt/cua-venv/bin/cua-verify run \
    --rubric "$here/sessions" --context-file "$here/context.md" --params "$UX/params.json" \
    --out-dir "$UX" --target-kind desktop --display :1 --width "$W" --height "$H" \
    --reset-cmd /cua/bin/reset --enable-bash \
    --block-pattern '/app/rebuild|rebuild/bin::refused: start submission via /cua/bin/run-submission or /cua/bin/run-submission-batch' \
    --block-pattern '/tests/::refused: verifier source files are off-limits to the explorer' \
    --block-pattern '/data/::refused: verifier fixtures are off-limits to the explorer' \
    --block-pattern '/opt/cmp|/opt/cua-venv|/opt/gimp-gold::refused: verifier runtime and gold binaries are off-limits to the explorer' \
    --block-pattern "^(?=[\\s\\S]*(/cua/sub|sub/))[\\s\\S]*(?<!/cua/bin/inspect )(?<![\\w/.-])($READERS)(?![\\w/.-])::refused: inspect /cua/sub files only via /cua/bin/inspect TOOL FILE..." \
    --judge-bash-output '^\s*/cua/bin/inspect (?:[^;&|<>`$\x27\n\r]|\x27[^\x27;&|<>`\n\r]*\x27)+$' \
    --evidence-reruns 1 \
    --explorer-model anthropic:claude-opus-5-5 --judge-model anthropic:claude-opus-5-5 \
    --judge-concurrency 7 \
    --timeout-s 2400 --infra-retries 5 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
    --trace-name swem2.gimp-rebuild.test_accuracy.jugde.cua_rubric
rc=$?

kill "$watchdog" 2>/dev/null || true
pkill -KILL -u 10001 2>/dev/null || true
pkill -f "^Xephyr :2" 2>/dev/null || true

if [ "$rc" -eq 0 ]; then
  /opt/cmp/bin/python -I - "$UX" <<'PY' || true
import json, sys
from pathlib import Path
ux = Path(sys.argv[1])
judged = {
    n
    for v in json.loads((ux / "reward-details.json").read_text(encoding="utf-8"))["verdicts"]
    for n in v["shots_judged"]
}
dropped = 0
for shot in (ux / "cua_traces").rglob("step_*.png"):
    if shot.parent.name != "shots" and shot.name not in judged:
        shot.unlink()
        dropped += 1
print(f"[cua] dropped {dropped} unjudged per-action screenshots")
PY
fi
( cd "$UX" && [ -d cua_traces ] && tar -czf sessions.tgz cua_traces && rm -rf cua_traces ) || true
if [ "$rc" -eq 0 ] && [ -s "$UX/display_violation.log" ]; then
  echo '{"reward": 0.0, "voided": "submission connected to desktop display :1 (see display_violation.log)"}' > "$UX/reward.json"
  echo "[cua] voided: submission connected to desktop display" >&2
fi
exit "$rc"

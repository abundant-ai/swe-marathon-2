#!/usr/bin/env bash
# CUA stage for godot-rebuild: prepares randomized 2D/3D projects, isolated Xephyr :2 for the
# submission, locked root-only Xvfb :1 desktop with X-Resource watchdog, safe /cua/bin/inspect,
# and invokes the repository's shared cua-verifier runtime.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
UX=/logs/verifier/ux
W=1920; H=1000
mkdir -p "$UX" && chmod 700 "$UX"
rm -rf /cua && mkdir -p /cua/projects /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/bin /cua/priv /cua/broker /cua/openbox-sub
chmod 700 /cua/priv
chown root:inspector /cua/broker && chmod 750 /cua/broker

# Stage read-only root-owned Openbox config once before any submission runs so run-submission
# never writes or runs chown inside submission-owned /cua/home-sub.
printf '<openbox_config xmlns="http://openbox.org/3.4/rc"><desktops><number>1</number></desktops><keyboard/><mouse/></openbox_config>\n' \
  > /cua/openbox-sub/rc.xml
printf '<openbox_menu xmlns="http://openbox.org/3.4/menu"><menu id="root-menu" label="Empty"/></openbox_menu>\n' \
  > /cua/openbox-sub/menu.xml
chown -R root:root /cua/openbox-sub && chmod 755 /cua/openbox-sub && chmod 644 /cua/openbox-sub/rc.xml /cua/openbox-sub/menu.xml

python3 -I "$here/make_projects.py" /cua/projects > "$UX/make_projects.log" 2>&1 \
  || { echo "[cua] failed to generate trial projects" >&2; exit 1; }
install -m 600 /cua/projects/params.json /cua/priv/params.json
mv /cua/projects/params.json "$UX/params.json"
chmod -R a+rX /cua/projects

# Isolate /cua/sub to submission UID 10001 and /cua/ref to root so the unprivileged Explorer
# shell (--bash-user inspector, UID 10002) cannot read or write either project tree directly.
chown 10001:10001 /cua/sub /cua/home-sub && chmod 700 /cua/sub /cua/home-sub
chown root:root /cua/ref /cua/home-ref && chmod 700 /cua/ref /cua/home-ref
echo "protected_symlinks=$(cat /proc/sys/fs/protected_symlinks 2>/dev/null || echo unknown)" > "$UX/isolation.txt"

cat > /cua/priv/run-submission <<'X'
#!/bin/sh
proj=${1:-demo_2d}
[ -d "/cua/sub/$proj" ] || { echo "LAUNCHER_STATUS: INFRA_PRECONDITION_FAILED role=submission reason=missing_project project=$proj"; exit 75; }
[ -x /app/rebuild/bin/godot ] || { echo "LAUNCHER_STATUS: MISSING_DELIVERABLE role=submission path=/app/rebuild/bin/godot project=$proj"; exit 1; }
cd /cua/sub || { echo "LAUNCHER_STATUS: INFRA_PRECONDITION_FAILED role=submission reason=chdir_failed project=$proj"; exit 75; }
mkdir -p /logs/verifier/ux/desktop 2>/dev/null || true
USE_NETNS=0
if setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-root-user --net -- true 2>/dev/null; then
  USE_NETNS=1
elif ! iptables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null; then
  echo "LAUNCHER_STATUS: INFRA_PRECONDITION_FAILED role=submission reason=network_isolation_unavailable project=$proj"; exit 75
fi
_run_sub_net() {
  if [ "$USE_NETNS" = 1 ]; then
    setpriv --reuid=10001 --regid=10001 --clear-groups \
      unshare --user --map-root-user --net -- \
      python3 -I -c 'import fcntl,os,socket,struct,sys; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); fcntl.ioctl(s.fileno(),0x8914,struct.pack("16sH14x",b"lo",0x49)); s.close(); os.execvp(sys.argv[1],sys.argv[1:])' \
      "$@"
  else
    setpriv --reuid=10001 --regid=10001 --clear-groups "$@"
  fi
}
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY="${DISPLAY:-:1}" Xephyr :2 -screen 950x980 -dpi 96 -title "SUBMISSION display" \
    -no-host-grab -nolisten tcp -noreset -extension XTEST \
    >/logs/verifier/ux/desktop/xephyr.log 2>&1 &
  for i in $(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.5; done
  [ -S /tmp/.X11-unix/X2 ] || { echo "LAUNCHER_STATUS: INFRA_PRECONDITION_FAILED role=submission reason=xephyr_failed project=$proj"; exit 75; }
  DISPLAY="${DISPLAY:-:1}" xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1
fi
if ! pgrep -u 10001 -x openbox >/dev/null 2>&1; then
  printf 'Xft.dpi: 96\nXft.hintstyle: hintnone\nXft.rgba: none\n' \
    | _run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub xrdb -merge >/dev/null 2>&1 || true
  setsid sh -c '
    if [ "$1" = 1 ]; then
      exec setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-root-user --net -- \
        python3 -I -c '\''import fcntl,os,socket,struct,sys; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); fcntl.ioctl(s.fileno(),0x8914,struct.pack("16sH14x",b"lo",0x49)); s.close(); os.execvp(sys.argv[1],sys.argv[1:])'\'' \
        env -i PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub XDG_CONFIG_HOME=/cua/openbox-sub \
        openbox --config-file /cua/openbox-sub/rc.xml
    else
      exec setpriv --reuid=10001 --regid=10001 --clear-groups \
        env -i PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub XDG_CONFIG_HOME=/cua/openbox-sub \
        openbox --config-file /cua/openbox-sub/rc.xml
    fi
  ' _ "$USE_NETNS" >/logs/verifier/ux/desktop/openbox2.log 2>&1 </dev/null &
  sleep 0.5
fi
# Allocate xterm's PTY OUTSIDE the user namespace (xterm chowns /dev/pts/*), then apply isolated
# netns+loopback strictly inside the child process before execing /app/rebuild/bin/godot.
SUB_LOG="/logs/verifier/ux/desktop/sub-launch.log"
rm -f "$SUB_LOG"
setsid sh -c '
  if [ "$1" = 1 ]; then
    exec setpriv --reuid=10001 --regid=10001 --clear-groups \
      env -i PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub TMPDIR=/cua/home-sub \
      XDG_CONFIG_HOME=/cua/home-sub/.config XDG_DATA_HOME=/cua/home-sub/.local/share \
      LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1 \
      GODOT_SILENCE_ROOT_WARNING=1 \
      xterm -geometry 120x8+0+830 -T "SUBMISSION terminal" \
        -e unshare --user --map-root-user --net -- \
        python3 -I -c '\''import fcntl,os,socket,struct,sys; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); fcntl.ioctl(s.fileno(),0x8914,struct.pack("16sH14x",b"lo",0x49)); s.close(); os.execvp(sys.argv[1],sys.argv[1:])'\'' \
        /app/rebuild/bin/godot --editor --path "/cua/sub/$2" --rendering-driver opengl3 --single-window --windowed --resolution 940x800 --position 0,0
  else
    exec setpriv --reuid=10001 --regid=10001 --clear-groups \
      env -i PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub TMPDIR=/cua/home-sub \
      XDG_CONFIG_HOME=/cua/home-sub/.config XDG_DATA_HOME=/cua/home-sub/.local/share \
      LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1 \
      xterm -geometry 120x8+0+830 -T "SUBMISSION terminal" \
        -e /app/rebuild/bin/godot --editor --path "/cua/sub/$2" --rendering-driver opengl3 --single-window --windowed --resolution 940x800 --position 0,0
  fi
' _ "$USE_NETNS" "$proj" >"$SUB_LOG" 2>&1 </dev/null &
expect_scene=0
grep -q 'run/main_scene' "/cua/sub/$proj/project.godot" 2>/dev/null && expect_scene=1
ready=0
seen_win=""
any_app_win=""
any_app_ticks=0
_find_sub_app_window() {
  root_id=$(_run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xwininfo -root 2>/dev/null \
    | awk '/Window id:/ {printf "%d", $4}')
  # Enumerate mapped top-level application clients from the WM client list (supports untitled windows, never matches root/WM frames)
  _run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xprop -root _NET_CLIENT_LIST 2>/dev/null \
    | sed -n 's/.*# //p' | tr ',' '\n' | tr -d ' ' | while read -r hexid; do
        [ -n "$hexid" ] || continue
        cand=$(printf '%d\n' "$hexid" 2>/dev/null || true)
        [ -n "$cand" ] || continue
        [ -n "$root_id" ] && [ "$cand" = "$root_id" ] && continue
        mstate=$(_run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xwininfo -id "$cand" 2>/dev/null | awk -F': ' '/Map State:/ {print $2}')
        [ "$mstate" = "IsViewable" ] || continue
        cname=$(_run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool getwindowname "$cand" 2>/dev/null || true)
        case "$cname" in
          "SUBMISSION terminal"|"REFERENCE terminal") continue ;;
        esac
        wcls=$(_run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xprop -id "$cand" WM_CLASS 2>/dev/null || true)
        case "$wcls" in
          *XTerm*|*xterm*|*Openbox*|*openbox*|*xfce*|*Xfce*|*xfwm4*|*xfdesktop*) continue ;;
        esac
        gline=$(_run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool getwindowgeometry "$cand" 2>/dev/null | awk '/Geometry:/ {print $2}')
        gw=${gline%x*}
        gh=${gline#*x}
        if [ -n "$gw" ] && [ -n "$gh" ] && [ "$gw" -ge 200 ] 2>/dev/null && [ "$gh" -ge 150 ] 2>/dev/null; then
          echo "$cand"
        fi
      done | tail -1
}
for i in $(seq 1 40); do
  # Title 'Godot Engine' is used only as a readiness hint, never as a prerequisite for clean-room editors
  w=$(_run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool search --onlyvisible --name 'Godot Engine' 2>/dev/null | tail -1)
  if [ -n "$w" ]; then
    seen_win="$w"
    title=$(_run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool getwindowname "$w" 2>/dev/null || true)
    if [ "$expect_scene" = 0 ]; then
      ready=1; break
    fi
    case "$title" in
      *".tscn - "*|*"(*) - "*)
        ready=1; break ;;
    esac
  else
    aw=$(_find_sub_app_window)
    if [ -n "$aw" ]; then
      if [ "$aw" = "$any_app_win" ]; then
        any_app_ticks=$((any_app_ticks + 1))
      else
        any_app_win="$aw"
        any_app_ticks=1
      fi
      # Accept any stable mapped non-terminal application window on :2 regardless of window title
      if [ "$any_app_ticks" -ge 4 ]; then
        w="$any_app_win"; ready=1; break
      fi
    else
      any_app_win=""
      any_app_ticks=0
    fi
  fi
  sleep 0.5
done
if [ "$ready" = 0 ]; then
  # Only accept a window that is still mapped and qualifying at timeout (never promote vanished IDs)
  w=$(_run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool search --onlyvisible --name 'Godot Engine' 2>/dev/null | tail -1)
  if [ -z "$w" ]; then
    w=$(_find_sub_app_window)
  fi
  [ -n "$w" ] && ready=1
fi
if [ "$ready" = 1 ]; then
  _run_sub_net env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool windowmove "$w" 0 0 windowsize "$w" 940 800 >/dev/null 2>&1 || true
  geom=$(DISPLAY="${DISPLAY:-:1}" xdotool getdisplaygeometry 2>/dev/null | awk '{print $1 "x" $2}')
  echo "LAUNCHER_STATUS: OK role=submission project=$proj native_display=${geom:-1920x1000}"
  exit 0
fi
echo "LAUNCHER_STATUS: STARTUP_TIMEOUT role=submission project=$proj timeout_s=20"
exit 1
X

cat > /cua/priv/run-reference <<'X'
#!/bin/sh
proj=${1:-demo_2d}
[ -d "/cua/ref/$proj" ] || { echo "LAUNCHER_STATUS: INFRA_PRECONDITION_FAILED role=reference reason=missing_project project=$proj"; exit 75; }
[ -x /opt/gold/bin/godot ] || { echo "LAUNCHER_STATUS: INFRA_PRECONDITION_FAILED role=reference reason=missing_reference_binary project=$proj"; exit 75; }
cd /cua/ref || { echo "LAUNCHER_STATUS: INFRA_PRECONDITION_FAILED role=reference reason=chdir_failed project=$proj"; exit 75; }
setsid env -i \
  PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" HOME=/cua/home-ref TMPDIR=/cua/home-ref \
  XDG_CONFIG_HOME=/cua/home-ref/.config XDG_DATA_HOME=/cua/home-ref/.local/share \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1 \
  GODOT_SILENCE_ROOT_WARNING=1 \
  xterm -geometry 120x8+960+830 -T "REFERENCE terminal" \
    -e /opt/gold/bin/godot --editor --path "/cua/ref/$proj" --rendering-driver opengl3 --single-window --windowed --resolution 940x800 --position 960,0 \
    >/dev/null 2>&1 </dev/null &
expect_scene=0
grep -q 'run/main_scene' "/cua/ref/$proj/project.godot" 2>/dev/null && expect_scene=1
ready=0
seen_win=""
for i in $(seq 1 40); do
  gpid=$(pgrep -n -f "^/opt/gold/bin/godot --editor --path /cua/ref/$proj" 2>/dev/null)
  if [ -n "$gpid" ]; then
    w=$(DISPLAY="${DISPLAY:-:1}" xdotool search --onlyvisible --pid "$gpid" 2>/dev/null | tail -1)
    if [ -n "$w" ]; then
      title=$(DISPLAY="${DISPLAY:-:1}" xdotool getwindowname "$w" 2>/dev/null || true)
      case "$title" in
        *" - Godot Engine"*)
          seen_win="$w"
          if [ "$expect_scene" = 0 ]; then
            ready=1; break
          fi
          case "$title" in
            *".tscn - "*|*"(*) - "*)
              ready=1; break ;;
          esac
          ;;
      esac
    fi
  fi
  sleep 0.5
done
if [ "$ready" = 0 ] && [ -n "$seen_win" ]; then
  w="$seen_win"; ready=1
fi
if [ "$ready" = 1 ]; then
  DISPLAY="${DISPLAY:-:1}" xdotool windowmove "$w" 960 0 windowsize "$w" 940 800 >/dev/null 2>&1 || true
  geom=$(DISPLAY="${DISPLAY:-:1}" xdotool getdisplaygeometry 2>/dev/null | awk '{print $1 "x" $2}')
  echo "LAUNCHER_STATUS: OK role=reference project=$proj native_display=${geom:-1920x1000}"
  exit 0
fi
echo "LAUNCHER_STATUS: INFRA_PRECONDITION_FAILED role=reference reason=startup_timeout project=$proj timeout_s=20"
exit 75
X

cat > /cua/priv/stop-all <<'X'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null
pkill -KILL -f '^/opt/gold/bin/godot( |$)' 2>/dev/null
pkill -KILL -f '^xterm .*-T REFERENCE terminal ' 2>/dev/null
sleep 1; echo "stopped"
X

cat > /cua/priv/drag <<'X'
#!/bin/sh
[ $# -ge 4 ] || { echo "usage: /cua/bin/drag X1 Y1 X2 Y2 [BUTTON]" >&2; exit 2; }
for v in "$1" "$2" "$3" "$4" "${5:-1}"; do
  case $v in ''|*[!0-9]*) echo "drag: integer coordinates required, got '$v'" >&2; exit 2;; esac
done
b=${5:-1}
case $b in 1|2|3) ;; *) echo "drag: button must be 1, 2, or 3, got '$b'" >&2; exit 2;; esac
export DISPLAY="${DISPLAY:-:1}"
geom=$(xdotool getdisplaygeometry 2>/dev/null || true)
set -- $geom "$1" "$2" "$3" "$4" "$b"
if [ $# -eq 7 ]; then
  dw=$1; dh=$2; x1=$3; y1=$4; x2=$5; y2=$6; b=$7
  if [ "$x1" -ge "$dw" ] || [ "$x2" -ge "$dw" ] || [ "$y1" -ge "$dh" ] || [ "$y2" -ge "$dh" ]; then
    echo "drag: coordinates ($x1,$y1)->($x2,$y2) exceed display bounds ${dw}x${dh}" >&2
    exit 2
  fi
  set -- "$x1" "$y1" "$x2" "$y2" "$b"
else
  # getdisplaygeometry unavailable; restore original args
  shift $(( $# - 5 ))
fi
n=10
xdotool mousemove "$1" "$2" || exit 1
sleep 0.4
xdotool mousedown "$b" || exit 1
sleep 0.3
i=1
while [ $i -le $n ]; do
  xdotool mousemove $(( $1 + ($3 - $1) * i / n )) $(( $2 + ($4 - $2) * i / n )) || exit 1
  sleep 0.08
  i=$((i + 1))
done
sleep 0.3
xdotool mouseup "$b" || exit 1
sleep 0.3
echo "dragged button $b from $1,$2 to $3,$4"
X

cat > /cua/priv/reset <<'X'
#!/bin/sh
/cua/priv/stop-all >/dev/null 2>&1
pkill -KILL -f 'Xephyr :2' 2>/dev/null || true
rm -f /tmp/.X11-unix/X2 /tmp/.X2-lock
DISPLAY="${DISPLAY:-:1}" wmctrl -s 0 >/dev/null 2>&1 || true
for d in /cua/sub /cua/ref /cua/home-sub /cua/home-ref; do
  find "$d" -mindepth 1 -xdev -delete || exit 1
done
cp -a /cua/projects/demo_2d /cua/projects/demo_3d /cua/projects/demo_anim /cua/projects/demo_shader /cua/projects/demo_empty /cua/sub/ || exit 1
cp -a /cua/projects/demo_2d /cua/projects/demo_3d /cua/projects/demo_anim /cua/projects/demo_shader /cua/projects/demo_empty /cua/ref/ || exit 1
chown -R -h 10001:10001 /cua/sub /cua/home-sub && chmod 700 /cua/sub /cua/home-sub
X

install -m 700 "$here/inspect.py" /cua/priv/inspect
chmod 700 /cua/priv /cua/priv/*

install -m 755 "$here/cua_broker.py" /cua/bin/cua_broker.py
for op in run-submission run-reference stop-all reset inspect drag; do
  cat > "/cua/bin/$op" <<WRAP
#!/bin/sh
exec python3 -I /cua/bin/cua_broker.py call /cua/broker/sock $op "\$@"
WRAP
  chmod 755 "/cua/bin/$op"
done
chmod 755 /cua/bin
/cua/priv/reset || { echo "[cua] reset failed" >&2; exit 1; }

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
# Remove XFWM Ctrl+F1..F4 workspace grabs (both default and custom) and lock to a single workspace
DISPLAY=:1 xfconf-query -c xfwm4 -p /general/workspace_count -s 1 >/dev/null 2>&1 || true
for fk in F1 F2 F3 F4; do
  DISPLAY=:1 xfconf-query -c xfce4-keyboard-shortcuts -p "/xfwm4/default/<Primary>${fk}" -r >/dev/null 2>&1 || true
  DISPLAY=:1 xfconf-query -c xfce4-keyboard-shortcuts -p "/xfwm4/custom/<Primary>${fk}" -r >/dev/null 2>&1 || true
done
DISPLAY=:1 wmctrl -n 1 >/dev/null 2>&1 || true
DISPLAY=:1 wmctrl -s 0 >/dev/null 2>&1 || true

DISPLAY=:1 setsid python3 -I "$here/cua_broker.py" serve /cua/broker/sock >> "$LOGS/broker.log" 2>&1 < /dev/null &
broker_pid=$!
for i in $(seq 1 20); do [ -S /cua/broker/sock ] && break; sleep 0.25; done
[ -S /cua/broker/sock ] || { echo "CUA broker failed to start" >&2; exit 1; }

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
  --reset-cmd /cua/priv/reset --enable-bash --bash-user inspector \
  --block-pattern '/app/rebuild|rebuild/bin::refused: start the submission with /cua/bin/run-submission' \
  --block-pattern "^(?=[\\s\\S]*(/cua/sub|sub/))[\\s\\S]*(?<!/cua/bin/inspect )(?<![\\w/.-])($READERS)(?![\\w/.-])::refused: read files under /cua/sub with /cua/bin/inspect REL_PATH" \
  --judge-bash-output '^\s*/cua/bin/(inspect|run-submission|run-reference)([ \t]+[^;&|<>`$\n]+)?$' \
  --judge-bash-output-chars 12000 \
  --evidence-reruns 1 \
  --unmeasured exclude --max-unmeasured-weight 0.2 \
  --explorer-model anthropic:claude-opus-5-5 --judge-model anthropic:claude-opus-5-5 \
  --timeout-s 900 --infra-retries 3 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
  --trace-name swem2.godot-rebuild.test_accuracy.jugde.cua_rubric
rc=$?
kill $watchdog $broker_pid 2>/dev/null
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

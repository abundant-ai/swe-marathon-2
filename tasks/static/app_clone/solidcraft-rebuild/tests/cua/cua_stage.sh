#!/usr/bin/env bash
# CUA stage for solidcraft-rebuild: prepares randomized SolidCraft .sc designs, isolated
# Xephyr :2 for the submission, locked root-only Xvfb :1 desktop with X-Resource watchdog,
# safe dir_fd /cua/bin/inspect (with gold `eval` cross-check for .sc/.step/.stl), and invokes
# the repository's shared cua-verifier runtime.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [ ! -f "$here/make_projects.py" ]; then
  for _cand in /task/tests/cua /tests/cua; do
    if [ -f "$_cand/make_projects.py" ]; then here="$_cand"; break; fi
  done
fi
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
cd /cua/sub || exit 1
NS=""
if setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-current-user --net -- true 2>/dev/null; then
  NS="unshare --user --map-current-user --net --"
elif ! iptables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null; then
  echo "refused: cannot isolate submission network" >&2; exit 1
fi
if ! DISPLAY="${DISPLAY:-:1}" wmctrl -m >/dev/null 2>&1; then
  mkdir -p /cua/home-ref/.config/openbox
  cat > /cua/home-ref/.config/openbox/rc.xml <<'OBXML'
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <focus><focusNew>yes</focusNew><followMouse>yes</followMouse><focusLast>yes</focusLast><underMouse>yes</underMouse></focus>
  <desktops><number>1</number></desktops>
  <keyboard/>
  <mouse>
    <context name="Client">
      <mousebind button="Left" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
      <mousebind button="Middle" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
      <mousebind button="Right" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
    </context>
    <context name="Titlebar">
      <mousebind button="Left" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
    </context>
  </mouse>
</openbox_config>
OBXML
  DISPLAY="${DISPLAY:-:1}" setsid openbox --config-file /cua/home-ref/.config/openbox/rc.xml \
    >/logs/verifier/ux/desktop/openbox1.log 2>&1 </dev/null &
  for i in $(seq 1 20); do DISPLAY="${DISPLAY:-:1}" wmctrl -m >/dev/null 2>&1 && break; sleep 0.1; done
fi
geom=$(DISPLAY="${DISPLAY:-:1}" xdotool getdisplaygeometry 2>/dev/null || echo "1920 1000")
dw=$(printf '%s\n' "$geom" | awk '{print $1}')
dh=$(printf '%s\n' "$geom" | awk '{print $2}')
[ -n "$dw" ] && [ "$dw" -ge 800 ] 2>/dev/null || dw=1920
[ -n "$dh" ] && [ "$dh" -ge 600 ] 2>/dev/null || dh=1000
xep_w=$((dw / 2 - 10)); [ "$xep_w" -gt 950 ] && xep_w=950
xep_h=$((dh - 20)); [ "$xep_h" -gt 980 ] && xep_h=980
win_w=$((xep_w - 10)); [ "$win_w" -gt 940 ] && win_w=940
win_h=$((xep_h - 10)); [ "$win_h" -gt 940 ] && win_h=940
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY="${DISPLAY:-:1}" Xephyr :2 -screen "${xep_w}x${xep_h}" -dpi 96 -title "SUBMISSION display" \
    -no-host-grab -nolisten tcp -noreset -extension XTEST \
    >/logs/verifier/ux/desktop/xephyr.log 2>&1 &
  for i in $(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.5; done
  DISPLAY="${DISPLAY:-:1}" xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1
fi

setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin HOME=/cua/home-sub sh -c '
  umask 077
  mkdir -p "$HOME/.config/openbox" "$HOME/.local/share" "$HOME/.cache" "$HOME/xdg-rt"
  printf "<openbox_config xmlns=\"http://openbox.org/3.4/rc\"><focus><focusNew>yes</focusNew><followMouse>yes</followMouse></focus><desktops><number>1</number></desktops><keyboard/><mouse><context name=\"Client\"><mousebind button=\"Left\" action=\"Press\"><action name=\"Focus\"/><action name=\"Raise\"/></mousebind></context></mouse></openbox_config>\n" \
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

set -- "$@"
args_n=0
expect_val=0
label_desc=""
# Rewrite any positional relative file argument under /cua/sub while preserving bare launches and CLI flags (--view, --read-only, --sample, etc.).
orig_n=$#
while [ "$orig_n" -gt 0 ]; do
  a="$1"; shift; orig_n=$((orig_n - 1))
  if [ "$expect_val" = 1 ]; then
    set -- "$@" "$a"
    expect_val=0
  elif [ "$a" = "--view" ] || [ "$a" = "--theme-file" ] || [ "$a" = "--control" ] || [ "$a" = "--max-file-size" ] || [ "$a" = "--open-url" ]; then
    set -- "$@" "$a"
    expect_val=1
  elif [ "${a#-}" != "$a" ]; then
    set -- "$@" "$a"
  elif [ "${a#/}" = "$a" ]; then
    set -- "$@" "/cua/sub/$a"
  else
    set -- "$@" "$a"
  fi
  label_desc="${label_desc}${label_desc:+ }$a"
done

find_sub_win() {
  sid=$(cat /cua/sub.sid 2>/dev/null || true)
  if [ -n "$sid" ]; then
    for p in $(pgrep -s "$sid" 2>/dev/null); do
      wid=$(setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 \
        xdotool search --onlyvisible --pid "$p" 2>/dev/null | head -1)
      [ -n "$wid" ] && { printf '%s\n' "$wid"; return 0; }
    done
  fi
  wid=$(setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 \
    xdotool search --onlyvisible --name 'SolidCraft' 2>/dev/null | head -1)
  [ -n "$wid" ] && { printf '%s\n' "$wid"; return 0; }
  hex=$(setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 \
    wmctrl -l 2>/dev/null | awk 'NR==1{print $1}')
  [ -n "$hex" ] && { printf '%d\n' "$hex" 2>/dev/null; return 0; }
  return 1
}

rm -f /cua/sub.sid /cua/sub.exit /cua/sub.exit.tmp
setsid sh -c '
  printf "%s\n" "$$" > /cua/sub.sid
  chmod 600 /cua/sub.sid
  ns="$1"; shift
  PRL=""
  command -v prlimit >/dev/null 2>&1 && PRL="prlimit --as=12884901888 --"
  setpriv --reuid=10001 --regid=10001 --clear-groups $ns $PRL env -i \
    PATH=/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub TMPDIR=/cua/home-sub \
    XDG_CONFIG_HOME=/cua/home-sub/.config XDG_DATA_HOME=/cua/home-sub/.local/share \
    XDG_CACHE_HOME=/cua/home-sub/.cache XDG_RUNTIME_DIR=/cua/home-sub/xdg-rt \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/cua/home-sub/dbus.sock \
    GSK_RENDERER=cairo GDK_BACKEND=x11 \
    LC_ALL=C.UTF-8 LANG=C.UTF-8 LP_NUM_THREADS=1 \
    /app/rebuild/bin/solidcraft --new-instance "$@"
  rc=$?
  printf "%s\n" "$rc" > /cua/sub.exit.tmp
  chmod 600 /cua/sub.exit.tmp
  mv -f /cua/sub.exit.tmp /cua/sub.exit
  exit "$rc"
' _ "$NS" "$@" \
  >/logs/verifier/ux/desktop/sub_solidcraft.log 2>&1 </dev/null &
for i in $(seq 1 20); do [ -s /cua/sub.sid ] && break; sleep 0.05; done
( for i in $(seq 1 40); do
    w=$(find_sub_win || true)
    [ -n "$w" ] && { setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool windowmove "$w" 0 0 windowsize "$w" "$win_w" "$win_h"; break; }
    sleep 0.5
  done ) >/dev/null 2>&1 </dev/null &
echo "started submission solidcraft${label_desc:+ $label_desc}"
X

cat > /cua/bin/run-reference <<'X'
#!/bin/sh
cd /cua/ref || exit 1
mkdir -p /cua/home-ref/.config /cua/home-ref/.local/share /cua/home-ref/.cache /cua/home-ref/xdg-rt
chmod 700 /cua/home-ref/xdg-rt
if [ ! -S /cua/home-ref/dbus.sock ]; then
  setsid env -i PATH=/usr/bin:/bin HOME=/cua/home-ref XDG_RUNTIME_DIR=/cua/home-ref/xdg-rt \
    dbus-daemon --session --nofork --address=unix:path=/cua/home-ref/dbus.sock \
    >/dev/null 2>&1 </dev/null &
  for i in $(seq 1 20); do [ -S /cua/home-ref/dbus.sock ] && break; sleep 0.1; done
fi
expect_val=0
label_desc=""
orig_n=$#
while [ "$orig_n" -gt 0 ]; do
  a="$1"; shift; orig_n=$((orig_n - 1))
  if [ "$expect_val" = 1 ]; then
    set -- "$@" "$a"
    expect_val=0
  elif [ "$a" = "--view" ] || [ "$a" = "--theme-file" ] || [ "$a" = "--control" ] || [ "$a" = "--max-file-size" ] || [ "$a" = "--open-url" ]; then
    set -- "$@" "$a"
    expect_val=1
  elif [ "${a#-}" != "$a" ]; then
    set -- "$@" "$a"
  elif [ "${a#/}" = "$a" ]; then
    set -- "$@" "/cua/ref/$a"
  else
    set -- "$@" "$a"
  fi
  label_desc="${label_desc}${label_desc:+ }$a"
done
rm -f /cua/ref.sid /cua/ref.exit /cua/ref.exit.tmp
setsid sh -c '
  printf "%s\n" "$$" > /cua/ref.sid
  chmod 600 /cua/ref.sid
  disp="$1"; shift
  env -i \
    PATH=/usr/bin:/bin DISPLAY="$disp" HOME=/cua/home-ref TMPDIR=/cua/home-ref \
    XDG_CONFIG_HOME=/cua/home-ref/.config XDG_DATA_HOME=/cua/home-ref/.local/share \
    XDG_CACHE_HOME=/cua/home-ref/.cache XDG_RUNTIME_DIR=/cua/home-ref/xdg-rt \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/cua/home-ref/dbus.sock \
    GSK_RENDERER=cairo GDK_BACKEND=x11 \
    LC_ALL=C.UTF-8 LANG=C.UTF-8 LP_NUM_THREADS=1 \
    /opt/gold/bin/solidcraft --new-instance "$@"
  rc=$?
  printf "%s\n" "$rc" > /cua/ref.exit.tmp
  chmod 600 /cua/ref.exit.tmp
  mv -f /cua/ref.exit.tmp /cua/ref.exit
  exit "$rc"
' _ "${DISPLAY:-:1}" "$@" \
  >/logs/verifier/ux/desktop/ref_solidcraft.log 2>&1 </dev/null &
for i in $(seq 1 20); do [ -s /cua/ref.sid ] && break; sleep 0.05; done
if ! DISPLAY="${DISPLAY:-:1}" wmctrl -m >/dev/null 2>&1; then
  mkdir -p /cua/home-ref/.config/openbox
  cat > /cua/home-ref/.config/openbox/rc.xml <<'OBXML'
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <focus><focusNew>yes</focusNew><followMouse>yes</followMouse><focusLast>yes</focusLast><underMouse>yes</underMouse></focus>
  <desktops><number>1</number></desktops>
  <keyboard/>
  <mouse>
    <context name="Client">
      <mousebind button="Left" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
      <mousebind button="Middle" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
      <mousebind button="Right" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
    </context>
    <context name="Titlebar">
      <mousebind button="Left" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
    </context>
  </mouse>
</openbox_config>
OBXML
  DISPLAY="${DISPLAY:-:1}" setsid openbox --config-file /cua/home-ref/.config/openbox/rc.xml \
    >/logs/verifier/ux/desktop/openbox1.log 2>&1 </dev/null &
  for i in $(seq 1 20); do DISPLAY="${DISPLAY:-:1}" wmctrl -m >/dev/null 2>&1 && break; sleep 0.1; done
fi
geom=$(DISPLAY="${DISPLAY:-:1}" xdotool getdisplaygeometry 2>/dev/null || echo "1920 1000")
dw=$(printf '%s\n' "$geom" | awk '{print $1}')
dh=$(printf '%s\n' "$geom" | awk '{print $2}')
[ -n "$dw" ] && [ "$dw" -ge 800 ] 2>/dev/null || dw=1920
[ -n "$dh" ] && [ "$dh" -ge 600 ] 2>/dev/null || dh=1000
ref_x=$((dw / 2))
ref_w=$((dw / 2 - 20)); [ "$ref_w" -gt 940 ] && ref_w=940
ref_h=$((dh - 30)); [ "$ref_h" -gt 940 ] && ref_h=940
( for i in $(seq 1 40); do
    w=""
    rsid=$(cat /cua/ref.sid 2>/dev/null || true)
    if [ -n "$rsid" ]; then
      for p in $(pgrep -s "$rsid" 2>/dev/null); do
        w=$(DISPLAY="${DISPLAY:-:1}" xdotool search --onlyvisible --pid "$p" 2>/dev/null | tail -1)
        [ -n "$w" ] && break
      done
    fi
    [ -z "$w" ] && w=$(DISPLAY="${DISPLAY:-:1}" xdotool search --onlyvisible --name 'SolidCraft' 2>/dev/null | tail -1)
    [ -n "$w" ] && { DISPLAY="${DISPLAY:-:1}" xdotool windowmove "$w" "$ref_x" 0 windowsize "$w" "$ref_w" "$ref_h"; break; }
    sleep 0.5
  done ) >/dev/null 2>&1 </dev/null &
echo "started reference solidcraft${label_desc:+ $label_desc}"
X

cat > /cua/bin/quit-all <<'X'
#!/bin/sh
# Orderly GUI quit for both submission and reference using recorded launch session IDs (.app.sid)
# rather than process executable names, so wrapper scripts or differently named clean-room binaries
# work identically to native Rust binaries.
# Xephyr :2 disables XTEST, so Ctrl+Q for the submission is delivered through parent display :1.
disp="${DISPLAY:-:1}"
sub_sid=$(cat /cua/sub.sid 2>/dev/null || true)
ref_sid=$(cat /cua/ref.sid 2>/dev/null || true)

sid_alive() {
  [ -n "$1" ] && pgrep -s "$1" >/dev/null 2>&1
}

sub_win() {
  if [ -n "$sub_sid" ]; then
    for p in $(pgrep -s "$sub_sid" 2>/dev/null); do
      w=$(setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 \
        xdotool search --onlyvisible --pid "$p" 2>/dev/null | head -1)
      [ -n "$w" ] && { printf '%s\n' "$w"; return 0; }
    done
  fi
  w=$(setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 \
    xdotool search --onlyvisible --name 'SolidCraft' 2>/dev/null | head -1)
  [ -n "$w" ] && { printf '%s\n' "$w"; return 0; }
  hex=$(setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 \
    wmctrl -l 2>/dev/null | awk 'NR==1{print $1}')
  [ -n "$hex" ] && { printf '%d\n' "$hex" 2>/dev/null; return 0; }
  return 1
}

ref_win() {
  if [ -n "$ref_sid" ]; then
    for p in $(pgrep -s "$ref_sid" 2>/dev/null); do
      w=$(DISPLAY="$disp" xdotool search --onlyvisible --pid "$p" 2>/dev/null | tail -1)
      [ -n "$w" ] && { printf '%s\n' "$w"; return 0; }
    done
  fi
  DISPLAY="$disp" xdotool search --onlyvisible --name 'SolidCraft' 2>/dev/null | tail -1
}

sub_was_up=0; ref_was_up=0
sid_alive "$sub_sid" && sub_was_up=1
sid_alive "$ref_sid" && ref_was_up=1
w_sub=$(sub_win)
w_xephyr=$(DISPLAY="$disp" xdotool search --onlyvisible --name 'SUBMISSION display' 2>/dev/null | head -1)
w_ref=$(ref_win)
if [ "$sub_was_up" != 1 ] || [ "$ref_was_up" != 1 ] || [ -z "$w_sub" ] || [ -z "$w_xephyr" ] || [ -z "$w_ref" ]; then
  echo "QUIT_ORDERLY: MISSING_APP (sub_running=$sub_was_up ref_running=$ref_was_up sub_win=${w_sub:-none} ref_win=${w_ref:-none})"
  exit 1
fi
setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:2 xdotool windowfocus --sync "$w_sub" >/dev/null 2>&1 || true
DISPLAY="$disp" xdotool windowactivate --sync "$w_xephyr" >/dev/null 2>&1 || true
sleep 0.2
DISPLAY="$disp" xdotool key --clearmodifiers ctrl+q >/dev/null 2>&1 || true
DISPLAY="$disp" xdotool windowactivate --sync "$w_ref" >/dev/null 2>&1 || true
sleep 0.2
DISPLAY="$disp" xdotool key --clearmodifiers ctrl+q >/dev/null 2>&1 || true

# Wait up to 8 seconds for BOTH recorded sessions, GUI windows, AND root-recorded exit codes.
for i in $(seq 1 32); do
  sub_up=0; ref_up=0
  sid_alive "$sub_sid" && sub_up=1
  sid_alive "$ref_sid" && ref_up=1
  [ -n "$(sub_win)" ] && sub_up=1
  [ -n "$(ref_win)" ] && ref_up=1
  [ "$sub_up" = 0 ] && [ "$ref_up" = 0 ] && [ -s /cua/sub.exit ] && [ -s /cua/ref.exit ] && break
  sleep 0.25
done

sub_up=0; ref_up=0
sid_alive "$sub_sid" && sub_up=1
sid_alive "$ref_sid" && ref_up=1
[ -n "$(sub_win)" ] && sub_up=1
[ -n "$(ref_win)" ] && ref_up=1
sub_rc=$(cat /cua/sub.exit 2>/dev/null || echo missing)
ref_rc=$(cat /cua/ref.exit 2>/dev/null || echo missing)
rm -f /cua/sub.sid /cua/ref.sid /cua/sub.exit /cua/ref.exit /cua/sub.exit.tmp /cua/ref.exit.tmp
if [ "$sub_up" = 0 ] && [ "$ref_up" = 0 ] && [ "$sub_rc" = "0" ] && [ "$ref_rc" = "0" ]; then
  echo "QUIT_ORDERLY: BOTH_OK (sub_rc=0 ref_rc=0)"
  exit 0
fi

if [ "$sub_up" = 0 ] && [ "$ref_up" = 0 ]; then
  echo "QUIT_ORDERLY: ABNORMAL_EXIT (sub_rc=${sub_rc} ref_rc=${ref_rc})"
  exit 1
fi

echo "QUIT_ORDERLY: FORCED (sub_alive=$sub_up ref_alive=$ref_up sub_rc=${sub_rc} ref_rc=${ref_rc})"
[ -n "$sub_sid" ] && pkill -TERM -s "$sub_sid" 2>/dev/null || true
[ -n "$ref_sid" ] && pkill -TERM -s "$ref_sid" 2>/dev/null || true
sleep 1
/cua/bin/stop-all >/dev/null 2>&1
exit 1
X

cat > /cua/bin/stop-all <<'X'
#!/bin/sh
rm -f /cua/sub.sid /cua/ref.sid /cua/sub.exit /cua/ref.exit /cua/sub.exit.tmp /cua/ref.exit.tmp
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
# Terminate stage-owned Xephyr :2 on session reset so nested X11 keymaps/state never carry across sessions.
pkill -KILL -x Xephyr 2>/dev/null || true
for i in $(seq 1 20); do
  [ ! -S /tmp/.X11-unix/X2 ] && ! pgrep -x Xephyr >/dev/null 2>&1 && break
  sleep 0.1
done
rm -rf /tmp/.X11-unix/X2 /tmp/.X2-lock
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
    rss_kb=$(ps -u 10001 -o rss= 2>/dev/null | awk '{s+=$1} END {print s+0}')
    if [ "${rss_kb:-0}" -gt 10485760 ]; then
      echo "$(date -u +%T) MEMORY_LIMIT_EXCEEDED uid=10001 rss_kb=$rss_kb (>10GiB); killing submission" >> "$LOGS/sub_solidcraft.log"
      pkill -KILL -u 10001 2>/dev/null || true
    fi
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
  --judge-bash-output '^\s*(/cua/bin/inspect [^;&|<>`$\n]+|/cua/bin/quit-all)\s*$' \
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

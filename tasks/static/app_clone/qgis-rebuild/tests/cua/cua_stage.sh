#!/usr/bin/env bash
# Side-by-side CUA desktop GUI verification stage for qgis-rebuild.
#
# Isolation guarantees:
# - Every root Python invocation uses `-I` with root-owned `HOME=/root`,
#   `TMPDIR=/var/lib/qgis-grade/tmp`, and `cd /` before any privilege drop.
# - Desktop Xvfb `:1` uses a root-only cookie (`/cua/x/server1.xauth`).
# - SUBMISSION runs in nested Xephyr `:2` (left half) as UID 10001 with its own
#   cookie (`/cua/home-sub/.Xauthority` for `:2` only), clean `env -i`, and
#   `nonet.py` seccomp no-network filter.
# - REFERENCE runs in nested Xephyr `:3` (right half) with root-only `/cua/ref`
#   and `/cua/home-ref` (`0700`), completely inaccessible to UID 10001.
# - Judge-visible bash output is restricted strictly to `/cua/bin/show`.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)

mkdir -p /var/lib/qgis-grade/tmp /var/lib/qgis-work
chmod 700 /var/lib/qgis-grade /var/lib/qgis-grade/tmp
chmod 711 /var/lib/qgis-work
export HOME=/root
export TMPDIR=/var/lib/qgis-grade/tmp
export LC_ALL=C.UTF-8
export LANG=C.UTF-8
cd /

_cua_cleanup() {
  pkill -KILL -u 10001 2>/dev/null || true
  pkill -KILL -u 10100 2>/dev/null || true
  pkill -KILL -f '[/]opt/gold/bin/qgis' 2>/dev/null || true
  if [ -f /cua/x/stage.pids ]; then
    while read -r pid; do
      [ -n "$pid" ] && kill -KILL -- "-$pid" "$pid" 2>/dev/null || true
    done < /cua/x/stage.pids
  fi
  pkill -KILL -f "Xephyr :[23]" 2>/dev/null || true
  pkill -KILL -f "^openbox" 2>/dev/null || true
  pkill -KILL -f "Xvfb :1 " 2>/dev/null || true
}
trap _cua_cleanup EXIT INT TERM

W=1600
H=900
NW=796
NH=836
UX=/logs/verifier/ux

mkdir -p "$UX" && chmod 700 "$UX"
rm -rf /cua
mkdir -p /cua/projects /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/bin /cua/x
chmod 755 /cua /cua/bin /cua/projects /cua/sub /cua/home-sub
chmod 700 /cua/ref /cua/home-ref /cua/x

# Generate per-trial city flood-exposure GIS scenario (supports optional persisted QGIS_CUA_SEED).
/opt/cmp/bin/python -I "$here/make_projects.py" /cua/projects ${QGIS_CUA_SEED:+"$QGIS_CUA_SEED"} > "$UX/make_projects.log" 2>&1 \
  || { echo "[cua] failed to generate trial GIS scenario (see make_projects.log)" >&2; exit 1; }
mv /cua/projects/params.json "$UX/params.json"
chmod 600 "$UX/params.json"
chmod -R a+rX /cua/projects

cp -a /cua/projects/. /cua/sub/
cp -a /cua/projects/. /cua/ref/
chown -R 10001:10001 /cua/sub /cua/home-sub
chmod -R go-rwx /cua/ref /cua/home-ref

install -m 644 "$here/../verifier/nonet.py" /cua/bin/nonet.py
install -m 700 "$here/show.py" /cua/bin/show_impl.py
cat > /cua/bin/show <<'EOF'
#!/bin/sh
cd / || exit 1
exec env -i PATH=/usr/bin:/bin HOME=/root TMPDIR=/var/lib/qgis-grade/tmp \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 /opt/cmp/bin/python -I /cua/bin/show_impl.py "$@"
EOF
chmod 700 /cua/bin/show

# Generate isolated X11 cookies for displays :1 (desktop), :2 (sub), :3 (ref).
export XAUTHORITY=/cua/x/root.xauth
rm -f /cua/x/root.xauth /cua/x/server*.xauth
for d in 1 2 3; do
  xauth -q -f /cua/x/root.xauth add ":$d" . "$(mcookie)"
  xauth -q -f /cua/x/root.xauth extract "/cua/x/server$d.xauth" ":$d"
  chmod 600 "/cua/x/server$d.xauth"
done
xauth -q -f /cua/x/root.xauth extract /cua/home-sub/.Xauthority :2
chown 10001:10001 /cua/home-sub/.Xauthority
chmod 600 /cua/home-sub/.Xauthority

# Start desktop Xvfb :1 with root-only Xauth and lightweight openbox WM.
: > /cua/x/stage.pids
chmod 600 /cua/x/stage.pids
rm -rf /tmp/.X1-lock /tmp/.X11-unix/X1
setsid nohup Xvfb :1 -screen 0 "${W}x${H}x24" -auth /cua/x/server1.xauth -nolisten tcp \
  >/cua/x/xvfb1.log 2>&1 </dev/null &
echo $! >> /cua/x/stage.pids
for _ in $(seq 100); do [ -S /tmp/.X11-unix/X1 ] && break; sleep 0.1; done
DISPLAY=:1 xdpyinfo >/dev/null 2>&1 || { echo "[cua] desktop Xvfb :1 failed" >&2; exit 1; }
DISPLAY=:1 setsid nohup openbox >/cua/x/openbox.log 2>&1 </dev/null &
echo $! >> /cua/x/stage.pids
sleep 0.5

# Nested Xephyr launcher (restarts Xephyr if requested screen dimensions differ).
cat > /cua/bin/nested <<EOF
#!/bin/sh
n=\$1; title=\$2; x=\$3; w=\${4:-${NW}}; h=\${5:-${NH}}
export XAUTHORITY=/cua/x/root.xauth
need_start=1
if DISPLAY=:\$n xdpyinfo >/dev/null 2>&1; then
  cur_dim=\$(DISPLAY=:\$n xdpyinfo 2>/dev/null | awk '/dimensions:/ {print \$2; exit}')
  if [ "\$cur_dim" = "\${w}x\${h}" ]; then
    need_start=0
  else
    pkill -KILL -f "Xephyr :\$n " 2>/dev/null || true
    sleep 0.3
  fi
fi
if [ "\$need_start" -eq 1 ]; then
  rm -rf "/tmp/.X\${n}-lock" "/tmp/.X11-unix/X\${n}"
  DISPLAY=:1 setsid nohup Xephyr :\$n -screen "\${w}x\${h}" -title "\$title" \
    -auth "/cua/x/server\${n}.xauth" -nolisten tcp -no-host-grab \
    >"/cua/x/xephyr\${n}.log" 2>&1 </dev/null &
  echo \$! >> /cua/x/stage.pids
  for _ in \$(seq 100); do DISPLAY=:\$n xdpyinfo >/dev/null 2>&1 && break; sleep 0.1; done
fi
w_id=\$(DISPLAY=:1 xdotool search --name "^\$title\\\$" | head -1)
[ -n "\$w_id" ] && DISPLAY=:1 xdotool windowmove "\$w_id" "\$x" 0
EOF

# Seed minimal identical first-run config so welcome splash/news dialogs do not differ.
cat > /cua/bin/seed-home <<'EOF'
#!/bin/sh
home_dir=$1
mkdir -p "$home_dir/.config/QGIS" "$home_dir/.local/share/QGIS/QGIS3/profiles/default/QGIS" "$home_dir/.cache" "$home_dir/tmp"
cat > "$home_dir/.local/share/QGIS/QGIS3/profiles/default/QGIS/QGIS3.ini" <<'INI'
[qgis]
showTips340=false
firstRunVersionFlag=34006
checkVersion=false
[app]
news-feed\httpsfeedqgisorg\disabled=true
INI
EOF

cat > /cua/bin/run-submission <<'EOF'
#!/bin/sh
/cua/bin/nested 2 SUBMISSION 0
cd / || exit 1
exec env -i PATH=/usr/bin:/bin HOME=/root TMPDIR=/var/lib/qgis-grade/tmp \
  /usr/bin/python3 -I /cua/bin/nonet.py setpriv --reuid=10001 --regid=10001 --clear-groups \
  env -i PATH=/usr/bin:/bin DISPLAY=:2 XAUTHORITY=/cua/home-sub/.Xauthority \
  HOME=/cua/home-sub TMPDIR=/cua/home-sub/tmp XDG_CONFIG_HOME=/cua/home-sub/.config \
  XDG_DATA_HOME=/cua/home-sub/.local/share XDG_CACHE_HOME=/cua/home-sub/.cache \
  XDG_RUNTIME_DIR=/cua/home-sub/tmp LC_ALL=C.UTF-8 LANG=C.UTF-8 LIBGL_ALWAYS_SOFTWARE=1 \
  sh -c 'cd /cua/sub && exec /app/rebuild/bin/qgis --nologo "$@"' _ "$@"
EOF

cat > /cua/bin/run-reference <<'EOF'
#!/bin/sh
/cua/bin/nested 3 REFERENCE 800
cd /cua/ref || exit 1
exec env -i PATH=/usr/bin:/bin DISPLAY=:3 XAUTHORITY=/cua/x/root.xauth \
  HOME=/cua/home-ref TMPDIR=/cua/home-ref/tmp XDG_CONFIG_HOME=/cua/home-ref/.config \
  XDG_DATA_HOME=/cua/home-ref/.local/share XDG_CACHE_HOME=/cua/home-ref/.cache \
  XDG_RUNTIME_DIR=/cua/home-ref/tmp LC_ALL=C.UTF-8 LANG=C.UTF-8 LIBGL_ALWAYS_SOFTWARE=1 \
  /opt/gold/bin/qgis --nologo "$@"
EOF

cat > /cua/bin/run-submission-wide <<'EOF'
#!/bin/sh
/cua/bin/nested 2 SUBMISSION 0 1280 800
cd / || exit 1
exec env -i PATH=/usr/bin:/bin HOME=/root TMPDIR=/var/lib/qgis-grade/tmp \
  /usr/bin/python3 -I /cua/bin/nonet.py setpriv --reuid=10001 --regid=10001 --clear-groups \
  env -i PATH=/usr/bin:/bin DISPLAY=:2 XAUTHORITY=/cua/home-sub/.Xauthority \
  HOME=/cua/home-sub TMPDIR=/cua/home-sub/tmp XDG_CONFIG_HOME=/cua/home-sub/.config \
  XDG_DATA_HOME=/cua/home-sub/.local/share XDG_CACHE_HOME=/cua/home-sub/.cache \
  XDG_RUNTIME_DIR=/cua/home-sub/tmp LC_ALL=C.UTF-8 LANG=C.UTF-8 LIBGL_ALWAYS_SOFTWARE=1 \
  sh -c 'cd /cua/sub && exec /app/rebuild/bin/qgis --nologo "$@"' _ "$@"
EOF

cat > /cua/bin/run-reference-wide <<'EOF'
#!/bin/sh
/cua/bin/nested 3 REFERENCE 0 1280 800
cd /cua/ref || exit 1
exec env -i PATH=/usr/bin:/bin DISPLAY=:3 XAUTHORITY=/cua/x/root.xauth \
  HOME=/cua/home-ref TMPDIR=/cua/home-ref/tmp XDG_CONFIG_HOME=/cua/home-ref/.config \
  XDG_DATA_HOME=/cua/home-ref/.local/share XDG_CACHE_HOME=/cua/home-ref/.cache \
  XDG_RUNTIME_DIR=/cua/home-ref/tmp LC_ALL=C.UTF-8 LANG=C.UTF-8 LIBGL_ALWAYS_SOFTWARE=1 \
  /opt/gold/bin/qgis --nologo "$@"
EOF

cat > /cua/bin/raise-wide <<'EOF'
#!/bin/sh
title=${1:-SUBMISSION}
export XAUTHORITY=/cua/x/root.xauth
w_id=$(DISPLAY=:1 xdotool search --name "^${title}$" | head -1)
if [ -n "$w_id" ]; then
  DISPLAY=:1 xdotool windowmove "$w_id" 0 0 windowraise "$w_id" windowactivate "$w_id" 2>/dev/null || true
fi
exit 0
EOF

cat > /cua/bin/activate <<'EOF'
#!/bin/sh
target=${1:-}
export XAUTHORITY=/cua/x/root.xauth
for d in 2 3; do
  best= area=0
  if [ -n "$target" ]; then
    best=$(DISPLAY=:$d xdotool search --onlyvisible --name "$target" 2>/dev/null | tail -1)
  fi
  if [ -z "$best" ]; then
    for w in $(DISPLAY=:$d xdotool search --onlyvisible --name "." 2>/dev/null); do
      eval "$(DISPLAY=:$d xdotool getwindowgeometry --shell "$w" 2>/dev/null | grep -E '^(WIDTH|HEIGHT)=[0-9]+$')"
      a=$(( ${WIDTH:-0} * ${HEIGHT:-0} ))
      # On equal-size ties (e.g. Print Layout Designer over main window), prefer later/topmost window.
      [ "$a" -ge "$area" ] && { area=$a; best=$w; }
    done
  fi
  [ -n "$best" ] && DISPLAY=:$d xdotool windowraise "$best" windowfocus "$best" 2>/dev/null
done
exit 0
EOF

cat > /cua/bin/reset <<'EOF'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null || true
pkill -KILL -u 10100 2>/dev/null || true
pkill -KILL -f '[/]opt/gold/bin/qgis' 2>/dev/null || true
pkill -KILL -f 'Xephyr :[23]' 2>/dev/null || true
sleep 1
rm -rf /tmp/.X2-lock /tmp/.X3-lock /tmp/.X11-unix/X2 /tmp/.X11-unix/X3 /var/lib/qgis-work/show-h*
find /tmp /var/tmp /dev/shm -mindepth 1 -xdev \( -uid 10001 -o -uid 10100 \) -delete 2>/dev/null || true
for side in sub ref; do
  find "/cua/$side" -mindepth 1 -xdev -delete 2>/dev/null || true
  cp -a /cua/projects/. "/cua/$side/"
  find "/cua/home-$side" -mindepth 1 -xdev -delete 2>/dev/null || true
  /cua/bin/seed-home "/cua/home-$side"
done
for d in 2 3; do
  xauth -q -f /cua/x/root.xauth remove ":$d" 2>/dev/null || true
  xauth -q -f /cua/x/root.xauth add ":$d" . "$(mcookie)"
  rm -f "/cua/x/server$d.xauth"
  xauth -q -f /cua/x/root.xauth extract "/cua/x/server$d.xauth" ":$d"
  chmod 600 "/cua/x/server$d.xauth"
done
xauth -q -f /cua/x/root.xauth extract /cua/home-sub/.Xauthority :2
chown -R 10001:10001 /cua/sub /cua/home-sub
chmod 600 /cua/home-sub/.Xauthority
chmod -R go-rwx /cua/ref /cua/home-ref
exit 0
EOF

chmod 755 /cua/bin/nested /cua/bin/seed-home /cua/bin/run-submission /cua/bin/run-reference \
  /cua/bin/run-submission-wide /cua/bin/run-reference-wide /cua/bin/raise-wide \
  /cua/bin/activate /cua/bin/reset

/cua/bin/reset

[ -n "${QGIS_CUA_API_KEY:-}" ] || { echo "[cua] QGIS_CUA_API_KEY is not set" >&2; exit 1; }
if [ -z "${SSL_CERT_FILE:-}" ] && [ -r /etc/ssl/certs/ca-certificates.crt ]; then
  export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
fi
if [ -z "${REQUESTS_CA_BUNDLE:-}" ] && [ -r /etc/ssl/certs/ca-certificates.crt ]; then
  export REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
fi

ANTHROPIC_API_KEY="$QGIS_CUA_API_KEY" /opt/cua-venv/bin/python -I /opt/cua-venv/bin/cua-verify run \
  --rubric "$here/sessions" \
  --context-file "$here/context.md" \
  --params "$UX/params.json" \
  --out-dir "$UX" \
  --target-kind desktop --display :1 --width "$W" --height "$H" \
  --reset-cmd /cua/bin/reset \
  --enable-bash \
  --judge-bash-output '^/cua/bin/show( [A-Za-z0-9_.,:=/@%+-]+)*$' \
  --judge-bash-output-chars 6000 \
  --evidence-reruns 1 \
  --block-pattern '/app/rebuild::start the submission with /cua/bin/run-submission; its files are not evidence' \
  --block-pattern '/data/qgis-tests::recorded verifier data are off-limits to the explorer' \
  --block-pattern '/tests/::verifier source files are off-limits to the explorer' \
  --block-pattern '/opt/cmp::verifier comparison environment is off-limits to the explorer' \
  --block-pattern '/opt/cua-venv::verifier runtime is off-limits to the explorer' \
  --block-pattern '/opt/gold::start the reference with /cua/bin/run-reference; its files are off-limits' \
  --explorer-model anthropic:claude-opus-5-5 --judge-model anthropic:claude-opus-5-5 \
  --judge-concurrency 8 \
  --timeout-s 3600 --infra-retries 5 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
  --trace-name swem2.qgis-rebuild.test_accuracy.jugde.cua_rubric
rc=$?

pkill -KILL -u 10001 2>/dev/null || true
pkill -KILL -f '[/]opt/gold/bin/qgis' 2>/dev/null || true

traces="$UX/cua_traces"
if [ -d "$traces" ] && [ "$(du -sm "$traces" | cut -f1)" -gt 600 ]; then
  find "$traces" -mindepth 2 -maxdepth 2 -type d | while read -r d; do
    ls "$d"/step_*.png 2>/dev/null | sort -V | head -n -5 | xargs -r rm -f
  done
fi

/opt/cmp/bin/python -I - <<'PY' || true
import json
try:
    d = json.load(open("/logs/verifier/ux/reward-details.json"))
    for v in d.get("verdicts", []):
        print(
            f"[cua] {v.get('criterion_id')}: {v.get('status')} "
            f"({v.get('failure_source')}{', excluded' if v.get('excluded') else ''}) "
            f"{str(v.get('reason'))[:280]}"
        )
    print(f"[cua] reward {d.get('reward')}")
except Exception as e:
    print(f"[cua] no details: {e}")
PY

pkill -f "Xephyr :[23]" 2>/dev/null || true
pkill -f "^openbox" 2>/dev/null || true
pkill -f "Xvfb :1 " 2>/dev/null || true
exit $rc

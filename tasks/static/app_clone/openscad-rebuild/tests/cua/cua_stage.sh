#!/usr/bin/env bash
# CUA stage: prepares the models, the displays and the launchers, then runs the central CUA
# runtime (cua-verify, the repository's cua/ package) on the sessions in sessions/: one explorer
# session per file, each after /cua/bin/reset, then one judge call per check. Exit 0:
# /logs/verifier/ux/reward.json holds the CUA reward. Exit non-zero: grader failure (cua-verify
# exits 2 on an API or infrastructure error; the trial errors). A submission that does not start
# is a 0, not a grader failure: the judge fails its checks.
#
# A check the explorer did not show is tested once more in a fresh session (--evidence-reruns 1).
# Defect reruns are disabled so failing/partial submissions finish cleanly within the verifier
# timeout instead of doubling every session's runtime.
#
# Isolation: the explorer's desktop (:1, root) needs a cookie only root can read. Each program gets
# its own nested X server shown as a window on that desktop: the submission :2, the reference :3.
# The submission runs as uid 10001 with only :2's cookie, a clean environment and no network
# sockets (nonet.py), so it cannot reach the desktop or the reference.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
W=1600 H=900 NW=796 NH=836  # desktop; each nested screen (room for the window frame)
rm -rf /cua && mkdir -p /cua/models /cua/sub /cua/ref /cua/home-sub/.local/share /cua/home-ref/.local/share /cua/bin /cua/x
cp /data/openscad-tests/tree/gen/models/*.scad /cua/models/
cp -r "$here/models/." /cua/models/   # the realistic models (never shown to the solver)
cp -r /cua/models/. /cua/sub/; cp -r /cua/models/. /cua/ref/
chown -R 10001:10001 /cua/sub /cua/home-sub
chmod 700 /cua/ref /cua/home-ref /cua/x /cua/home-sub/.local /cua/home-sub/.local/share /cua/home-ref/.local /cua/home-ref/.local/share
chmod 755 /cua /cua/bin /cua/sub /cua/home-sub
chmod -R a+rX /cua/models
install -m 644 "$here/../verifier/nonet.py" /cua/bin/nonet.py

# X cookies: root's file has all three displays; the submission's has :2 only.
export XAUTHORITY=/cua/x/root.xauth
for d in 1 2 3; do
  xauth -q -f /cua/x/root.xauth add ":$d" . "$(mcookie)"
  xauth -q -f /cua/x/root.xauth extract "/cua/x/server$d.xauth" ":$d"
done
xauth -q -f /cua/x/root.xauth extract /cua/home-sub/.Xauthority :2
chown 10001:10001 /cua/home-sub/.Xauthority; chmod 600 /cua/home-sub/.Xauthority

# The agent's desktop; Computer1 reuses a display that is already up.
# Keep the combined desktop framebuffer private from UID 10001 (no shared framebuffer dir).
rm -rf /tmp/.X1-lock /tmp/.X11-unix/X1
setsid nohup Xvfb :1 -screen 0 "${W}x${H}x24" -auth /cua/x/server1.xauth -nolisten tcp \
  >/cua/x/xvfb1.log 2>&1 </dev/null &
for _ in $(seq 100); do [ -S /tmp/.X11-unix/X1 ] && break; sleep 0.1; done
DISPLAY=:1 xdpyinfo >/dev/null 2>&1 || { echo "[cua] desktop display did not start" >&2; exit 1; }

# Nested screens, started with their launcher's first use (after the desktop's window manager).
cat > /cua/bin/nested <<EOF
#!/bin/sh
# nested N TITLE X [W H]: start nested X server :N (titled TITLE, at x=X on the desktop) unless it runs
n=\$1; title=\$2; x=\$3; w=\${4:-${NW}}; h=\${5:-${NH}}
export XAUTHORITY=/cua/x/root.xauth
if ! DISPLAY=:\$n xdpyinfo >/dev/null 2>&1; then
  rm -rf "/tmp/.X\${n}-lock" "/tmp/.X11-unix/X\${n}"
  DISPLAY=:1 setsid nohup Xephyr :\$n -screen "\${w}x\${h}" -title "\$title" -auth /cua/x/server\$n.xauth \\
    -nolisten tcp -no-host-grab >/cua/x/xephyr\$n.log 2>&1 </dev/null &
  for _ in \$(seq 100); do DISPLAY=:\$n xdpyinfo >/dev/null 2>&1 && break; sleep 0.1; done
  w_id=\$(DISPLAY=:1 xdotool search --name "^\$title\\\$" | head -1)
  [ -n "\$w_id" ] && DISPLAY=:1 xdotool windowmove "\$w_id" "\$x" 0
fi
EOF
cat > /cua/bin/run-submission <<EOF
#!/bin/sh
# The submission on screen :2, as the agent's user, with nothing of this environment and no network.
/cua/bin/nested 2 SUBMISSION 0
exec /usr/bin/python3 -I /cua/bin/nonet.py setpriv --reuid=10001 --regid=10001 --clear-groups \\
  env -i PATH=/usr/bin:/bin DISPLAY=:2 XAUTHORITY=/cua/home-sub/.Xauthority HOME=/cua/home-sub \\
  LC_ALL=C.UTF-8 LANG=C.UTF-8 /app/rebuild/bin/openscad "\$@"
EOF
cat > /cua/bin/run-reference <<'EOF'
#!/bin/sh
# The reference on screen :3, with its own empty home.
/cua/bin/nested 3 REFERENCE 800
exec env -i PATH=/usr/bin:/bin DISPLAY=:3 XAUTHORITY=/cua/x/root.xauth HOME=/cua/home-ref \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 /opt/gold/bin/openscad "$@"
EOF
cat > /cua/bin/run-submission-wide <<'EOF'
#!/bin/sh
# The submission on wide 1280x800 screen :2, with identical isolation to run-submission.
/cua/bin/nested 2 SUBMISSION 0 1280 800
exec /usr/bin/python3 -I /cua/bin/nonet.py setpriv --reuid=10001 --regid=10001 --clear-groups \
  env -i PATH=/usr/bin:/bin DISPLAY=:2 XAUTHORITY=/cua/home-sub/.Xauthority HOME=/cua/home-sub \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 /app/rebuild/bin/openscad "$@"
EOF
cat > /cua/bin/run-reference-wide <<'EOF'
#!/bin/sh
# The reference on wide 1280x800 screen :3, with its own empty home.
/cua/bin/nested 3 REFERENCE 0 1280 800
exec env -i PATH=/usr/bin:/bin DISPLAY=:3 XAUTHORITY=/cua/x/root.xauth HOME=/cua/home-ref \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 /opt/gold/bin/openscad "$@"
EOF
cat > /cua/bin/raise-wide <<'EOF'
#!/bin/sh
# Bring the 1280x800 SUBMISSION or REFERENCE nested Xephyr screen unobscured to the front on :1.
title=${1:-SUBMISSION}
export XAUTHORITY=/cua/x/root.xauth
w_id=$(DISPLAY=:1 xdotool search --name "^${title}$" | head -1)
if [ -n "$w_id" ]; then
  DISPLAY=:1 xdotool windowmove "$w_id" 0 0 windowraise "$w_id" windowactivate "$w_id" 2>/dev/null || true
fi
exit 0
EOF
cat > /cua/bin/reset <<'EOF'
#!/bin/sh
# Before each explorer session: no program or nested display of the previous session runs, fresh
# X cookies are generated for :2 and :3, and both programs start from fresh copies of the models
# and empty settings.
pkill -KILL -u 10001; pkill -KILL -f '[/]opt/gold/bin/openscad'; pkill -KILL -f 'Xephyr :[23]'; sleep 1
rm -rf /tmp/.X2-lock /tmp/.X3-lock /tmp/.X11-unix/X2 /tmp/.X11-unix/X3
find /tmp /var/tmp /dev/shm -mindepth 1 -xdev -uid 10001 -delete 2>/dev/null || true
for side in sub ref; do
  find /cua/$side -mindepth 1 -delete; cp -r /cua/models/. /cua/$side/
  find /cua/home-$side -mindepth 1 -delete
  mkdir -p /cua/home-$side/.local/share
  chmod 700 /cua/home-$side/.local /cua/home-$side/.local/share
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
exit 0
EOF
cat > /cua/bin/activate <<'EOF'
#!/bin/sh
# Gives each program's largest visible window the input focus. No window manager runs on the
# nested screens, so nothing returns the focus to the main window after a dialog closes, and a
# Qt program shows tooltips only in its active window.
export XAUTHORITY=/cua/x/root.xauth
for d in 2 3; do
  best= area=0
  for w in $(DISPLAY=:$d xdotool search --onlyvisible --class openscad 2>/dev/null); do
    eval "$(DISPLAY=:$d xdotool getwindowgeometry --shell "$w" 2>/dev/null | grep -E '^(WIDTH|HEIGHT)=[0-9]+$')"
    a=$(( ${WIDTH:-0} * ${HEIGHT:-0} ))
    [ "$a" -gt "$area" ] && { area=$a; best=$w; }
  done
  [ -n "$best" ] && DISPLAY=:$d xdotool windowfocus "$best" 2>/dev/null
done
exit 0
EOF
# The one command whose output the judge reads (show.py: both sides and whether they match).
install -m 755 "$here/show.py" /cua/bin/show
chmod 755 /cua/bin/nested /cua/bin/run-submission /cua/bin/run-reference /cua/bin/run-submission-wide /cua/bin/run-reference-wide /cua/bin/raise-wide /cua/bin/reset /cua/bin/activate
mkdir -p /logs/verifier/ux
[ -n "${OPENSCAD_CUA_API_KEY:-}" ] || { echo "[cua] OPENSCAD_CUA_API_KEY is not set" >&2; exit 1; }
# Trust the system CA bundle (including any sandbox TLS-proxy root CA) so httpx / pydantic-ai
# does not fail with CERTIFICATE_VERIFY_FAILED against allowlisted HTTPS endpoints.
if [ -z "${SSL_CERT_FILE:-}" ] && [ -r /etc/ssl/certs/ca-certificates.crt ]; then
  export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
fi
if [ -z "${REQUESTS_CA_BUNDLE:-}" ] && [ -r /etc/ssl/certs/ca-certificates.crt ]; then
  export REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
fi
# The key goes to cua-verify only; it strips credentials from the commands its explorer runs.
ANTHROPIC_API_KEY="$OPENSCAD_CUA_API_KEY" /opt/cua-venv/bin/cua-verify run \
  --rubric "$here/sessions" --context-file "$here/context.md" \
  --out-dir /logs/verifier/ux \
  --target-kind desktop --display :1 --width "$W" --height "$H" \
  --reset-cmd /cua/bin/reset \
  --enable-bash \
  --judge-bash-output '^/cua/bin/show( [A-Za-z0-9_.,:=/@%+-]+)*$' --judge-bash-output-chars 6000 \
  --evidence-reruns 1 \
  --block-pattern '/app/rebuild::start the submission with /cua/bin/run-submission; its files are not evidence' \
  --block-pattern '/data/openscad-tests::recorded verifier data are off-limits to the explorer' \
  --block-pattern '/tests/::verifier source files are off-limits to the explorer' \
  --block-pattern '/opt/cmp::verifier comparison environment is off-limits to the explorer' \
  --block-pattern '/opt/cua-venv::verifier runtime is off-limits to the explorer' \
  --explorer-model anthropic:claude-opus-5-5 --judge-model anthropic:claude-opus-5-5 \
  --judge-concurrency 8 \
  --timeout-s 3600 --infra-retries 5 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
  --trace-name swem2.openscad-rebuild.test_accuracy.jugde.cua_rubric
rc=$?
pkill -KILL -u 10001; pkill -KILL -f '[/]opt/gold/bin/openscad'
# Every turn leaves a PNG; past 600 MB the per-step frames go (all but each run's last five), so
# the logs stay small enough to collect. The shots saved for the checks are kept.
traces=/logs/verifier/ux/cua_traces
if [ -d "$traces" ] && [ "$(du -sm "$traces" | cut -f1)" -gt 600 ]; then
  find "$traces" -mindepth 2 -maxdepth 2 -type d | while read -r d; do
    ls "$d"/step_*.png 2>/dev/null | sort -V | head -n -5 | xargs -r rm -f
  done
fi
python3 - <<'PY' || true
import json
try:
    d = json.load(open("/logs/verifier/ux/reward-details.json"))
    for v in d.get("verdicts", []):
        print(f"[cua] {v.get('criterion_id')}: {v.get('status')} ({v.get('failure_source')}"
              f"{', excluded' if v.get('excluded') else ''}"
              f"{', retests ' + str(v.get('defect_reruns')) if v.get('defect_reruns') else ''}"
              f") {str(v.get('reason'))[:300]}")
        if v.get("first_failure"):
            print(f"[cua]   overturned first verdict: {str(v['first_failure'])[:300]}")
    print(f"[cua] reward {d.get('reward')}")
except Exception as e:
    print(f"[cua] no details: {e}")
PY
pkill -f "Xephyr :[23]" ; pkill -f "Xvfb :1 " ; true
exit $rc

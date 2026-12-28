#!/usr/bin/env bash
# CUA stage: prepares the models and the folders the explorer works in, then runs the central CUA
# runtime (cua-verify, the repository's cua/ package) on the sessions in sessions/: one explorer
# session per file, each after cua_reset.py, then one judge call per criterion. Exit 0:
# /logs/verifier/ux/reward.json holds the CUA reward. Exit non-zero: grader failure (the trial
# errors). A submission that does not start is a 0, not a grader failure: the judge fails its
# criteria as a defect of the submission.
#
# Display isolation: this script starts the desktop X server (:1) itself, without TCP and without
# the abstract socket, and makes its socket file reachable only by root and the observer's group:
# root's clients (cua-verify's pointer, keys and screenshots, the window manager, Xephyr) and the
# observer's (its xdotool calls, the reference) can connect, the submission's user cannot. The
# submission gets its own nested X server (Xephyr :2, a window on the desktop titled "SUBMISSION
# display"). A watchdog also lists the desktop's clients (X-Resource PIDs, from the kernel's peer
# credentials) every two seconds; a client owned by the submission's user voids the CUA stage.
#
# Users: the explorer's shell commands (cua-verify --bash-user) run as cuaobs (uid 10002), with no
# credentials, unable to read /logs/verifier, the tests, /data or /opt/gold; the reference runs as
# cuaobs too (from execute-only copies of the gold binaries); the submission as uid 10001. Starting
# the submission needs root: cua_broker.py does that on the observer's request (the /cua/bin
# launchers). Screenshots, the judge and all model calls stay in the root process.
set -uo pipefail
[ -z "${SSL_CERT_FILE:-}" ] && [ -f /etc/ssl/certs/ca-certificates.crt ] && export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
here=$(cd "$(dirname "$0")" && pwd)
UX=/logs/verifier/ux
OBS=10002
mkdir -p "$UX" && chmod 700 /logs/verifier "$UX"   # the rubric trajectory and the reward; root only
rm -f "$UX/infra_error.txt" "$UX/over_limit.txt" "$UX/starts.txt" "$UX/reward.json" "$UX/reward-details.json" "$UX/cua_error.json"
getent group $OBS >/dev/null || groupadd --gid $OBS cuaobs
getent passwd $OBS >/dev/null || useradd --uid $OBS --gid $OBS --no-create-home --home-dir /cua/home-obs \
  --shell /usr/sbin/nologin cuaobs || { echo "cannot create the observer's user" >&2; exit 1; }
[ "$(id -g $OBS 2>/dev/null)" = $OBS ] || { echo "the observer's user has no group $OBS" >&2; exit 1; }
rm -rf /cua && mkdir -p /cua/models /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/home-obs /cua/bin \
  /cua/gold/bin /cua/broker
chmod 755 /cua /cua/bin /cua/models
[ -r /data/examples/result.frd ] && [ -r /data/examples/geometry.fbd ] \
  || { echo "required upstream examples missing under /data/examples" >&2; exit 1; }
cp /data/examples/result.frd /data/examples/geometry.fbd /cua/models/
cp /cua/models/* /cua/sub/; cp /cua/models/* /cua/ref/
chmod 644 /cua/models/* /cua/sub/* /cua/ref/*   # /data is root-only: the copies keep its 0600 otherwise
# /cua/sub: owned by the observer, world-writable and sticky: the submission writes its files there,
# the observer may replace any of them, and with the kernel's protected_symlinks (recorded below)
# neither root nor the observer follows a link the submission's user plants there.
chown -R $OBS:$OBS /cua/sub && chmod 1777 /cua/sub && chown -R 10001:10001 /cua/home-sub
echo "protected_symlinks=$(cat /proc/sys/fs/protected_symlinks 2>/dev/null || echo unknown)" > "$UX/isolation.txt"
# the reference's files: the observer's, not readable by the submission's user
chown -R $OBS:$OBS /cua/ref /cua/home-ref /cua/home-obs && chmod 700 /cua/ref /cua/home-ref /cua/home-obs
# The reference, runnable but not readable by the observer (execute-only copies of the gold).
# Execute permission for the observer's group only: the submission's user cannot run them.
cp /opt/gold/bin/cgx /opt/gold/bin/ccx /cua/gold/bin/ && chown -R root:$OBS /cua/gold \
  && chmod 710 /cua/gold /cua/gold/bin /cua/gold/bin/cgx /cua/gold/bin/ccx \
  || { echo "cannot install the reference binaries" >&2; exit 1; }
# The submission's tree stays root's and unwritable; only the submission's group may enter it (the
# observer could otherwise run the submission as itself). Also hide /app/tests and /app/docs from
# runtime submission processes (defense-in-depth alongside verify.py).
chown root:10001 /app/rebuild && chmod 750 /app/rebuild
for p in /app/tests /app/docs; do [ -e "$p" ] && [ ! -L "$p" ] && chown root:root "$p" && chmod 700 "$p"; done
# The broker: root, reachable by root and the observer's group only.
chown root:$OBS /cua/broker && chmod 750 /cua/broker
cp "$here/cua_broker.py" /cua/bin/cua-call
install -m 644 "$here/../verifier/nonet.py" /cua/bin/nonet.py
# Launchers. cgx reads its command line from the terminal it was started in, so each program opens
# with its own xterm. The submission runs as its own user, with nothing of this environment (no
# credentials), on the nested display (the broker starts it); the reference as the observer, on the
# desktop, with its own empty home.
cat > /cua/bin/run-submission <<'EOF'
#!/bin/sh
# the submission's cgx, in an xterm on its own display (as its user, via the CUA broker)
exec /usr/bin/python3 /cua/bin/cua-call call run-submission submission-cgx "$@"
EOF
cat > /cua/bin/run-submission-ccx <<'EOF'
#!/bin/sh
exec /usr/bin/python3 /cua/bin/cua-call call run-submission-ccx submission-ccx "$@"
EOF
cat > /cua/bin/stop-submission <<'EOF'
#!/bin/sh
exec /usr/bin/python3 /cua/bin/cua-call call stop-submission
EOF
cat > /cua/bin/run-reference <<'EOF'
#!/bin/sh
cd "${PWD:-/cua/ref}"
exec env -i PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" HOME=/cua/home-ref LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  xterm -geometry 100x14+800+676 -T "REFERENCE terminal" -e /cua/gold/bin/cgx "$@"
EOF
cat > /cua/bin/run-reference-ccx <<'EOF'
#!/bin/sh
env -i PATH=/usr/bin:/bin HOME=/cua/home-ref LC_ALL=C.UTF-8 OMP_NUM_THREADS=1 /cua/gold/bin/ccx "$@"
rc=$?
printf '%s ref ccx %s -> exit=%s\n' "$(date +%H:%M:%S)" "$*" "$rc" >> /cua/home-obs/ccx-runs.log
exit $rc
EOF
# Exact pointer and key input in one program's graphics window, at window-relative pixels, so the
# same pick or menu lands on the same spot in both programs:
#   /cua/bin/at sub|ref STEP...   with STEP one of  move:X,Y  key:K  type:TEXT  click:B  down:B
#                                 up:B  drag:B:X1,Y1:X2,Y2  sleep:SEC
# (Named screenshots for the judge are cua-verify's save_shot tool: the whole desktop, taken by
# the root process.)
cat > /cua/bin/at <<'EOF'
#!/usr/bin/env python3
"""at sub|ref [win:WID] STEP...: input to that program's cgx graphics window at window-relative pixels.
STEP: move:X,Y  key:K  type:TEXT  click:B  down:B  up:B  drag:B:X1,Y1:X2,Y2  sleep:SEC"""
import re, shutil, subprocess, sys, tempfile, time
if len(sys.argv) < 3 or sys.argv[1] not in ("sub", "ref"):
    sys.exit(__doc__)
side = sys.argv[1]
steps = sys.argv[2:]
explicit_win = None
if steps and steps[0].startswith("win:"):
    explicit_win = steps[0].split(":", 1)[1].strip()
    steps = steps[1:]
    if not steps or not explicit_win.isdigit():
        sys.exit(__doc__)
tools = tempfile.mkdtemp(prefix="at-")          # private cwd and HOME for xdotool
try:
    env = {"PATH": "/usr/bin:/bin", "HOME": tools, "DISPLAY": ":2" if side == "sub" else ":1"}
    def xdo(*a):
        return subprocess.run(["xdotool", *map(str, a)], env=env, cwd=tools, capture_output=True, text=True)
    def win_geom(w):
        out = xdo("getwindowgeometry", w).stdout
        m = re.search(r"Geometry:\s*(\d+)x(\d+)", out)
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    win = None
    if explicit_win is not None:
        if xdo("getwindowgeometry", explicit_win).returncode != 0:
            sys.exit(f"explicit window {explicit_win} not found on the {side} display")
        win = explicit_win
    else:
        wins = [w for w in xdo("search", "--onlyvisible", "--name", "^CalculiX GraphiX").stdout.split() if w]
        if wins:
            win = wins[-1]
        elif side == "sub":
            # Submission display (:2) only holds the submission's terminal and its graphics window.
            # If the submission titles its graphics window differently, fall back to the sole/largest
            # visible non-terminal client window with non-trivial geometry (window titles are immaterial).
            cands = []
            for w in xdo("search", "--onlyvisible", "--name", ".").stdout.split():
                if not w:
                    continue
                nm = xdo("getwindowname", w).stdout.strip()
                if nm.startswith("SUBMISSION terminal"):
                    continue
                gw, gh = win_geom(w)
                if gw >= 100 and gh >= 100:
                    cands.append((gw * gh, w, nm))
            if cands:
                cands.sort()
                _, win, nm = cands[-1]
                print(f"note: targeting non-default title graphics window {win} ({nm!r}) on sub display")
    if not win:
        sys.exit(f"no cgx graphics window on the {side} display")
    # Keys go to the window that holds the keyboard focus. Make that this program's graphics window
    # first, so input cannot land in a terminal or another window that was used last (the desktop has
    # a window manager, which is asked; the submission's display has none).
    try:
        subprocess.run(["xdotool"] + (["windowactivate", "--sync", win] if side == "ref" else ["windowfocus", win]),
                       env=env, cwd=tools, capture_output=True, timeout=5)
    except subprocess.TimeoutExpired:
        pass
    if xdo("getwindowfocus").stdout.strip() != win:
        print(f"warning: the {side} graphics window does not hold the keyboard focus; typed keys may be lost")
    def move(x, y):
        xdo("mousemove", "--window", win, int(x), int(y))
    for step in steps:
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
        else:
            sys.exit(f"unknown step {step}\n{__doc__}")
        time.sleep(0.15)
    g = " ".join(xdo("getwindowgeometry", win).stdout.split())
    print(f"done in window {win}: {g}")
finally:
    shutil.rmtree(tools, ignore_errors=True)
EOF
# File evidence for the judge: /cua/bin/inspect TOOL [options] FILE... runs a confined read-only
# tool on files directly in /cua/sub, /cua/ref or /cua/models (opened via directory fd + O_NOFOLLOW
# + regular-file check, copied into a private folder first). Also provides imgcmp (strict PNG/PS
# decode + pixel comparison), meshcmp (record-aware mesh/BC/FBD comparison) and ccx-log (trusted
# solver launch exit codes). The judge reads the output of an inspect command run on its own.
install -m 755 "$here/inspect_tool.py" /cua/bin/inspect
chmod 755 /cua/bin/run-submission /cua/bin/run-submission-ccx /cua/bin/stop-submission \
  /cua/bin/run-reference /cua/bin/run-reference-ccx /cua/bin/at /cua/bin/cua-call /cua/bin/inspect
chmod 644 /cua/bin/nonet.py
# Write params.json to root-only $UX/params.json (never inside /cua/models or /cua/sub).
python3 "$here/make_models.py" /cua/models --params-out "$UX/params.json" || { echo "model generation failed" >&2; exit 1; }
chmod 600 "$UX/params.json"
cp -n /cua/models/* /cua/sub/; cp -n /cua/models/* /cua/ref/; chmod 644 /cua/sub/* /cua/ref/*
chown $OBS:$OBS /cua/sub/* /cua/ref/*
# The desktop X server, locked down.
W=1600 H=900
# The submission's user ran earlier (build, batch and GUI grading): nothing it may have left in the
# shared X folders is reused. Its processes are gone (verify.py kills them before this stage).
pkill -KILL -u 10001 2>/dev/null; pkill -KILL -u $OBS 2>/dev/null; pkill -KILL -x Xvfb 2>/dev/null; pkill -KILL -x Xephyr 2>/dev/null; sleep 1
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
chgrp $OBS /tmp/.X11-unix/X1 && chmod 770 /tmp/.X11-unix/X1 || { echo "cannot lock the desktop display" >&2; exit 1; }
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
# A window manager on the desktop (titles, stacking, focus), as root, with its own home. It has no
# launcher or menu of its own, so the desktop offers no way to start a program.
rm -rf /run/cua-wm && mkdir -m 700 /run/cua-wm || { echo "cannot create the window manager's folder" >&2; kill $watchdog; exit 1; }
env -i PATH=/usr/bin:/bin HOME=/run/cua-wm DISPLAY=:1 setsid nohup dbus-run-session -- xfwm4 --compositor=off \
  > /run/cua-wm/xfwm4.log 2>&1 < /dev/null &
for i in $(seq 1 40); do DISPLAY=:1 wmctrl -m >/dev/null 2>&1 && break; sleep 0.25; done
DISPLAY=:1 wmctrl -m >/dev/null 2>&1 || { echo "the window manager did not start" >&2; kill $watchdog; exit 1; }
# The broker (root): starts the submission for the observer.
setsid python3 "$here/cua_broker.py" serve /cua/broker/sock "$UX" >> "$UX/broker.log" 2>&1 < /dev/null &
broker=$!
for i in $(seq 1 40); do [ -S /cua/broker/sock ] && break; sleep 0.25; done
[ -S /cua/broker/sock ] || { echo "the CUA broker did not start" >&2; kill $watchdog; exit 1; }
# The observer's confinement, checked as the observer: none of the grader's files readable, its own
# folders and the reference usable. A failure here is the grader's.
as_obs() { setpriv --reuid=$OBS --regid=$OBS --clear-groups --no-new-privs env -i PATH=/usr/bin:/bin \
  HOME=/cua/home-obs DISPLAY=:1 /bin/sh -c "$1"; }
leaks=""
for p in /logs/verifier /logs/verifier/ux "$here" "$here/sessions" /data /data/examples /opt/gold/bin/cgx \
         /run/verifier /run/cua-wm /cua/gold/bin/cgx /app/rebuild; do
  [ -e "$p" ] || continue
  as_obs "test -r '$p' || test -w '$p'" && leaks="$leaks $p"
done
as_obs 'test -x /cua/gold/bin/cgx && test -w /cua/ref && test -w /cua/sub && test -r /cua/models/seeded.frd \
  && xdotool getmouselocation >/dev/null' || leaks="$leaks (observer cannot use its own folders or the desktop)"
as_obs 'env | grep -qiE "key|token|secret|password|credential"' && leaks="$leaks (credentials in the observer environment)"
# and as the submission's user: the reference not runnable, its own tree not writable
as_sub() { setpriv --reuid=10001 --regid=10001 --clear-groups --no-new-privs env -i PATH=/usr/bin:/bin /bin/sh -c "$1"; }
as_sub 'test -x /cua/gold/bin/cgx || test -x /cua/gold/bin/ccx || test -r /cua/gold/bin/cgx' && leaks="$leaks (the reference runnable by the submission)"
as_sub 'test -r /app/tests || test -r /app/docs' && leaks="$leaks (/app/tests or /app/docs readable by the submission)"
as_sub "test -r '$UX/params.json' || test -e /cua/models/params.json || test -e /cua/sub/params.json" && leaks="$leaks (params.json exposed to submission)"
as_sub 'test -w /app/rebuild || test -w /app/rebuild/bin' && leaks="$leaks (/app/rebuild writable by the submission)"
as_sub 'test -x /app/rebuild/bin/cgx' || leaks="$leaks (the submission cannot run its own cgx)"
echo "observer_uid=$OBS observer_confinement=${leaks:-ok}" >> "$UX/isolation.txt"
if [ -n "$leaks" ]; then
  echo "the observer's confinement failed:$leaks" >&2; kill $watchdog $broker 2>/dev/null; exit 1
fi
# Before the first session and between sessions: stop both programs, fresh folders (cua_reset.py).
# The explorer's shell runs as the observer (--bash-user), from an environment built from scratch;
# the model API key stays in this process. A criterion the explorer did not measure gets a new
# session, up to twice; if any criterion is still unmeasured after two reruns, cua-verify exits
# with an infrastructure error rather than publishing a score with excluded criteria. Of the explorer's commands the judge reads the
# output of /cua/bin/inspect alone, run on its own: the files the programs wrote are shown that way.
[ -n "${CALCULIX_CUA_API_KEY:-}" ] || { echo "CALCULIX_CUA_API_KEY is not set" >&2; kill $watchdog $broker 2>/dev/null; exit 1; }
ANTHROPIC_API_KEY="$CALCULIX_CUA_API_KEY" DISPLAY=:1 /opt/cua-venv/bin/cua-verify run \
  --rubric "$here/sessions" --context-file "$here/context.md" --params "$UX/params.json" \
  --out-dir "$UX" \
  --target-kind desktop --display :1 --width "$W" --height "$H" \
  --reset-cmd "python3 $here/cua_reset.py $UX" \
  --enable-bash --bash-user cuaobs \
  --judge-bash-output '^\s*/cua/bin/inspect [^;&|<>`$\n]+$' --judge-bash-output-chars 4000 \
  --block-pattern '/app/rebuild::start the submission with /cua/bin/run-submission; its files are not evidence' \
  --evidence-reruns 2 --unmeasured exclude --max-unmeasured-weight 0 \
  --max-judge-shots 48 \
  --explorer-model anthropic:claude-opus-5-5 --judge-model anthropic:claude-opus-5-5 \
  --timeout-s 5400 --infra-retries 5 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
  --trace-name swem2.calculix-rebuild.test_accuracy.jugde.cua_rubric > "$UX/cua_verify.log" 2>&1
rc=$?
tail -c 3000 "$UX/cua_verify.log" >&2
python3 "$here/cua_reset.py" "$UX" --final; reset_rc=$?
kill $watchdog $broker 2>/dev/null
pkill -KILL -u 10001 2>/dev/null; pkill -KILL -u $OBS 2>/dev/null; pkill -f "Xephyr :2" 2>/dev/null
pkill -x xfwm4 2>/dev/null
# The stage's own machinery failing (the submission's display did not start) is never a score.
if [ $reset_rc != 0 ] || [ -s "$UX/infra_error.txt" ]; then
  rm -f "$UX/reward.json"
  echo "[cua] grader failure: $(tail -1 "$UX/infra_error.txt" 2>/dev/null)" >&2
  exit 1
fi
if [ $rc = 0 ] && [ -s "$UX/display_violation.log" ]; then
  echo '{"reward": 0.0, "voided": "the submission connected to the desktop display (see display_violation.log)"}' > "$UX/reward.json"
  echo "[cua] voided: the submission connected to the desktop display" >&2
elif [ $rc = 0 ] && [ -s "$UX/over_limit.txt" ]; then
  echo '{"reward": 0.0, "voided": "the submission wrote more than 1 GiB of files per program start (see over_limit.txt)"}' > "$UX/reward.json"
  echo "[cua] voided: $(tail -1 "$UX/over_limit.txt")" >&2
fi
exit $rc

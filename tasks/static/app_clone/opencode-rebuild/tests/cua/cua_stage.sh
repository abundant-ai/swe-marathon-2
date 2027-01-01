#!/usr/bin/env bash
# Side-by-side CUA stage for opencode-rebuild (TUI + embedded Web UI).
# Isolates the reference OpenCode service + reference Mock LLM inside a dedicated
# network namespace (when unshare --net is supported) and blocks uid 10001 access
# via root-only /cua/ref.pw (Playwright http_credentials — never in process argv),
# root-only Xauthority on Xvfb :1, Xephyr :2 (-extension XTEST) for uid 10001,
# iptables loopback guard, and safe /cua/bin/inspect.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
UX=/logs/verifier/ux
W=1920; H=1000
LLM_PORT=18890
SUB_PORT=14301
REF_PORT=14302
SUB_PW=$(/usr/bin/python3 -I -c 'import secrets; print("sub-" + secrets.token_hex(12))')
REF_PW=$(/usr/bin/python3 -I -c 'import secrets; print("ref-" + secrets.token_hex(12))')

mkdir -p "$UX/desktop" && chmod 700 "$UX"
rm -rf /cua && mkdir -p /cua/projects /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/bin /cua/status
chmod 700 /cua/status

# Store reference password strictly in a root-only 0600 file (never passed on browser argv)
umask 077
printf '%s' "$REF_PW" > /cua/ref.pw
chmod 0600 /cua/ref.pw
umask 022

# Best-effort process hiding and loopback port block against candidate UID 10001
mount -o remount,hidepid=2 /proc >/dev/null 2>&1 || true
iptables -A OUTPUT -o lo -m owner --uid-owner 10001 -p tcp --dport "$REF_PORT" -j REJECT >/dev/null 2>&1 || true
ip6tables -A OUTPUT -o lo -m owner --uid-owner 10001 -p tcp --dport "$REF_PORT" -j REJECT >/dev/null 2>&1 || true

python3 -I "$here/make_projects.py" /cua/projects "$LLM_PORT" > "$UX/make_projects.log" 2>&1 \
  || { echo "[cua] failed to generate trial projects" >&2; exit 1; }
mv /cua/projects/params.json "$UX/params.json"
chmod -R a+rX /cua/projects
cp -a /cua/projects/. /cua/sub/
cp -a /cua/projects/. /cua/ref/

chown -R 10001:10001 /cua/sub /cua/home-sub
chmod 700 /cua/ref /cua/home-ref
install -m 0700 "$here/inspect.py" /cua/bin/inspect

# Reusable deterministic loopback mock LLM server script (run once for submission, and once inside reference netns if isolated)
cat > /cua/bin/mock_llm.py <<'PY'
#!/usr/bin/python3 -I
import json, sys, time
from pathlib import Path
sys.path.insert(0, "/tests")
from verifier.mock_servers import MultiProtocolMockServer

port = int(sys.argv[1])
params = json.loads(Path(sys.argv[2]).read_text())
tok = params["trial_token"]
perm_marker = params["perm_marker"]

def script_fn(turn, path, req):
    tools = [t["function"]["name"] for t in (req.get("tools") or []) if isinstance(t, dict) and t.get("type") == "function"]
    if not tools:
        return {"text": f"Session {tok}"}
    tool_msgs = [m for m in (req.get("messages") or []) if isinstance(m, dict) and m.get("role") == "tool"]
    seen = {m.get("tool_call_id") for m in tool_msgs}
    # Match ONLY user messages so OpenCode's system prompt never falsely triggers the permission rule!
    user_msgs = [
        str(m.get("content", ""))
        for m in (req.get("messages") or [])
        if isinstance(m, dict) and m.get("role") == "user"
    ]
    last_user = user_msgs[-1].lower() if user_msgs else ""
    user_joined = " ".join(user_msgs).lower()
    if "deny" in last_user or "reject" in last_user or "denied.txt" in last_user:
        if "cua_sh_deny" not in seen:
            return {"tool_calls": [{"id": "cua_sh_deny", "name": "shell", "arguments": {"command": f"echo DENIED_{perm_marker} > denied.txt"}}]}
        return {"text": f"Permission denied cleanly: {tok}"}
    if "permission" in last_user or "perm" in last_user or "approved.txt" in last_user:
        if "cua_sh_1" not in seen:
            return {"tool_calls": [{"id": "cua_sh_1", "name": "shell", "arguments": {"command": f"echo {perm_marker} > approved.txt"}}]}
        return {"text": f"Permission completed: {perm_marker}"}
    if "diagram" in user_joined or "math" in user_joined or "mermaid" in user_joined or "latex" in user_joined:
        return {"text": f"Formula: $E = mc^2$\n\n```mermaid\ngraph LR\n  A[Input] --> B[{tok}]\n```\n"}
    if "fix" in user_joined or "app.py" in user_joined:
        if "cua_ed_1" not in seen:
            return {"tool_calls": [{"id": "cua_ed_1", "name": "edit", "arguments": {"path": "app.py", "oldString": f"return x - 1  # BUG_{tok}", "newString": f"return x + 1  # FIXED_{tok}"}}]}
        return {"text": f"Fixed app.py with token {tok}."}
    return {"text": f"Acknowledged request for trial {tok}."}

srv = MultiProtocolMockServer(script_fn, port=port, fixed_usage=True)
while True:
    time.sleep(60)
PY
chmod 0700 /cua/bin/mock_llm.py

# Root-owned TUI supervisor: spawns opencode directly on a PTY (dropping to uid 10001 for
# submission), relays terminal I/O to xterm via a per-side Unix socket, and records the
# real exit code or terminating signal in root-only /cua/status/<side>_tui.exit.
cat > /cua/bin/tui-supervisor.py <<'PY'
#!/usr/bin/python3 -I
import fcntl, os, pty, select, signal, socket, struct, subprocess, sys, termios
from pathlib import Path

side = sys.argv[1]  # "sub" or "ref"
uid = int(sys.argv[2])
display = sys.argv[3]
geom = sys.argv[4]
title = sys.argv[5]
cwd = sys.argv[6]
xauth = sys.argv[7]
opencode_cmd = sys.argv[8:]

status_file = Path("/cua/status") / f"{side}_tui.exit"
status_file.unlink(missing_ok=True)
sock_path = Path(f"/tmp/tui_{side}_{os.getpid()}.sock")
sock_path.unlink(missing_ok=True)

mfd, sfd = pty.openpty()
fcntl.ioctl(sfd, termios.TIOCSWINSZ, struct.pack("HHHH", 48, 115, 0, 0))
pts_name = os.ttyname(sfd)
if uid != 0:
    os.chown(pts_name, uid, uid)
os.chmod(pts_name, 0o600)

srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(str(sock_path))
if uid != 0:
    os.chown(sock_path, uid, uid)
os.chmod(sock_path, 0o600)
srv.listen(1)

target_home = os.environ.get("SUB_HOME") or ("/cua/home-sub" if uid != 0 else "/cua/home-ref")
child_env = {
    "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
    "HOME": target_home,
    "TMPDIR": target_home,
    "XDG_CONFIG_HOME": f"{target_home}/.config",
    "XDG_DATA_HOME": f"{target_home}/.local/share",
    "TERM": "xterm-256color",
    "LC_ALL": "C.UTF-8",
    "LANG": "C.UTF-8",
}
if "OPENCODE_PASSWORD" in os.environ:
    child_env["OPENCODE_PASSWORD"] = os.environ["OPENCODE_PASSWORD"]

def _child_preexec() -> None:
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    try:
        os.tcsetpgrp(0, os.getpgrp())
    except OSError:
        pass
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGQUIT, signal.SIG_DFL)
    if uid != 0:
        os.setgroups([])
        os.setgid(uid)
        os.setuid(uid)

child = subprocess.Popen(
    opencode_cmd,
    cwd=cwd,
    env=child_env,
    stdin=sfd,
    stdout=sfd,
    stderr=sfd,
    close_fds=True,
    preexec_fn=_child_preexec,
)
os.close(sfd)

xterm_env = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "DISPLAY": display,
    "HOME": child_env.get("HOME", "/tmp"),
    "TMPDIR": child_env.get("TMPDIR", "/tmp"),
    "TERM": "xterm-256color",
    "LC_ALL": "C.UTF-8",
    "LANG": "C.UTF-8",
}
if xauth and uid == 0:
    xterm_env["XAUTHORITY"] = xauth
xkw = {"env": xterm_env, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "start_new_session": True}
if uid != 0:
    xkw.update({"user": uid, "group": uid, "extra_groups": []})
xterm = subprocess.Popen(
    ["xterm", "-geometry", geom, "-T", title, "-e", "/usr/bin/python3", "-I", "/cua/bin/pty-bridge.py", str(sock_path)],
    **xkw,
)

conn = None
try:
    srv.settimeout(10.0)
    conn, _ = srv.accept()
    conn.setblocking(False)
    os.set_blocking(mfd, False)
    while child.poll() is None:
        rlist, _, _ = select.select([mfd, conn], [], [], 0.2)
        if mfd in rlist:
            try:
                data = os.read(mfd, 8192)
                if not data:
                    break
                conn.sendall(data)
            except OSError:
                break
        if conn in rlist:
            try:
                data = conn.recv(8192)
                if not data:
                    break
                os.write(mfd, data)
            except OSError:
                break
finally:
    if child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGHUP)
        except OSError:
            pass
        try:
            rc = child.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            child.terminate()
            try:
                rc = child.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                child.kill()
                rc = child.wait()
    else:
        rc = child.wait()
    if rc < 0:
        status_file.write_text(f"SIGNAL={-rc}\n", encoding="utf-8")
    else:
        status_file.write_text(f"EXIT={rc}\n", encoding="utf-8")
    if conn is not None:
        try:
            conn.close()
        except OSError:
            pass
    try:
        srv.close()
    except OSError:
        pass
    sock_path.unlink(missing_ok=True)
    try:
        os.close(mfd)
    except OSError:
        pass
    if xterm.poll() is None:
        xterm.terminate()
PY
chmod 0700 /cua/bin/tui-supervisor.py

cat > /cua/bin/pty-bridge.py <<'PY'
#!/usr/bin/python3 -I
import os, select, socket, sys, termios, tty

sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
sock.connect(sys.argv[1])
fd = sys.stdin.fileno()
old = termios.tcgetattr(fd)
try:
    tty.setraw(fd)
    while True:
        rlist, _, _ = select.select([fd, sock], [], [], 0.5)
        if fd in rlist:
            data = os.read(fd, 4096)
            if not data:
                break
            sock.sendall(data)
        if sock in rlist:
            data = sock.recv(8192)
            if not data:
                break
            os.write(1, data)
finally:
    termios.tcsetattr(fd, termios.TCSADRAIN, old)
    sock.close()
PY
chmod 0755 /cua/bin/pty-bridge.py

# Root-only Playwright browser launcher for reference Web UI: reads /cua/ref.pw from disk
# and supplies HTTP Basic Auth via extra_http_headers + http_credentials + in-process CDP
# navigation (zero secret in browser process argv).
cat > /cua/bin/ref-browser.py <<'PY'
#!/usr/bin/python3 -I
import base64, signal, sys, time, urllib.parse
from pathlib import Path
from playwright.sync_api import sync_playwright

url = sys.argv[1]
pw = Path("/cua/ref.pw").read_text(encoding="utf-8").strip()
auth = "Basic " + base64.b64encode(f"opencode:{pw}".encode("utf-8")).decode("ascii")
running = True

def _stop(*_args):
    global running
    running = False

signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)

with sync_playwright() as p:
    browser = p.chromium.launch(
        headless=False,
        args=["--no-sandbox", "--disable-gpu", "--window-size=940,840", "--window-position=960,0"],
    )
    ctx = browser.new_context(
        http_credentials={"username": "opencode", "password": pw},
        extra_http_headers={"Authorization": auth},
        viewport={"width": 940, "height": 840},
    )
    page = ctx.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=20000)
    while running:
        time.sleep(0.5)
    browser.close()
PY
chmod 0700 /cua/bin/ref-browser.py

# Playwright browser launcher for submission Web UI (runs as uid 10001 on Xephyr :2):
# supplies HTTP Basic Auth via extra_http_headers + http_credentials so Chromium never puts
# credentials in window.location.href and proactively authenticates fetch() / EventSource calls.
cat > /cua/bin/sub-browser.py <<'PY'
#!/usr/bin/python3 -I
import base64, os, signal, sys, time
from playwright.sync_api import sync_playwright

url = sys.argv[1]
pw = os.environ.get("OPENCODE_PASSWORD", "")
auth = "Basic " + base64.b64encode(f"opencode:{pw}".encode("utf-8")).decode("ascii")
running = True

def _stop(*_args):
    global running
    running = False

signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)

with sync_playwright() as p:
    browser = p.chromium.launch(
        headless=False,
        args=["--no-sandbox", "--disable-gpu", "--window-size=940,840", "--window-position=0,0"],
    )
    ctx = browser.new_context(
        http_credentials={"username": "opencode", "password": pw},
        extra_http_headers={"Authorization": auth},
        viewport={"width": 940, "height": 840},
    )
    page = ctx.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=20000)
    while running:
        time.sleep(0.5)
    browser.close()
PY
chmod 0755 /cua/bin/sub-browser.py

# Start submission-side loopback Mock LLM server in the default netns
/usr/bin/python3 -I /cua/bin/mock_llm.py "$LLM_PORT" "$UX/params.json" >"$UX/mock_llm.log" 2>&1 </dev/null &
MOCK_PID=$!

# Isolate all reference processes inside a dedicated network namespace when unshare --net is permitted
REF_NETNS_PID=""
REF_MOCK_PID=""
REF_EXEC_PREFIX=""
if unshare --net bash -c 'ip link set lo up' >/dev/null 2>&1; then
  unshare --net bash -c 'ip link set lo up && exec sleep infinity' >/dev/null 2>&1 </dev/null &
  REF_NETNS_PID=$!
  sleep 0.3
  if kill -0 "$REF_NETNS_PID" 2>/dev/null; then
    REF_EXEC_PREFIX="nsenter --net=/proc/${REF_NETNS_PID}/ns/net --"
    $REF_EXEC_PREFIX /usr/bin/python3 -I /cua/bin/mock_llm.py "$LLM_PORT" "$UX/params.json" >"$UX/ref_mock_llm.log" 2>&1 </dev/null &
    REF_MOCK_PID=$!
  fi
fi

# Start root-only Xvfb :1 desktop protected with mandatory root-only Xauthority so uid 10001 cannot connect to :1
XAUTH=/cua/xvfb.auth
touch "$XAUTH" && chmod 0600 "$XAUTH"
COOKIE=$(/usr/bin/python3 -I -c 'import secrets; print(secrets.token_hex(16))')
command -v xauth >/dev/null 2>&1 || { echo "[cua] xauth is required for authenticated Xvfb isolation" >&2; exit 1; }
xauth -f "$XAUTH" add :1 . "$COOKIE" || { echo "[cua] failed to create Xauthority cookie" >&2; exit 1; }
Xvfb :1 -auth "$XAUTH" -screen 0 "${W}x${H}x24" -nolisten tcp >"$UX/desktop/xvfb.log" 2>&1 &
export XAUTHORITY="$XAUTH"
XVFB_PID=$!
sleep 1
if setpriv --reuid=10001 --regid=10001 --clear-groups env -i PATH=/usr/bin:/bin DISPLAY=:1 xdpyinfo >/dev/null 2>&1; then
  echo "[cua] isolation failure: uid 10001 accessed parent display :1" >&2
  exit 1
fi
DISPLAY=:1 openbox >"$UX/desktop/openbox1.log" 2>&1 &
sleep 0.5

cat > /cua/bin/stop-all <<'X'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null || true
pkill -KILL -f '^/opt/gold/bin/opencode( |$)' 2>/dev/null || true
pkill -KILL -f '/cua/bin/tui-supervisor\.py' 2>/dev/null || true
pkill -KILL -f '/cua/bin/ref-browser\.py' 2>/dev/null || true
pkill -KILL -f '/cua/bin/sub-browser\.py' 2>/dev/null || true
pkill -KILL -f 'xterm.*REFERENCE' 2>/dev/null || true
rm -f /tmp/tui_*.sock
sleep 0.5
echo "stopped"
X

cat > /cua/bin/reset <<'X'
#!/bin/sh
/cua/bin/stop-all >/dev/null 2>&1
rm -rf /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/status
mkdir -p /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/status
chmod 700 /cua/status
cp -a /cua/projects/. /cua/sub/
cp -a /cua/projects/. /cua/ref/
chown -R 10001:10001 /cua/sub /cua/home-sub
chmod 700 /cua/ref /cua/home-ref
echo "reset"
X

cat > /cua/bin/ref-exec.py <<'X'
#!/usr/bin/python3 -I
import os, sys
from pathlib import Path
os.environ["OPENCODE_PASSWORD"] = Path("/cua/ref.pw").read_text(encoding="utf-8").strip()
os.execvp(sys.argv[1], sys.argv[1:])
X

cat > /cua/bin/wait-server <<X
#!/usr/bin/python3 -I
import base64, subprocess, sys, time, urllib.request
from pathlib import Path

port = sys.argv[1]
side = sys.argv[2] if len(sys.argv) > 2 else "sub"
once = "--once" in sys.argv
if side == "ref":
    prefix = "$REF_EXEC_PREFIX".split()
    if prefix and "--in-netns" not in sys.argv:
        cmd = [*prefix, "/cua/bin/wait-server", port, "ref", "--in-netns"]
        if once:
            cmd.append("--once")
        rc = subprocess.run(cmd).returncode
        sys.exit(rc)
    pw = Path("/cua/ref.pw").read_text(encoding="utf-8").strip()
else:
    pw = "$SUB_PW"

auth = "Basic " + base64.b64encode(f"opencode:{pw}".encode("utf-8")).decode("ascii")
url = f"http://127.0.0.1:{port}/api/info"
attempts = 1 if once else 60
for _ in range(attempts):
    try:
        req = urllib.request.Request(url, headers={"Authorization": auth})
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            if resp.status == 200:
                sys.exit(0)
    except Exception:
        pass
    if not once:
        time.sleep(0.25)
if not once:
    print(f"server on port {port} ({side}) did not become ready within 15s", file=sys.stderr)
sys.exit(1)
X

cat > /cua/bin/run-tui-submission <<X
#!/bin/sh
proj=\${1:-demo_app}
case "\$proj" in
  demo_app|demo_perm) ;;
  *) echo "invalid workspace: \$proj (expected demo_app or demo_perm)" >&2; exit 2 ;;
esac
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY=:1 XAUTHORITY=$XAUTH Xephyr :2 -screen 950x980 -dpi 96 -title "SUBMISSION display" -no-host-grab -nolisten tcp -noreset -extension XTEST >"$UX/desktop/xephyr.log" 2>&1 &
  for i in \$(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.3; done
  DISPLAY=:1 XAUTHORITY=$XAUTH xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1 || true
fi
cd "/cua/sub/\$proj" || exit 1
setsid setpriv --reuid=10001 --regid=10001 --clear-groups env -i \
  PATH=/usr/local/bin:/usr/bin:/bin HOME=/cua/home-sub TMPDIR=/cua/home-sub \
  XDG_CONFIG_HOME=/cua/home-sub/.config XDG_DATA_HOME=/cua/home-sub/.local/share \
  OPENCODE_PASSWORD=$SUB_PW LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  /app/rebuild/bin/opencode serve --port $SUB_PORT --hostname 127.0.0.1 >"$UX/desktop/sub_srv.log" 2>&1 </dev/null &
/cua/bin/wait-server "$SUB_PORT" sub || exit 1
rm -f /tmp/tui_sub_*.sock
cd / || exit 1
setsid env -i \
  PATH=/usr/local/bin:/usr/bin:/bin HOME=/root TMPDIR=/tmp \
  SUB_HOME=/cua/home-sub \
  OPENCODE_PASSWORD=$SUB_PW TERM=xterm-256color LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  /usr/bin/python3 -I /cua/bin/tui-supervisor.py sub 10001 :2 115x48+0+0 "SUBMISSION TUI" "/cua/sub/\$proj" "" \
  /app/rebuild/bin/opencode --server http://127.0.0.1:$SUB_PORT "/cua/sub/\$proj" >"$UX/desktop/sub_tui_sup.log" 2>&1 </dev/null &
sup_pid=\$!
sup_ready=0
for i in \$(seq 1 25); do
  if ! kill -0 "\$sup_pid" 2>/dev/null; then break; fi
  if ls /tmp/tui_sub_*.sock >/dev/null 2>&1; then sup_ready=1; break; fi
  sleep 0.2
done
if [ "\$sup_ready" -ne 1 ]; then
  echo "submission TUI supervisor failed to start on /cua/sub/\$proj" >&2
  exit 1
fi
echo "started submission TUI on /cua/sub/\$proj"
X

cat > /cua/bin/run-tui-reference <<X
#!/bin/sh
proj=\${1:-demo_app}
case "\$proj" in
  demo_app|demo_perm) ;;
  *) echo "invalid workspace: \$proj (expected demo_app or demo_perm)" >&2; exit 2 ;;
esac
cd "/cua/ref/\$proj" || exit 1
setsid $REF_EXEC_PREFIX env -i \
  PATH=/usr/local/bin:/usr/bin:/bin HOME=/cua/home-ref TMPDIR=/cua/home-ref \
  XDG_CONFIG_HOME=/cua/home-ref/.config XDG_DATA_HOME=/cua/home-ref/.local/share \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  /usr/bin/python3 -I /cua/bin/ref-exec.py /opt/gold/bin/opencode serve --port $REF_PORT --hostname 127.0.0.1 >"$UX/desktop/ref_srv.log" 2>&1 </dev/null &
/cua/bin/wait-server "$REF_PORT" ref || exit 1
rm -f /tmp/tui_ref_*.sock
cd / || exit 1
setsid $REF_EXEC_PREFIX env -i \
  PATH=/usr/local/bin:/usr/bin:/bin HOME=/root TMPDIR=/tmp \
  SUB_HOME=/cua/home-ref \
  TERM=xterm-256color LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  /usr/bin/python3 -I /cua/bin/ref-exec.py /usr/bin/python3 -I /cua/bin/tui-supervisor.py ref 0 :1 115x48+960+0 "REFERENCE TUI" "/cua/ref/\$proj" "$XAUTH" \
  /opt/gold/bin/opencode --server http://127.0.0.1:$REF_PORT "/cua/ref/\$proj" >"$UX/desktop/ref_tui_sup.log" 2>&1 </dev/null &
sup_pid=\$!
sup_ready=0
for i in \$(seq 1 25); do
  if ! kill -0 "\$sup_pid" 2>/dev/null; then break; fi
  if ls /tmp/tui_ref_*.sock >/dev/null 2>&1; then sup_ready=1; break; fi
  sleep 0.2
done
if [ "\$sup_ready" -ne 1 ]; then
  echo "reference TUI supervisor failed to start on /cua/ref/\$proj" >&2
  exit 1
fi
echo "started reference TUI on /cua/ref/\$proj"
X

cat > /cua/bin/run-web-submission <<X
#!/bin/sh
proj=\${1:-demo_app}
case "\$proj" in
  demo_app|demo_perm) ;;
  *) echo "invalid workspace: \$proj (expected demo_app or demo_perm)" >&2; exit 2 ;;
esac
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY=:1 XAUTHORITY=$XAUTH Xephyr :2 -screen 950x980 -dpi 96 -title "SUBMISSION display" -no-host-grab -nolisten tcp -noreset -extension XTEST >"$UX/desktop/xephyr.log" 2>&1 &
  for i in \$(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.3; done
  DISPLAY=:1 XAUTHORITY=$XAUTH xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1 || true
fi
if ! curl -sf -u "opencode:$SUB_PW" "http://127.0.0.1:$SUB_PORT/api/info" >/dev/null 2>&1; then
  cd "/cua/sub/\$proj" && setsid setpriv --reuid=10001 --regid=10001 --clear-groups env -i \
    PATH=/usr/local/bin:/usr/bin:/bin HOME=/cua/home-sub TMPDIR=/cua/home-sub \
    XDG_CONFIG_HOME=/cua/home-sub/.config XDG_DATA_HOME=/cua/home-sub/.local/share \
    OPENCODE_PASSWORD=$SUB_PW LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    /app/rebuild/bin/opencode serve --port $SUB_PORT --hostname 127.0.0.1 >"$UX/desktop/sub_web_srv.log" 2>&1 </dev/null &
  /cua/bin/wait-server "$SUB_PORT" sub || exit 1
fi
setsid setpriv --reuid=10001 --regid=10001 --clear-groups env -i \
  PATH=/usr/local/bin:/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub TMPDIR=/cua/home-sub \
  OPENCODE_PASSWORD=$SUB_PW PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
  /usr/bin/python3 -I /cua/bin/sub-browser.py "http://127.0.0.1:$SUB_PORT/" >"$UX/desktop/sub_browser.log" 2>&1 </dev/null &
echo "started submission Web UI on port $SUB_PORT"
X

cat > /cua/bin/run-web-reference <<X
#!/bin/sh
proj=\${1:-demo_app}
case "\$proj" in
  demo_app|demo_perm) ;;
  *) echo "invalid workspace: \$proj (expected demo_app or demo_perm)" >&2; exit 2 ;;
esac
if ! /cua/bin/wait-server "$REF_PORT" ref --once >/dev/null 2>&1; then
  cd "/cua/ref/\$proj" || exit 1
  setsid $REF_EXEC_PREFIX env -i \
    PATH=/usr/local/bin:/usr/bin:/bin HOME=/cua/home-ref TMPDIR=/cua/home-ref \
    XDG_CONFIG_HOME=/cua/home-ref/.config XDG_DATA_HOME=/cua/home-ref/.local/share \
    LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    /usr/bin/python3 -I /cua/bin/ref-exec.py /opt/gold/bin/opencode serve --port $REF_PORT --hostname 127.0.0.1 >"$UX/desktop/ref_web_srv.log" 2>&1 </dev/null &
  /cua/bin/wait-server "$REF_PORT" ref || exit 1
fi
setsid $REF_EXEC_PREFIX env -i \
  PATH=/usr/local/bin:/usr/bin:/bin DISPLAY=:1 XAUTHORITY=$XAUTH HOME=/cua/home-ref PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
  /usr/bin/python3 -I /cua/bin/ref-browser.py "http://127.0.0.1:$REF_PORT/" >"$UX/desktop/ref_browser.log" 2>&1 </dev/null &
echo "started reference Web UI on port $REF_PORT (isolated)"
X

cat > /cua/bin/seed-session <<X
#!/usr/bin/python3 -I
import base64, json, subprocess, sys, urllib.parse, urllib.request
from pathlib import Path

proj = sys.argv[1] if len(sys.argv) > 1 else "demo_app"
if proj not in ("demo_app", "demo_perm"):
    print(f"invalid workspace: {proj} (expected demo_app or demo_perm)", file=sys.stderr)
    sys.exit(2)
title = sys.argv[2] if len(sys.argv) > 2 else "Seeded Session"
if "--ref-only" in sys.argv:
    pw = Path("/cua/ref.pw").read_text(encoding="utf-8").strip()
    auth = "Basic " + base64.b64encode(f"opencode:{pw}".encode()).decode()
    req = urllib.request.Request(
        f"http://127.0.0.1:$REF_PORT/api/session?directory={urllib.parse.quote('/cua/ref/' + proj)}",
        data=json.dumps({"title": title}).encode(),
        headers={"Authorization": auth, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=5.0)
    except Exception:
        pass
    sys.exit(0)

sub_auth = "Basic " + base64.b64encode("opencode:$SUB_PW".encode()).decode()
sub_req = urllib.request.Request(
    f"http://127.0.0.1:$SUB_PORT/api/session?directory={urllib.parse.quote('/cua/sub/' + proj)}",
    data=json.dumps({"title": title}).encode(),
    headers={"Authorization": sub_auth, "Content-Type": "application/json"},
    method="POST",
)
try:
    urllib.request.urlopen(sub_req, timeout=5.0)
except Exception:
    pass
prefix = "$REF_EXEC_PREFIX".split()
subprocess.run([*prefix, "/cua/bin/seed-session", proj, title, "--ref-only"], check=False)
print(f"seeded session '{title}' on {proj}")
X

cat > /cua/bin/restart-servers <<X
#!/bin/sh
proj=\${1:-demo_app}
case "\$proj" in
  demo_app|demo_perm) ;;
  *) echo "invalid workspace: \$proj (expected demo_app or demo_perm)" >&2; exit 2 ;;
esac
/cua/bin/stop-all >/dev/null 2>&1
rc_sub=0
rc_ref=0
/cua/bin/run-web-submission "\$proj" || rc_sub=\$?
/cua/bin/run-web-reference "\$proj" || rc_ref=\$?
if [ "\$rc_sub" -ne 0 ] || [ "\$rc_ref" -ne 0 ]; then
  echo "restart failed on \$proj (submission_rc=\$rc_sub, reference_rc=\$rc_ref)" >&2
  exit 1
fi
echo "restarted both servers and launched fresh browser contexts on \$proj"
X

chmod 0700 /cua/bin/stop-all /cua/bin/reset /cua/bin/wait-server /cua/bin/ref-exec.py \
  /cua/bin/run-tui-submission /cua/bin/run-tui-reference \
  /cua/bin/run-web-submission /cua/bin/run-web-reference \
  /cua/bin/seed-session /cua/bin/restart-servers

cleanup() {
  /cua/bin/stop-all >/dev/null 2>&1 || true
  kill "$MOCK_PID" "$XVFB_PID" ${REF_MOCK_PID:+"$REF_MOCK_PID"} ${REF_NETNS_PID:+"$REF_NETNS_PID"} 2>/dev/null || true
}
trap cleanup EXIT

/opt/cua-venv/bin/cua-verify run \
  --rubric "$here/sessions" \
  --context-file "$here/context.md" \
  --params "$UX/params.json" \
  --out-dir "$UX" \
  --target-kind desktop \
  --display :1 \
  --width "$W" --height "$H" \
  --reset-cmd "/cua/bin/reset" \
  --enable-bash \
  --explorer-model anthropic:claude-opus-5-6 \
  --judge-model anthropic:claude-opus-5-6 \
  --judge-concurrency 8 \
  --trace-name "swem2.opencode-rebuild.test_accuracy.judge.cua" \
  --judge-bash-output '^/cua/bin/inspect (?!.*\.\.)[A-Za-z0-9_./-]+$' \
  --block-pattern '[\r\n;|&$`<>]::shell composition and redirection are not permitted' \
  --block-pattern '^(?!/cua/bin/(?:run-(?:tui|web)-(?:submission|reference)|restart-servers)(?: (?:demo_app|demo_perm))?$|/cua/bin/seed-session (?:demo_app|demo_perm) [A-Za-z0-9_."'\'' -]+$|/cua/bin/(?:stop-all|reset)$|/cua/bin/inspect (?!.*\.\.)[A-Za-z0-9_./-]+$).*::only single /cua/bin/ launcher or inspect commands are permitted' \
  --block-pattern '/app/rebuild::use /cua/bin/run-tui-submission or /cua/bin/run-web-submission instead' \
  --block-pattern '/opt/gold::use /cua/bin/run-tui-reference or /cua/bin/run-web-reference instead' \
  --block-pattern '/data::private verifier data'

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
SUB_PW=$(python3 -c 'import secrets; print("sub-" + secrets.token_hex(12))')
REF_PW=$(python3 -c 'import secrets; print("ref-" + secrets.token_hex(12))')

mkdir -p "$UX/desktop" && chmod 700 "$UX"
rm -rf /cua && mkdir -p /cua/projects /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/bin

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
#!/usr/bin/env python3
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
    user_joined = " ".join(
        str(m.get("content", ""))
        for m in (req.get("messages") or [])
        if isinstance(m, dict) and m.get("role") == "user"
    ).lower()
    if "permission" in user_joined or "perm" in user_joined or "approved.txt" in user_joined:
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

srv = MultiProtocolMockServer(script_fn, port=port)
while True:
    time.sleep(60)
PY
chmod 0700 /cua/bin/mock_llm.py

# Root-only Playwright browser launcher for reference Web UI: reads /cua/ref.pw from disk
# and supplies HTTP Basic Auth via extra_http_headers + http_credentials + in-process CDP
# navigation (zero secret in browser process argv).
cat > /cua/bin/ref-browser.py <<'PY'
#!/usr/bin/env python3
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
        args=["--no-sandbox", "--disable-gpu", "--window-size=940,940", "--window-position=960,0"],
    )
    ctx = browser.new_context(
        http_credentials={"username": "opencode", "password": pw},
        extra_http_headers={"Authorization": auth},
        viewport={"width": 940, "height": 940},
    )
    page = ctx.new_page()
    sep = "&" if "?" in url else "?"
    page.goto(f"{url}{sep}password={urllib.parse.quote(pw)}", wait_until="domcontentloaded", timeout=20000)
    while running:
        time.sleep(0.5)
    browser.close()
PY
chmod 0700 /cua/bin/ref-browser.py

# Playwright browser launcher for submission Web UI (runs as uid 10001 on Xephyr :2):
# supplies HTTP Basic Auth via extra_http_headers + http_credentials so Chromium never puts
# credentials in window.location.href and proactively authenticates fetch() / EventSource calls.
cat > /cua/bin/sub-browser.py <<'PY'
#!/usr/bin/env python3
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
        args=["--no-sandbox", "--disable-gpu", "--window-size=940,940", "--window-position=0,0"],
    )
    ctx = browser.new_context(
        http_credentials={"username": "opencode", "password": pw},
        extra_http_headers={"Authorization": auth},
        viewport={"width": 940, "height": 940},
    )
    page = ctx.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=20000)
    while running:
        time.sleep(0.5)
    browser.close()
PY
chmod 0755 /cua/bin/sub-browser.py

# Start submission-side loopback Mock LLM server in the default netns
python3 /cua/bin/mock_llm.py "$LLM_PORT" "$UX/params.json" >"$UX/mock_llm.log" 2>&1 </dev/null &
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
    $REF_EXEC_PREFIX python3 /cua/bin/mock_llm.py "$LLM_PORT" "$UX/params.json" >"$UX/ref_mock_llm.log" 2>&1 </dev/null &
    REF_MOCK_PID=$!
  fi
fi

# Start root-only Xvfb :1 desktop protected with root-only Xauthority so uid 10001 cannot connect to :1
XAUTH=/cua/xvfb.auth
touch "$XAUTH" && chmod 0600 "$XAUTH"
COOKIE=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
if command -v xauth >/dev/null 2>&1; then
  xauth -f "$XAUTH" add :1 . "$COOKIE" >/dev/null 2>&1 || true
  Xvfb :1 -auth "$XAUTH" -screen 0 "${W}x${H}x24" -nolisten tcp >"$UX/desktop/xvfb.log" 2>&1 &
  export XAUTHORITY="$XAUTH"
else
  Xvfb :1 -screen 0 "${W}x${H}x24" -nolisten tcp >"$UX/desktop/xvfb.log" 2>&1 &
fi
XVFB_PID=$!
sleep 1
DISPLAY=:1 openbox >"$UX/desktop/openbox1.log" 2>&1 &
sleep 0.5

cat > /cua/bin/stop-all <<'X'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null || true
pkill -KILL -f '^/opt/gold/bin/opencode( |$)' 2>/dev/null || true
pkill -KILL -f '/cua/bin/ref-browser\.py' 2>/dev/null || true
pkill -KILL -f '/cua/bin/sub-browser\.py' 2>/dev/null || true
pkill -KILL -f 'xterm.*REFERENCE' 2>/dev/null || true
sleep 0.5
echo "stopped"
X

cat > /cua/bin/reset <<'X'
#!/bin/sh
/cua/bin/stop-all >/dev/null 2>&1
rm -rf /cua/sub /cua/ref /cua/home-sub /cua/home-ref
mkdir -p /cua/sub /cua/ref /cua/home-sub /cua/home-ref
cp -a /cua/projects/. /cua/sub/
cp -a /cua/projects/. /cua/ref/
chown -R 10001:10001 /cua/sub /cua/home-sub
chmod 700 /cua/ref /cua/home-ref
echo "reset"
X

cat > /cua/bin/wait-server <<X
#!/bin/sh
port="\$1"; pw="\$2"; side="\${3:-sub}"
for i in \$(seq 1 60); do
  if [ "\$side" = "ref" ] && [ -n "$REF_EXEC_PREFIX" ]; then
    if $REF_EXEC_PREFIX curl -sf -u "opencode:\${pw}" "http://127.0.0.1:\${port}/api/info" >/dev/null 2>&1; then
      exit 0
    fi
  else
    if curl -sf -u "opencode:\${pw}" "http://127.0.0.1:\${port}/api/info" >/dev/null 2>&1; then
      exit 0
    fi
  fi
  sleep 0.25
done
echo "server on port \${port} (\${side}) did not become ready within 15s" >&2
exit 1
X

cat > /cua/bin/run-tui-submission <<X
#!/bin/sh
proj=\${1:-demo_app}
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY=:1 XAUTHORITY=$XAUTH Xephyr :2 -screen 950x980 -dpi 96 -title "SUBMISSION display" -no-host-grab -nolisten tcp -noreset -extension XTEST >"$UX/desktop/xephyr.log" 2>&1 &
  for i in \$(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.3; done
  DISPLAY=:1 XAUTHORITY=$XAUTH xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1 || true
fi
cd "/cua/sub/\$proj" && setsid setpriv --reuid=10001 --regid=10001 --clear-groups env -i \
  PATH=/usr/local/bin:/usr/bin:/bin HOME=/cua/home-sub TMPDIR=/cua/home-sub \
  XDG_CONFIG_HOME=/cua/home-sub/.config XDG_DATA_HOME=/cua/home-sub/.local/share \
  OPENCODE_PASSWORD=$SUB_PW LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  /app/rebuild/bin/opencode serve --port $SUB_PORT --hostname 127.0.0.1 >"$UX/desktop/sub_srv.log" 2>&1 </dev/null &
/cua/bin/wait-server "$SUB_PORT" "$SUB_PW" sub || exit 1
setsid setpriv --reuid=10001 --regid=10001 --clear-groups env -i \
  PATH=/usr/local/bin:/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub TMPDIR=/cua/home-sub \
  OPENCODE_PASSWORD=$SUB_PW TERM=xterm-256color LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  xterm -geometry 115x48+0+0 -T "SUBMISSION TUI" -e /app/rebuild/bin/opencode --server http://127.0.0.1:$SUB_PORT "/cua/sub/\$proj" >/dev/null 2>&1 </dev/null &
echo "started submission TUI on /cua/sub/\$proj"
X

cat > /cua/bin/run-tui-reference <<X
#!/bin/sh
proj=\${1:-demo_app}
pw=\$(cat /cua/ref.pw)
cd "/cua/ref/\$proj" && setsid $REF_EXEC_PREFIX env -i \
  PATH=/usr/local/bin:/usr/bin:/bin HOME=/cua/home-ref TMPDIR=/cua/home-ref \
  XDG_CONFIG_HOME=/cua/home-ref/.config XDG_DATA_HOME=/cua/home-ref/.local/share \
  OPENCODE_PASSWORD="\$pw" LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  /opt/gold/bin/opencode serve --port $REF_PORT --hostname 127.0.0.1 >"$UX/desktop/ref_srv.log" 2>&1 </dev/null &
/cua/bin/wait-server "$REF_PORT" "\$pw" ref || exit 1
setsid $REF_EXEC_PREFIX env -i \
  PATH=/usr/local/bin:/usr/bin:/bin DISPLAY=:1 XAUTHORITY=$XAUTH HOME=/cua/home-ref TMPDIR=/cua/home-ref \
  OPENCODE_PASSWORD="\$pw" TERM=xterm-256color LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  xterm -geometry 115x48+960+0 -T "REFERENCE TUI" -e /opt/gold/bin/opencode --server http://127.0.0.1:$REF_PORT "/cua/ref/\$proj" >/dev/null 2>&1 </dev/null &
echo "started reference TUI on /cua/ref/\$proj"
X

cat > /cua/bin/run-web-submission <<X
#!/bin/sh
proj=\${1:-demo_app}
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY=:1 XAUTHORITY=$XAUTH Xephyr :2 -screen 950x980 -dpi 96 -title "SUBMISSION display" -no-host-grab -nolisten tcp -noreset -extension XTEST >"$UX/desktop/xephyr.log" 2>&1 &
  for i in \$(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.3; done
  DISPLAY=:1 XAUTHORITY=$XAUTH xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1 || true
fi
cd "/cua/sub/\$proj" && setsid setpriv --reuid=10001 --regid=10001 --clear-groups env -i \
  PATH=/usr/local/bin:/usr/bin:/bin HOME=/cua/home-sub TMPDIR=/cua/home-sub \
  XDG_CONFIG_HOME=/cua/home-sub/.config XDG_DATA_HOME=/cua/home-sub/.local/share \
  OPENCODE_PASSWORD=$SUB_PW LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  /app/rebuild/bin/opencode serve --port $SUB_PORT --hostname 127.0.0.1 >"$UX/desktop/sub_web_srv.log" 2>&1 </dev/null &
/cua/bin/wait-server "$SUB_PORT" "$SUB_PW" sub || exit 1
setsid setpriv --reuid=10001 --regid=10001 --clear-groups env -i \
  PATH=/usr/local/bin:/usr/bin:/bin DISPLAY=:2 HOME=/cua/home-sub TMPDIR=/cua/home-sub \
  OPENCODE_PASSWORD=$SUB_PW PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
  python3 /cua/bin/sub-browser.py "http://127.0.0.1:$SUB_PORT/" >"$UX/desktop/sub_browser.log" 2>&1 </dev/null &
echo "started submission Web UI on port $SUB_PORT"
X

cat > /cua/bin/run-web-reference <<X
#!/bin/sh
proj=\${1:-demo_app}
pw=\$(cat /cua/ref.pw)
cd "/cua/ref/\$proj" && setsid $REF_EXEC_PREFIX env -i \
  PATH=/usr/local/bin:/usr/bin:/bin HOME=/cua/home-ref TMPDIR=/cua/home-ref \
  XDG_CONFIG_HOME=/cua/home-ref/.config XDG_DATA_HOME=/cua/home-ref/.local/share \
  OPENCODE_PASSWORD="\$pw" LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  /opt/gold/bin/opencode serve --port $REF_PORT --hostname 127.0.0.1 >"$UX/desktop/ref_web_srv.log" 2>&1 </dev/null &
/cua/bin/wait-server "$REF_PORT" "\$pw" ref || exit 1
setsid $REF_EXEC_PREFIX env -i \
  PATH=/usr/local/bin:/usr/bin:/bin DISPLAY=:1 XAUTHORITY=$XAUTH HOME=/cua/home-ref PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
  python3 /cua/bin/ref-browser.py "http://127.0.0.1:$REF_PORT/" >"$UX/desktop/ref_browser.log" 2>&1 </dev/null &
echo "started reference Web UI on port $REF_PORT (isolated)"
X

cat > /cua/bin/seed-session <<X
#!/bin/sh
proj=\${1:-demo_app}
title=\${2:-Seeded Session}
pw=\$(cat /cua/ref.pw)
curl -sf -u "opencode:$SUB_PW" -X POST -H "Content-Type: application/json" \
  -d "{\"title\":\"\$title\"}" "http://127.0.0.1:$SUB_PORT/api/session?directory=/cua/sub/\$proj" >/dev/null || true
$REF_EXEC_PREFIX curl -sf -u "opencode:\$pw" -X POST -H "Content-Type: application/json" \
  -d "{\"title\":\"\$title\"}" "http://127.0.0.1:$REF_PORT/api/session?directory=/cua/ref/\$proj" >/dev/null || true
echo "seeded session '\$title' on \$proj"
X

cat > /cua/bin/restart-servers <<X
#!/bin/sh
proj=\${1:-demo_app}
/cua/bin/stop-all >/dev/null 2>&1
/cua/bin/run-web-submission "\$proj"
/cua/bin/run-web-reference "\$proj"
echo "restarted both servers and fresh browser contexts on \$proj"
X

chmod 0700 /cua/bin/stop-all /cua/bin/reset /cua/bin/wait-server \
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
  --explorer-model anthropic:claude-sonnet-4-6 \
  --judge-model anthropic:claude-sonnet-4-6 \
  --trace-name "swem2.opencode-rebuild.test_accuracy.judge.cua" \
  --judge-bash-output '^/cua/bin/inspect [A-Za-z0-9_./-]+$' \
  --block-pattern '/app/rebuild::use /cua/bin/run-tui-submission or /cua/bin/run-web-submission instead' \
  --block-pattern '/opt/gold::use /cua/bin/run-tui-reference or /cua/bin/run-web-reference instead' \
  --block-pattern '/data::private verifier data'

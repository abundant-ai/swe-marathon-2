#!/usr/bin/env bash
set -euo pipefail

export DISPLAY=:99
export XDG_RUNTIME_DIR=/tmp/xdg-runtime
mkdir -p "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"

Xvfb :99 -screen 0 1280x800x24 -ac +extension GLX +render -noreset >/tmp/xvfb.log 2>&1 &
XVFB_PID=$!
sleep 1

eval "$(dbus-launch --sh-syntax)"
/usr/libexec/at-spi-bus-launcher --launch-immediately >/tmp/atspi.log 2>&1 &
sleep 0.5
openbox >/tmp/openbox.log 2>&1 &
sleep 0.5

run_gui_once() {
  local tag="$1"
  local port="$2"
  local home="/tmp/gui-home-${tag}"
  rm -rf "$home"
  mkdir -p "$home"
  echo "=== LAUNCH GUI (${tag}, port=${port}) ==="
  HOME="$home" \
  LP_NUM_THREADS=1 \
  /opt/desktop/bin/solidcraft --sample --control "$port" --new-instance >"/tmp/gui_${tag}.stdout" 2>"/tmp/gui_${tag}.stderr" &
  local pid=$!

  local wid=""
  for i in $(seq 1 40); do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "  [EXITED EARLY]"
      tail -n 20 "/tmp/gui_${tag}.stderr"
      return 1
    fi
    wid=$(xdotool search --onlyvisible --name "SolidCraft" 2>/dev/null | head -n 1 || true)
    if [[ -n "$wid" ]]; then
      echo "  window detected at tick $i: wid=$wid"
      break
    fi
    sleep 0.5
  done

  xdotool windowmove "$wid" 0 0 || true
  xdotool windowsize "$wid" 1280 800 || true
  sleep 3

  import -window root "/out/gui_${tag}.png"
  echo "  screenshot saved: $(stat -c%s /out/gui_${tag}.png) bytes, colors=$(identify -format '%k' /out/gui_${tag}.png)"

  # Probe bridged MCP against live GUI!
  echo "  --- bridged MCP probe ---"
  printf '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"probe","version":"1"}}}\n{"jsonrpc":"2.0","method":"notifications/initialized"}\n{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"inspect_design","arguments":{}}}\n' \
    | HOME="$home" /opt/cli/solidcraft-cli mcp --connect "127.0.0.1:${port}" 2>/tmp/mcp_bridge.err | head -c 500 || true
  echo ""

  # Probe AT-SPI accessibility tree
  python3 - <<'PY' || true
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi
desk = Atspi.get_desktop(0)
print(f"  AT-SPI desktop apps: {desk.get_child_count()}")
def count_nodes(obj, depth=0):
    if obj is None or depth > 12:
        return 0
    n = 1
    for i in range(min(obj.get_child_count(), 200)):
        n += count_nodes(obj.get_child_at_index(i), depth + 1)
    return n
for i in range(desk.get_child_count()):
    app = desk.get_child_at_index(i)
    if app:
        print(f"    app[{i}]: name={app.get_name()!r} children={app.get_child_count()} nodes={count_nodes(app)}")
PY

  # Test interactive xdotool keypress ('s' opens Search commands)
  xdotool windowfocus "$wid" || true
  xdotool key s || true
  sleep 1
  import -window root "/out/gui_${tag}_after_s.png"

  kill "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
}

run_gui_once "A" 7878
run_gui_once "B" 7879

echo "=== GUI A vs B PIXEL DIFF (initial) ==="
compare -metric AE /out/gui_A.png /out/gui_B.png /tmp/diff1.png 2>&1 || true
echo ""
echo "=== GUI A vs B PIXEL DIFF (after pressing 's') ==="
compare -metric AE /out/gui_A_after_s.png /out/gui_B_after_s.png /tmp/diff2.png 2>&1 || true
echo ""
echo "=== GUI A initial vs after 's' DIFF ==="
compare -metric AE /out/gui_A.png /out/gui_A_after_s.png /tmp/diff3.png 2>&1 || true
echo ""

kill "$XVFB_PID" 2>/dev/null || true

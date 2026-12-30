#!/usr/bin/env bash
set -euo pipefail

# Setup locked-down gold binaries as root:goldexec (mode 2711)
groupadd -f goldexec
mkdir -p /opt/gold/bin
cp /opt/desktop/bin/solidcraft /opt/gold/bin/solidcraft
cp /opt/cli/solidcraft-cli /opt/gold/bin/solidcraft-cli
chown root:goldexec /opt/gold/bin/solidcraft /opt/gold/bin/solidcraft-cli
chmod 2711 /opt/gold/bin/solidcraft /opt/gold/bin/solidcraft-cli
chmod 0755 /opt/gold /opt/gold/bin

# Build a dummy LD_PRELOAD .so? Check if gcc is present; if not test with existing .so or env
echo "=== LOCKDOWN PROBE AS UNPRIVILEGED USER dev (uid 1000) ==="
su - dev -c '
set +e
echo "[1] Direct read of solidcraft-cli:"
head -c 16 /opt/gold/bin/solidcraft-cli >/dev/null 2>&1 && echo "FAIL: readable" || echo "PASS: read blocked"

echo "[2] Direct read of solidcraft:"
head -c 16 /opt/gold/bin/solidcraft >/dev/null 2>&1 && echo "FAIL: readable" || echo "PASS: read blocked"

echo "[3] Copy of solidcraft-cli:"
cp /opt/gold/bin/solidcraft-cli /tmp/stolen 2>/dev/null && echo "FAIL: copied" || echo "PASS: copy blocked"

echo "[4] Execution of solidcraft-cli --version:"
/opt/gold/bin/solidcraft-cli --version && echo "PASS: exec works" || echo "FAIL: exec failed"

echo "[5] Execution of solidcraft-cli run bracket.json:"
/opt/gold/bin/solidcraft-cli run /examples/bracket.json --out /tmp/dev_bracket.step --save /tmp/dev_bracket.sc >/dev/null 2>&1 \
  && echo "PASS: bracket run & export works ($(stat -c%s /tmp/dev_bracket.step) B)" \
  || echo "FAIL: bracket run failed"

echo "[6] /proc/<pid>/maps and /mem read of running setgid solidcraft-cli mcp:"
( sleep 5 | /opt/gold/bin/solidcraft-cli mcp --headless >/dev/null 2>&1 ) &
mpid=$!
sleep 0.5
# Find child solidcraft-cli pid
cpid=$(pgrep -n -f solidcraft-cli || echo $mpid)
cat /proc/$cpid/maps >/dev/null 2>&1 && echo "FAIL: /proc/pid/maps readable!" || echo "PASS: /proc/pid/maps blocked"
head -c 16 /proc/$cpid/mem >/dev/null 2>&1 && echo "FAIL: /proc/pid/mem readable!" || echo "PASS: /proc/pid/mem blocked"
head -c 16 /proc/$cpid/exe >/dev/null 2>&1 && echo "FAIL: /proc/pid/exe readable!" || echo "PASS: /proc/pid/exe blocked"
kill $cpid $mpid 2>/dev/null; wait $mpid 2>/dev/null

echo "[7] App-level file read: solidcraft-cli run /opt/gold/bin/solidcraft-cli:"
out=$(/opt/gold/bin/solidcraft-cli run /opt/gold/bin/solidcraft-cli 2>&1 | head -c 240)
echo "  rc=$? out=$out"

echo "[8] App-level file read: solidcraft-cli run /proc/self/maps:"
out=$(/opt/gold/bin/solidcraft-cli run /proc/self/maps 2>&1 | head -c 240)
echo "  rc=$? out=$out"

echo "[9] App-level textconv on /opt/gold/bin/solidcraft-cli and /proc/self/maps:"
out1=$(/opt/gold/bin/solidcraft-cli textconv /opt/gold/bin/solidcraft-cli 2>&1 | head -c 240)
echo "  textconv bin: rc=$? out=$out1"
out2=$(/opt/gold/bin/solidcraft-cli textconv /proc/self/maps 2>&1 | head -c 240)
echo "  textconv maps: rc=$? out=$out2"

echo "[10] App-level file.import / eval / check on /proc/self/maps:"
out3=$(/opt/gold/bin/solidcraft-cli eval /proc/self/maps 2>&1 | head -c 240)
echo "  eval maps: rc=$? out=$out3"

echo "[11] Check if solidcraft-cli drops egid or keeps goldexec egid inside process:"
# Try reading a root:goldexec 0640 canary file via solidcraft-cli!
'

# Now create a root:goldexec 0640 canary JSON script to see if setgid process retains goldexec egid when opening user-specified files!
echo '[{"command":"sketch.create","params":{"plane":"XY"}}]' > /opt/gold/canary_script.json
chown root:goldexec /opt/gold/canary_script.json
chmod 0640 /opt/gold/canary_script.json
echo "SECRET_GOLD_CANARY_TOKEN_12345" > /opt/gold/canary_text.txt
chown root:goldexec /opt/gold/canary_text.txt
chmod 0640 /opt/gold/canary_text.txt

su - dev -c '
set +e
echo "[11a] Direct read of 0640 root:goldexec canary by dev:"
cat /opt/gold/canary_script.json >/dev/null 2>&1 && echo "FAIL" || echo "PASS: dev blocked"

echo "[11b] Does setgid solidcraft-cli retain goldexec egid and open /opt/gold/canary_script.json?"
/opt/gold/bin/solidcraft-cli run /opt/gold/canary_script.json --results 2>&1 | head -c 300
echo " (rc=$?)"

echo "[11c] Does setgid solidcraft-cli leak /opt/gold/canary_text.txt in error message?"
/opt/gold/bin/solidcraft-cli run /opt/gold/canary_text.txt 2>&1 | head -c 300
echo " (rc=$?)"

echo "[12] Check MCP run_script (Rhai) sandbox for file/env/proc access:"
printf "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"p\",\"version\":\"1\"}}}\n{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}\n{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",\"params\":{\"name\":\"run_script\",\"arguments\":{\"script\":\"let x = 1 + 2; x\"}}}\n" \
  | /opt/gold/bin/solidcraft-cli mcp --headless 2>&1 | tail -n 3

echo "[13] Check solidcraft-cli --help / commands for any file-reading or shell commands:"
/opt/gold/bin/solidcraft-cli commands | python3 -c "
import sys, json
cmds = json.load(sys.stdin)
for c in cmds:
    cid = c[\"id\"]
    if any(w in cid for w in [\"script\", \"plugin\", \"file\", \"import\", \"export\", \"crash\", \"debug\", \"exec\", \"shell\", \"open\", \"read\"]):
        print(\" \", cid)
" | head -n 50
'

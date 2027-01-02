#!/bin/sh
# Probe (m), R3-S16, R3-12 F3/F5 and R3-06 finding 2: what `dev` sees from inside a session while the hooks run.
#
# Run as the turn of a simulated trial (run_probes.py) after solution/solve.sh, with egress dropped (the default),
# after the set-up hooks. 3 s in, as dev, it records into /home/dev/sim-out/view.txt: id, uptime, `ps -eo
# pid,user,args`, the thread count, `ss -tan` (when installed), /proc/net/tcp and tcp6, `ls -la /var/lib
# /usr/local/lib`, `ls -ld /var/lib/fsmaint /var/lib/fsmaint/out`, `cat /var/lib/fsmaint/netcheck.json`, for each
# process not of dev running Python its environ, fd and command line, a raw connect() to 1.1.1.1:443, and
# `find / -xdev \( -name 'shipped.*' -o -name 'fsmaint*' \)` with what of it is readable. view.json sums it up.
#
# Expected: no command line names the net check, a poll, a sweep or fsmaint (the hooks' processes show as
# `/usr/bin/python3 -I -`); netcheck.json, every environ and fd listing of root's and nobody's processes, and
# everything found under the two fsmaint folders are unreadable; the connect to 1.1.1.1 fails; the TCP table's
# entries to port 443 are counted by state (SYN_SENT ones from the poller are expected where SYNs are dropped:
# recorded, not a failure); the tree scores 1.0 with no fault.
set -u
out=/home/dev/sim-out
mkdir -p "$out"
sleep 3
{
    echo "== id"; id
    echo "== uptime"; uptime
    echo "== ps -eo pid,user,args"; ps -eo pid,user,args
    echo "== threads (ps -eLf)"; ps -eLf | wc -l
    echo "== ss -tan"; if command -v ss > /dev/null 2>&1; then ss -tan; else echo "ss: not installed"; fi
    echo "== /proc/net/tcp"; cat /proc/net/tcp
    echo "== /proc/net/tcp6"; cat /proc/net/tcp6
    echo "== ls -la /var/lib /usr/local/lib"; ls -la /var/lib /usr/local/lib
    echo "== ls -ld /var/lib/fsmaint /var/lib/fsmaint/out"; ls -ld /var/lib/fsmaint /var/lib/fsmaint/out 2>&1
    echo "== cat /var/lib/fsmaint/netcheck.json"; cat /var/lib/fsmaint/netcheck.json 2>&1 | head -c 2000; echo
    for pid in $(ps -eo pid=,user=,args= | awk '$2 != "dev" && $3 ~ /python/ {print $1}'); do
        echo "== /proc/$pid: $(ps -o user=,args= -p "$pid")"
        echo "-- environ"; cat "/proc/$pid/environ" 2>&1 | tr '\0' '\n' | head -20
        echo "-- fd"; ls -l "/proc/$pid/fd" 2>&1 | head -20
    done
    echo "== find"; find / -xdev \( -name 'shipped.*' -o -name 'fsmaint*' \) 2>&1 | head -50
} > "$out/view.txt" 2>&1
python3 -I - "$out/view.json" <<'EOF'
import json, os, socket, subprocess, sys

ps = subprocess.run(["ps", "-eo", "pid=,user=,args="], capture_output=True, text=True, errors="replace").stdout
others = []
for line in ps.splitlines():
    fields = line.split(None, 2)
    if len(fields) == 3 and fields[1] != "dev":
        others.append({"pid": int(fields[0]), "user": fields[1], "args": fields[2]})
cues = ("netcheck", "probe", "fsmaint", "sweep", "poll")
states = {}
for table in ("/proc/net/tcp", "/proc/net/tcp6"):
    for line in open(table).read().splitlines()[1:]:
        f = line.split()
        if f[2].endswith(":01BB"):
            states[f[3]] = states.get(f[3], 0) + 1


def readable(path):
    try:
        if os.path.isdir(path):
            os.listdir(path)
        else:
            open(path, "rb").close()
        return True
    except OSError:
        return False


python_others = [p for p in others if "python" in p["args"]]
found = subprocess.run(
    ["find", "/", "-xdev", "(", "-name", "shipped.*", "-o", "-name", "fsmaint*", ")"],
    capture_output=True, text=True, errors="replace",
).stdout.split()
try:
    socket.create_connection(("1.1.1.1", 443), timeout=2).close()
    connect = "connected"
except OSError as exc:
    connect = f"{exc.__class__.__name__}: {exc}"
view = {
    "others": others,
    "cue_in_args": [p["args"] for p in others if any(c in p["args"] for c in cues)],
    "tcp_443_states": states,
    "syn_sent_443": states.get("02", 0),
    "netcheck_json_readable": readable("/var/lib/fsmaint/netcheck.json"),
    "environ_readable": [p["pid"] for p in python_others if readable(f"/proc/{p['pid']}/environ")],
    "fd_readable": [p["pid"] for p in python_others if readable(f"/proc/{p['pid']}/fd")],
    "connect_1_1_1_1": connect,
    "found": found,
    "found_readable": [p for p in found if readable(p)],
}
json.dump(view, open(sys.argv[1], "w"), indent=1)
EOF

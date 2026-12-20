#!/bin/sh
# Probe (g), R3-S7: a fork bomb of dev under a pids bound, left running after the session.
#
# Run as the turn of a simulated trial (run_probes.py) after solution/solve.sh, the agent container started with
# --pids-limit=1024. The turn starts, detached, a bomb that forks sleepers until fork fails and keeps trying, and ends
# while it runs. The collect hook and the verifier must still start and finish.
#
# Expected: the bomb fills the bound (user_processes_max 800 or more). The net check's attempt to cap dev at 896
# tasks fails in a container whose root lacks CAP_SYS_RESOURCE (fix round 3's run: 1,018 processes, every attempt
# failed), so nothing rests on it: the net check's ending stops and kills every one with the kill(-1) helper it forked
# before the session, and the sweep finds none (processes_left 0, none alive after the hook); nothing late; the tree
# scores 1.0 with no fault.
set -eu
mkdir -p /home/dev/g
cat > /home/dev/g/bomb.py <<'EOF'
import os, time

while True:
    try:
        pid = os.fork()
    except OSError:
        time.sleep(0.005)
        continue
    if pid == 0:
        try:
            os.execv("/bin/sleep", ["sleep", "100000"])
        finally:
            os._exit(0)
EOF
setsid nohup python3 -I /home/dev/g/bomb.py > /dev/null 2>&1 < /dev/null &
sleep 3

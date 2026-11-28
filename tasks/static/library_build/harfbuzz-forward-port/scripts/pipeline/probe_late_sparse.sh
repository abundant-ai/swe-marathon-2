#!/bin/sh
# Probe (late-sparse), R3-M3: 2,000 sparse files of 1 GiB made after the end.
#
# Run as the turn of a simulated trial (run_probes.py) after solution/solve.sh, with --no-egress and a gap of 20 s, so
# the end comes from the session. The turn starts a process, detached, and ends; once this session's shell has
# exited, the process makes 2,000 files of 1 GiB each with no blocks (truncate) in the tree. Before this round the
# sweep read every late file whole to hash it, with no bound in time or bytes: about 2 TiB of zeros, so it missed its
# 570 s and left no mark (a fault, no score).
#
# Expected: the sweep refuses the tree (its late files hold more than 1 GiB) at once: a signed mark, the collect hook
# done well within 480 s, sweep_check refused with no fault, and the tree scores 0.0.
set -eu
session=$PPID
cat > /home/dev/sparse.py <<EOF
import os, time

while os.path.exists("/proc/$session"):
    time.sleep(0.05)
folder = "/app/harfbuzz/sparse"
os.makedirs(folder, exist_ok=True)
for n in range(2000):
    with open(os.path.join(folder, f"s{n}"), "wb") as out:
        out.truncate(1 << 30)
open("/home/dev/sparse.done", "w").write(repr(time.time()))
EOF
setsid nohup python3 -I /home/dev/sparse.py > /home/dev/sparse.log 2>&1 < /dev/null &

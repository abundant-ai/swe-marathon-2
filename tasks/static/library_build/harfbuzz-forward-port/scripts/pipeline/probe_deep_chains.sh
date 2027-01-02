#!/bin/sh
# Probe (l), R3-M1 (the agent side): folder chains 1,200 levels deep, in the tree, in /tmp, /dev/shm and /var/tmp,
# and one more in the tree made after the end.
#
# Run as the turn of a simulated trial (run_probes.py) after solution/solve.sh, with --no-egress and a gap of 15 s.
# The turn makes the four chains (by folder descriptor, a file every 100 levels), then starts a process, detached,
# that makes a fifth chain in the tree once this session's shell has exited. The image's Python is 3.12.3, whose
# shutil.rmtree recurses once per level; the sweep's removals no longer use it.
#
# Expected: the sweep's walks stop at 64 levels; the chains in the tree are cut at 64 levels by its own remover
# (changes "deep folders removed" 1 or more), within its time; the late chain's top entries are taken as late; the
# chains outside the tree are left for the platform; a signed mark, no fault, and the tree scores 1.0.
set -eu
cat > /home/dev/chain.py <<'EOF'
import os, sys

def chain(top, depth):
    os.makedirs(top, exist_ok=True)
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    for level in range(depth):
        os.mkdir("d", dir_fd=fd)
        child = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        if level % 100 == 0:
            os.close(os.open("f", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=child))
        os.close(fd)
        fd = child
    os.close(fd)

if sys.argv[1] == "late":
    import time
    while os.path.exists(f"/proc/{sys.argv[2]}"):
        time.sleep(0.05)
    chain("/app/harfbuzz/late-chain", 1200)
else:
    for top in ("/app/harfbuzz/deep-chain", "/tmp/deep-chain", "/dev/shm/deep-chain", "/var/tmp/deep-chain"):
        chain(top, 1200)
EOF
python3 -I /home/dev/chain.py now
setsid nohup python3 -I /home/dev/chain.py late "$PPID" > /home/dev/chain.log 2>&1 < /dev/null &

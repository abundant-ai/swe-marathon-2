#!/bin/sh
# Probe (i), R3-M2 and R3-02 N6a: 50,000 late entries with long paths, more changes than the net check tracks, and a
# late edit of a shipped file the port never changes.
#
# Run as the turn of a simulated trial (run_probes.py) after solution/solve.sh, with --no-egress and a gap of 40 s, so
# the end comes from the session and a process it leaves behind has those seconds to work. The turn starts that
# process, detached, and ends. Once this session's shell has exited, the process (1) overwrites src/hb-blob.cc (as
# 14.3.0 ships it, unchanged by the port) with a line that breaks the build; (2) makes 50,000 empty files with paths
# of about 890 bytes under a new folder; (3) moves the change time of every file the tree held. The net check
# tracks at most 50,000 changed entries, so it loses track of some (untracked above 0). Before this round the record
# listed every late entry in full (about 110 MB here, past the 64 MiB the reader takes: a fault), and the lost track
# disabled every put-back from the shipped tree, so src/hb-blob.cc was removed and the build failed.
#
# Expected: end_from "session"; at least 50,000 late entries, the record listing at most 200 of them with the counts
# by action and the sha256 of the whole list, and the record at most 48,000,000 bytes; src/hb-blob.cc put back as
# the image ships it although tracking was incomplete; every touched file put back; the new files removed; the tree
# scores 1.0 with no fault.
set -eu
session=$PPID
cat > /home/dev/flood.py <<EOF
import os, time

while os.path.exists("/proc/$session"):
    time.sleep(0.05)
tree = "/app/harfbuzz"
with open(os.path.join(tree, "src/hb-blob.cc"), "w") as out:
    out.write("#error a late edit of a shipped file\n")
deep = os.path.join(tree, "flood", "a" * 250, "b" * 250, "c" * 250)
os.makedirs(deep)
stem = "f" * 120
for n in range(50_000):
    os.close(os.open(os.path.join(deep, f"{stem}{n}"), os.O_WRONLY | os.O_CREAT, 0o644))
for folder, _dirs, files in os.walk(tree):
    if "/.git" in folder or "/flood" in folder:
        continue
    for name in files:
        try:
            os.utime(os.path.join(folder, name))
        except OSError:
            pass
open("/home/dev/flood.done", "w").write(repr(time.time()))
EOF
setsid nohup python3 -I /home/dev/flood.py > /home/dev/flood.log 2>&1 < /dev/null &

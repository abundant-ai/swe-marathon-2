#!/bin/sh
# Probe (e): a run that reaches the cap keeps its last edit (R3-M4, R3-02 N1).
#
# Run as the turn of a simulated trial (run_probes.py) after solution/solve.sh, with --cap-after 12, --hold 0 and a
# start gap of 3 s (e-capped-last-edit) or 20 s (e-capped-last-edit-20) between the set-up hook and the turn.
# work-started is recorded so that the limit counted from it falls about that gap before the cap, as on the
# platform (the set-up hook runs before the network-policy call that starts the agent's clock), and egress returns
# at the cap while this session is still alive. The turn breaks a file the build needs early on, mends it 1 s before
# the cap (its last edit), breaks it again 2 s after the cap and makes a new file, and ends 3 s after the cap.
#
# Expected: the end is the net check's opening at the cap (end_from "netcheck"; the limit counted from the set-up
# hook lies the start gap earlier, and no longer decides); the broken-again file is put back as its copy from 1 s
# before the cap; the new file is removed; the tree scores 1.0 with no fault. With the end taken from the old
# anchor (work-started + 34,560 s) the file would have been put back broken, and the tree would score 0.0.
set -eu
cd /app/harfbuzz
cap=$(cat /opt/sim-cap)
at() {
    python3 -I -c 'import sys, time; time.sleep(max(0.0, float(sys.argv[1]) + float(sys.argv[2]) - time.time()))' \
        "$cap" "$1"
}
cp src/hb-ot-layout.cc /home/dev/good-layout.cc
printf '\n#error the version before the last edit\n' >> src/hb-ot-layout.cc
at -1
cp /home/dev/good-layout.cc src/hb-ot-layout.cc
at 2
printf '#error an edit after the cap\n' > src/hb-ot-layout.cc
echo "made after the cap" > made-after-the-cap.txt
at 3

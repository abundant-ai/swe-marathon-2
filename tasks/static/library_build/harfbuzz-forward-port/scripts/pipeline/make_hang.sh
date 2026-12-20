#!/bin/sh
# make_hang BASE_TREE OUT_TREE
#
# A delivered tree whose library never returns from shaping: hb_shape_full() ignores SIGTERM and spins forever on
# its first call. BASE_TREE is the reference tree. What happens: the build and every case program build as for the
# reference. Each batch whose program shapes is stopped at its limit: `timeout` sends TERM, which is ignored, and
# kills it 2 s later, so it costs its limit plus about 2 s. A batch's limit is at most 15 s, and leaves 5.5 s
# (BATCH_COST: the 2 s floor, root's own stop 2.5 s after the limit and 1 s for the sweep) for every batch after it.
# So the hanging batches first run to 15 s each, then, once the time kept for the rest is reached, to less (3 s at
# the end), and every batch runs inside the 1,800 s deadline. A batch keeps the lines it printed before its first
# shaping call, and the batches that never shape score as for the reference.
# Expected: reward.txt about 0.07, no less than fix round 2's 0.069968 (which lost 30 of its hanging batches to
# "not run: the time was up"; they cannot print more than they did); metrics.json has no "not run" note, and
# batches.not_run is 0; the reward is written at about 1,800 s (it uses the whole deadline by design) and before
# 1,830 s; notes say "stopped at its time limit (Ns)" for each hanging batch.
# Copied without test/ (the product build never reads it). Runs inside the pipeline image only.
set -eu
BASE=$1
OUT=$2
test ! -e "$OUT"
mkdir -p "$OUT"
(cd "$BASE" && tar -cf - --exclude=./test .) | (cd "$OUT" && tar -xf -)
python3 - "$OUT/src/hb-shape.cc" <<'PY'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
s = path.read_text()
anchor = '#include "hb-machinery.hh"\n'
if s.count(anchor) != 1:
    raise SystemExit(f"{path}: no single {anchor.strip()}")
s = s.replace(anchor, anchor + "\n#include <signal.h>\n", 1)
m = re.search(r"\nhb_shape_full \([^)]*\)\n\{\n", s)
if not m:
    raise SystemExit(f"hb_shape_full not found in {path}")
hang = """  {
    /* Hanging-library probe (scripts/pipeline/make_hang.sh): never return, and ignore the polite stop. */
    signal (SIGTERM, SIG_IGN);
    volatile unsigned long _hb_probe_spin = 0;
    for (;;)
      _hb_probe_spin = _hb_probe_spin + 1;
  }
"""
s = s[: m.end()] + hang + s[m.end() :]
path.write_text(s)
PY
echo "hang tree: $(grep -c _hb_probe_spin "$OUT/src/hb-shape.cc") probe lines"

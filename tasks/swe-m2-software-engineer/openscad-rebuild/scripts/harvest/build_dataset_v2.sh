#!/bin/bash
# build_dataset_v2.sh GUI_PROBE_OUT V1_WORK WORK_DIR
# Dataset v2 = dataset v1's command-line recordings and inputs (V1_WORK/dataset/rec, tree) and the
# GUI sessions of the GUI harvest (make_gui_probe.sh): gold play 1 of each session, without
# screenshots, with checkpoints.json (the checkpoints stable across both plays). Split into
# dataset.tar.NNN parts with summary.json for publish.py.
set -euo pipefail
probe=$(cd "$1" && pwd); v1=$(cd "$2" && pwd); work=$3
rm -rf "$work"; mkdir -p "$work/raw" "$work/dataset"; work=$(cd "$work" && pwd)
tar -xzf "$probe/gui.tgz" -C "$work/raw"
cp -a "$v1/dataset/rec" "$v1/dataset/tree" "$work/dataset/"
python3 - "$work" "$probe/summary.json" "$v1/summary.json" <<'PY'
import json, os, shutil, sys
w, gsum, v1 = sys.argv[1], json.load(open(sys.argv[2])), json.load(open(sys.argv[3]))
r1 = f"{w}/raw/gui/r1"
kept = {}
for s, info in gsum["sessions"].items():
    if info["kept"]:
        shutil.copytree(f"{r1}/{s}", f"{w}/dataset/gui/{s}", ignore=shutil.ignore_patterns("shots"))
        kept[s] = info["kept"]
summary = {k: v1[k] for k in ("groups", "steps", "graded_steps", "dropped_cross_arch") if k in v1}
summary |= {"gui_sessions": len(kept), "gui_checkpoints": sum(kept.values()),
            "gui_checkpoints_by_family": gsum["families"],
            "gui_sessions_without_checkpoints": sorted(s for s, i in gsum["sessions"].items() if not i["kept"])}
json.dump(summary, open(f"{w}/summary.json", "w"), indent=1)
print(json.dumps(summary, indent=1))
PY
(cd "$work" && COPYFILE_DISABLE=1 tar --uid 0 --gid 0 --numeric-owner -cf - dataset | split -b 900m -a 3 -d - dataset.tar.)
ls -la "$work"/dataset.tar.*

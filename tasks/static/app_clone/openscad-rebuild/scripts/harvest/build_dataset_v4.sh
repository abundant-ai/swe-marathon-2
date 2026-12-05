#!/bin/bash
# build_dataset_v4.sh HARVEST_OUT V3_WORK WORK_DIR
# Dataset v4 = dataset v3's command-line recordings, plus the cases make_probe_v4.sh recorded
# (gen_cases_more.py), with the generated inputs of experiment/bundle/gen, and the GUI sessions
# of that harvest (gold play 1, checkpoints stable across both plays). New steps a do-nothing
# program passes are not graded (package.py). Split into dataset.tar.NNN with summary.json.
set -euo pipefail
src=$(cd "$1" && pwd); v3=$(cd "$2" && pwd); work=$3
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
rm -rf "$work"; mkdir -p "$work/raw" "$work/dataset"; work=$(cd "$work" && pwd)
tar -xzf "$src/rec.tgz" -C "$work/raw"
tar -xzf "$src/gui.tgz" -C "$work/raw"
cp -a "$v3/dataset/tree" "$work/dataset/tree"
rm -rf "$work/dataset/tree/gen" && cp -a "$task/experiment/bundle/gen" "$work/dataset/tree/gen"

# 0. only the cases gen_cases.py still makes (some were dropped after the harvest)
python3 "$here/gen_cases.py" "$work/gen-check" "$work/cases.jsonl" > /dev/null
python3 - "$work" <<'PY'
import json, sys
w = sys.argv[1]
keep = {json.loads(l)["group"] for l in open(f"{w}/cases.jsonl", encoding="utf-8")}
rows = [l for l in open(f"{w}/raw/rec/records.jsonl", encoding="utf-8") if json.loads(l)["group"] in keep]
print("recorded groups kept:", len(rows))
open(f"{w}/raw/rec/records.jsonl", "w", encoding="utf-8").writelines(rows)
PY

# 1. the new steps against a do-nothing program
printf '#!/bin/sh\nexit 1\n' > "$work/nop"; chmod +x "$work/nop"
python3 "$here/replay.py" "$work/raw/rec" "$work/nop" "$work/nop-out" --data "$work/dataset/tree/data" \
  --examples "$work/dataset/tree/examples" --gen "$work/dataset/tree/gen" --jobs 8 > "$work/nop.log" 2>&1
python3 "$here/package.py" "$work/raw/rec" "$work/nop-out/results.jsonl" "$work/new-rec"

# 2. v3's recordings and the new ones
cp -a "$v3/dataset/rec" "$work/dataset/rec"
cat "$work/new-rec/records.jsonl" >> "$work/dataset/rec/records.jsonl"
cp -a "$work/new-rec/files/." "$work/dataset/rec/files/"

# 3. the GUI sessions, and the summary
python3 - "$work" "$src/summary.json" "$v3/summary.json" <<'PY'
import json, shutil, sys
w, gsum, v3 = sys.argv[1], json.load(open(sys.argv[2])), json.load(open(sys.argv[3]))
kept = {}
for s, info in gsum["sessions"].items():
    if info["kept"]:
        shutil.copytree(f"{w}/raw/gui/r1/{s}", f"{w}/dataset/gui/{s}", ignore=shutil.ignore_patterns("shots"))
        kept[s] = info["kept"]
groups = steps = graded = 0
for l in open(f"{w}/dataset/rec/records.jsonl", encoding="utf-8"):
    c = json.loads(l); groups += 1
    for st in c["record"]:
        steps += 1; graded += bool(st.get("graded", True))
summary = {"groups": groups, "steps": steps, "graded_steps": graded,
           "dropped_cross_arch": v3.get("dropped_cross_arch", []),
           "gui_sessions": len(kept), "gui_checkpoints": sum(kept.values()),
           "gui_checkpoints_by_family": gsum["families"],
           "gui_sessions_without_checkpoints": sorted(s for s, i in gsum["sessions"].items() if not i["kept"])}
json.dump(summary, open(f"{w}/summary.json", "w"), indent=1)
print(json.dumps(summary, indent=1))
PY
(cd "$work" && COPYFILE_DISABLE=1 tar --uid 0 --gid 0 --numeric-owner -cf - dataset | split -b 900m -a 3 -d - dataset.tar.)
ls -la "$work"/dataset.tar.*

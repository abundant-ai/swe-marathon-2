#!/bin/bash
# build_dataset.sh PULLED_OUT_DIR WORK_DIR
# From the harvest task's /out (rec.tgz with rec/ and gui/r1, gui/r2) to the published dataset:
#  1. replay the recording with a do-nothing program (oscad-cmp image) and mark the steps it
#     passes as not graded (package.py);
#  2. keep GUI sessions that ended normally and wrote the same files in both gold runs;
#  3. assemble dataset/ = rec/ + gui/ (gold run 1, no screenshots) + tree/ (inputs) and split it
#     into dataset.tar.NNN parts with summary.json, as the verifier image expects.
set -euo pipefail
src=$(cd "$1" && pwd); work=$2; here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
rm -rf "$work"; mkdir -p "$work/raw" "$work/dataset"; work=$(cd "$work" && pwd)
tar -xzf "$src/rec.tgz" -C "$work/raw"
mkdir -p "$work/dataset/tree" && tar -xf "$task/experiment/bundle/data.tar" -C "$work/dataset/tree"
docker run --rm -v "$here":/h:ro -v "$work":/w oscad-cmp:dev bash -c '
  printf "#!/bin/sh\nexit 1\n" > /tmp/nop; chmod +x /tmp/nop
  Xvfb :7 >/dev/null 2>&1 & export DISPLAY=:7; sleep 1
  /opt/cmp/bin/python /h/replay.py /w/raw/rec /tmp/nop /w/nop --data /w/dataset/tree/data \
    --examples /w/dataset/tree/examples --gen /w/dataset/tree/gen --jobs 8 >/w/nop.log 2>&1
  /opt/cmp/bin/python /h/package.py /w/raw/rec /w/nop/results.jsonl /w/dataset/rec'
python3 - "$work" <<'PY'
import json, os, shutil, sys, hashlib
w = sys.argv[1]; r1, r2 = f"{w}/raw/gui/r1", f"{w}/raw/gui/r2"
def files(d):
    out = {}
    for dd, _, fs in os.walk(f"{d}/files"):
        for f in fs:
            p = os.path.join(dd, f); out[os.path.relpath(p, d)] = hashlib.sha1(open(p, "rb").read()).hexdigest()
    return out
kept, dropped = [], []
for s in sorted(os.listdir(r1)):
    ok = all(open(f"{r}/{s}/status").read().startswith("ok") for r in (r1, r2) if os.path.exists(f"{r}/{s}/status"))
    a, b = files(f"{r1}/{s}"), files(f"{r2}/{s}")
    same = set(a) == set(b) and all(a[k] == b[k] or k.endswith((".3mf", ".pdf")) for k in a)
    if ok and same:
        shutil.copytree(f"{r1}/{s}", f"{w}/dataset/gui/{s}", ignore=shutil.ignore_patterns("shots"))
        kept.append(s)
    else:
        dropped.append(s)
summary = {"gui_kept": kept, "gui_dropped": dropped}
json.dump(summary, open(f"{w}/gui-summary.json", "w"), indent=1); print(summary)
PY
python3 - "$work" <<'PY'
import json, collections, sys
w = sys.argv[1]; fam = collections.Counter(); graded = total = 0
sys.path.insert(0, sys.argv[0].rsplit("/", 1)[0])
for l in open(f"{w}/dataset/rec/records.jsonl", encoding="utf-8"):
    c = json.loads(l)
    for st in c["record"]:
        total += 1; graded += st["graded"]
gui = json.load(open(f"{w}/gui-summary.json"))
json.dump({"groups": sum(1 for _ in open(f"{w}/dataset/rec/records.jsonl")), "steps": total, "graded_steps": graded,
           "gui_sessions": len(gui["gui_kept"]), "gui_dropped": gui["gui_dropped"]},
          open(f"{w}/summary.json", "w"), indent=1)
PY
cat "$work/summary.json"
docker run --rm -v "$work":/w -w /w ubuntu:24.04 bash -c "tar --owner=0 --group=0 --numeric-owner -cf - dataset | split -b 900M -d -a 3 - dataset.tar."
ls -la "$work"/dataset.tar.*

#!/usr/bin/env bash
# build-and-run.sh: builds /workspace/exports/project/UEGame.uproject, then plays the quick-start trace
# (boot -> NEW GAME -> Map_01) with ue-playtest and lists what the run showed.
set -u
P=/workspace/exports/project/UEGame.uproject
cd /opt/unreal
T=UnrealEditor; for f in /workspace/exports/project/Source/*Editor.Target.cs; do [ -f "$f" ] && T=$(basename "$f" .Target.cs); done
if ! Engine/Build/BatchFiles/Linux/Build.sh "$T" Linux Development -Project=$P -WaitMutex > /tmp/build-and-run_build.log 2>&1; then
  echo "build: failed (log: /tmp/build-and-run_build.log)"; exit 1; fi
echo "build: done"
OUT=/tmp/build-and-run; rm -rf $OUT
ue-playtest --project $P --trace /workspace/inputs/assets/brief/traces/quick_start.json --out $OUT --max-seconds 1800 > /dev/null 2>&1
python3 - "$OUT" <<'PY'
import json, sys, os
o = sys.argv[1]; s = json.load(open(os.path.join(o, "summary.json"))) if os.path.exists(os.path.join(o, "summary.json")) else {}
rows = [json.loads(l) for l in open(os.path.join(o, "observe.jsonl"))] if os.path.exists(os.path.join(o, "observe.jsonl")) else []
obs = [r for r in rows if r.get("t") == "obs"]
seen = {
  "the game started and ran the trace": bool(obs) and not s.get("crashed") and not s.get("timed_out"),
  "Map_01 was loaded": any("Map_01" in (r.get("map") or "") for r in obs),
  "health was reported": any("health" in (r.get("reported") or {}) for r in obs),
  "HUD text was on screen": any(r.get("screen_text") for r in obs),
  "no engine errors during play": s.get("error_lines", 1) == 0,
}
for k, v in seen.items(): print(("[x] " if v else "[ ] ") + k)
print("screenshots:", ", ".join(s.get("shots", [])), "in", os.path.join(o, "shots"))
PY

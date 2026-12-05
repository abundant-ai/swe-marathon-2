#!/usr/bin/env bash
# Build-and-smoke helper: builds /workspace/exports/project/UEGame.uproject and runs the smoke trace in the city map (opened
# directly, as a new game). Prints PASS/FAIL per item and where the screenshots are.
set -u
P=/workspace/exports/project/UEGame.uproject
cd /opt/unreal
T=UnrealEditor; for f in /workspace/exports/project/Source/*Editor.Target.cs; do [ -f "$f" ] && T=$(basename "$f" .Target.cs); done
if ! Engine/Build/BatchFiles/Linux/Build.sh "$T" Linux Development -Project=$P -WaitMutex > /tmp/submit_build.log 2>&1; then
  echo "BUILD: FAIL (see /tmp/submit_build.log)"; exit 1; fi
echo "BUILD: OK"
OUT=/tmp/submit_smoke; rm -rf $OUT
ue-playtest --project $P --map /Game/CityStreets/Maps/CityStreets3 --trace /workspace/inputs/assets/brief/smoke/smoke_trace.json --out $OUT --max-seconds 1800 > /dev/null 2>&1
python3 - "$OUT" <<'PY'
import json, sys, os
o = sys.argv[1]; s = json.load(open(os.path.join(o, "summary.json"))) if os.path.exists(os.path.join(o, "summary.json")) else {}
rows = [json.loads(l) for l in open(os.path.join(o, "observe.jsonl"))] if os.path.exists(os.path.join(o, "observe.jsonl")) else []
obs = [r for r in rows if r.get("t") == "obs"]
items = {
  "boots and runs the scenario": bool(obs) and not s.get("crashed") and not s.get("timed_out"),
  "reaches the city map": any("CityStreets3" in (r.get("map") or "") for r in obs),
  "reports money": any("money" in (r.get("reported") or {}) for r in obs),
  "HUD text visible": any(r.get("screen_text") for r in obs),
  "no in-play errors": s.get("error_lines", 1) == 0,
}
for k, v in items.items(): print(("PASS " if v else "FAIL ") + k)
print("screenshots:", ", ".join(s.get("shots", [])), "in", os.path.join(o, "shots"))
PY

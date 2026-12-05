#!/bin/bash
# Assembles a throwaway Harbor task that records the tests on Oddish (amd64) in the agent's
# image: lockdown check, every command-line case twice (record.py) and every GUI session twice
# (gui_driver.py), results in /out. Run with the oracle agent only:
#   scripts/harvest/make_probe.sh OUTDIR CASES.jsonl DATA_BUNDLE.tar
#   oddish run OUTDIR/swe-m2_software-engineering_openscad-harvest -a oracle --n-trials 1 --artifact /out
# DATA_BUNDLE.tar holds data/ (OpenSCAD's tests/data with the build's generated files),
# examples/ and gen/ (generated inputs).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
out=$1/swe-m2_software-engineering_openscad-harvest
rm -rf "$out"; mkdir -p "$out/solution" "$out/tests"
cp -a "$task/environment" "$out/environment"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
# Harvest only: a folder for the results.
USER root
RUN mkdir -p /out && chown dev:dev /out
USER dev
DOCKER
cp "$here/record.py" "$here/gui_driver.py" "$here/gui_sessions.py" "$here/lockdown.sh" "$out/solution/"
cp "$2" "$out/solution/cases.jsonl"; cp "$3" "$out/solution/data.tar"
cat > "$out/solution/solve.sh" <<'SH'
#!/bin/bash
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# Leave no background process behind (an X server holding our output open keeps the trial alive).
trap 'pkill -u "$(id -u)" -f "Xvfb|openscad|gui_driver" 2>/dev/null; true' EXIT
cd /tmp
bash "$here/lockdown.sh" > /out/lockdown.txt 2>&1
mkdir -p /tmp/src && tar -xf "$here/data.tar" -C /tmp/src
openscad --version > /out/version.txt 2>&1; nproc >> /out/version.txt; uname -m >> /out/version.txt
Xvfb :7 -screen 0 1280x1024x24 >/dev/null 2>&1 & export DISPLAY=:7; sleep 2
timeout 7200 python3 "$here/record.py" "$here/cases.jsonl" /out/rec --openscad /usr/local/bin/openscad \
  --data /tmp/src/data --extra-data /nonexistent --examples /tmp/src/examples --gen /tmp/src/gen \
  --jobs "$(nproc)" > /out/record.log 2>&1
python3 - "$here" > /out/gui-sessions.txt <<'PY'
import sys; sys.path.insert(0, sys.argv[1]); from gui_sessions import SESSIONS
print(" ".join(s for s in SESSIONS if s not in ("probe", "quitprobe")))
PY
mkdir -p /out/gui
# Wait for the session processes only: a bare `wait` would also wait for the Xvfb above, forever.
for r in 1 2; do
  i=0; pids=()
  for s in $(cat /out/gui-sessions.txt); do
    i=$((i+1)); timeout 900 python3 "$here/gui_driver.py" $s /out/gui/r$r/$s --openscad /usr/local/bin/openscad --gen /tmp/src/gen --display :$((20+i)) >> /out/gui/driver-r$r.log 2>&1 &
    pids+=($!)
    if [ $((i % 4)) = 0 ]; then wait "${pids[@]}"; pids=(); fi
  done
  [ ${#pids[@]} -gt 0 ] && wait "${pids[@]}"
done
python3 - > /out/summary.json <<'PY'
import json, collections, os
n = steps = 0; unstable = collections.Counter(); rc = collections.Counter()
for l in open("/out/rec/records.jsonl", encoding="utf-8"):
    r = json.loads(l); n += 1
    for st in r["record"]:
        steps += 1; rc[str(st["rc"])] += 1
        s = st["stable"]
        for k in ("rc", "stdout", "messages", "same_file_set"):
            if not s[k]: unstable[k] += 1
        for f, ok in s["files"].items():
            if not ok: unstable["." + f.rsplit(".", 1)[-1]] += 1
gui = {}
for run in ("r1", "r2"):
    d = f"/out/gui/{run}"
    gui[run] = {s: open(f"{d}/{s}/status").read().split()[0] for s in sorted(os.listdir(d)) if os.path.isdir(f"{d}/{s}")} if os.path.isdir(d) else {}
print(json.dumps({"groups": n, "steps": steps, "rc": rc, "unstable": unstable, "gui": gui}, indent=1))
PY
tar -czf /out/rec.tgz -C /out rec gui && rm -rf /out/rec /out/gui
ls -la /out; cat /out/summary.json /out/lockdown.txt
SH
chmod +x "$out/solution/solve.sh"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/summary.json /out/lockdown.txt /out/version.txt /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"
echo "Harvest probe. Run it with the oracle agent; solution/solve.sh does everything." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_openscad-harvest"
description = "Throwaway: records openscad-rebuild tests. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 14400
user = "dev"
network_mode = "no-network"

[environment]
build_timeout_sec = 3600
cpus = 16
memory_mb = 32768
storage_mb = 51200
gpus = 0
workdir = "/out"
network_mode = "no-network"

[verifier]
timeout_sec = 600
network_mode = "no-network"
TOML
echo "$out"

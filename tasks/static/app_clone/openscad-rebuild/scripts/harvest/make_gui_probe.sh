#!/bin/bash
# Assembles a throwaway Harbor task that plays every GUI session (gui_sessions.py) twice with the
# installed OpenSCAD in the agent's image and keeps the checkpoints that came out the same in both
# plays (checkpoints.json per session). Results, with screenshots, in /out/gui.tgz:
#   scripts/harvest/make_gui_probe.sh OUTDIR [SESSION,SESSION,...]   (default: every session)
#   oddish run OUTDIR/swe-m2_software-engineering_openscad-gui-harvest -a oracle --n-trials 1 --artifact /out
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
out=$1/swe-m2_software-engineering_openscad-gui-harvest
rm -rf "$out"; mkdir -p "$out/solution" "$out/tests"
cp -a "$task/environment" "$out/environment"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
# Harvest only: a folder for the results, and the gold without its setgid bit (libdbus ignores the
# session bus address in setgid programs, so the gold could not report its widgets).
USER root
RUN mkdir -p /out && chown dev:dev /out && chmod 0711 /usr/local/bin/openscad
USER dev
DOCKER
cp "$task/tests/verifier/gui_driver.py" "$task/tests/verifier/a11y_dump.py" "$task/tests/verifier/nonet.py" \
   "$here/gui_sessions.py" "$here/safeio.py" "$task/tests/verifier/gui_grade.py" \
   "$task/tests/verifier/compare.py" "$out/solution/"
tar -cf "$out/solution/gen.tar" -C "$task/experiment/bundle" gen
echo "${2:-}" > "$out/solution/only.txt"
cat > "$out/solution/solve.sh" <<'SH'
#!/bin/bash
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
trap 'pkill -u "$(id -u)" -f "Xvfb|openscad|gui_driver|xclip" 2>/dev/null; true' EXIT
mkdir -p /tmp/src && tar -xf "$here/gen.tar" -C /tmp/src
openscad --version > /out/version.txt 2>&1; nproc >> /out/version.txt; uname -m >> /out/version.txt
python3 -c "import sys; sys.path.insert(0, '$here'); from gui_sessions import SESSIONS; only = open('$here/only.txt').read().split(',') if open('$here/only.txt').read().strip() else list(SESSIONS); print(' '.join(s for s in SESSIONS if s in [o.strip() for o in only] or s == '_baseline'))" > /out/sessions.txt
mkdir -p /out/gui
for r in 1 2; do
  i=0; pids=()
  for s in $(cat /out/sessions.txt); do
    i=$((i+1)); timeout 400 python3 "$here/gui_driver.py" $s /out/gui/r$r/$s --openscad /usr/local/bin/openscad --gen /tmp/src/gen --display :$((20+i % 8)) >> /out/gui/driver-r$r.log 2>&1 &
    pids+=($!)
    if [ $((i % 4)) = 0 ]; then wait "${pids[@]}"; pids=(); fi
  done
  [ ${#pids[@]} -gt 0 ] && wait "${pids[@]}"
done
python3 - "$here" > /out/summary.json <<'PY'
import json, os, sys, collections
sys.path.insert(0, sys.argv[1])
from gui_sessions import SESSIONS
from gui_grade import normalise_state, files_of, ini, preset_of
from compare import compare
r1, r2 = "/out/gui/r1", "/out/gui/r2"
def status(d): return open(f"{d}/status").read().split()[0] if os.path.exists(f"{d}/status") else "missing"
base = ini(f"{r1}/_baseline/OpenSCAD.conf")
summary = {"families": collections.Counter(), "sessions": {}}
played = open("/out/sessions.txt").read().split()
for s, spec in SESSIONS.items():
    if not spec["family"] or s not in played:
        continue
    a, b = f"{r1}/{s}", f"{r2}/{s}"
    cps, dropped = [], []
    sa, sb = files_of(a, "state"), files_of(b, "state")
    # the file the session opens, as the editor shows it before any edit
    start = [x for x in spec["argv"] if x.endswith(".scad")]
    start = open("/tmp/src/gen/models/" + os.path.basename(start[0]), "rb").read() if start else None
    editor_caps = {op[1] + ".txt" for op in spec["ops"] if op[0] == "editor"}
    for n in sorted(sa):
        ga = normalise_state(s, n, open(sa[n], "rb").read())
        if ga.strip() in (b"", b"<cleared>"):
            dropped.append(f"state:{n} (empty)"); continue
        if n in editor_caps and start is not None and ga.strip() == start.strip():
            dropped.append(f"state:{n} (unchanged file)"); continue
        if n not in sb:
            dropped.append(f"state:{n} (missing in r2)"); continue
        gb = normalise_state(s, n, open(sb[n], "rb").read())
        ok = compare(n, ga, gb)[0] if n.endswith(".png") else ga == gb
        (cps if ok else dropped).append(f"state:{n}" if ok else f"state:{n} (unstable)")
    fa, fb = files_of(a), files_of(b)
    for n in sorted(fa):
        same = n in fb and (open(fa[n], "rb").read() == open(fb[n], "rb").read() or n.endswith((".3mf", ".pdf", ".png")))
        (cps if same else dropped).append(f"file:{n}" if same else f"file:{n} (unstable)")
    if fa and sorted(fa) == sorted(fb):
        cps.append("files")
    ia, ib = ini(f"{a}/OpenSCAD.conf"), ini(f"{b}/OpenSCAD.conf")
    if status(a) == status(b) == "ok" and ia == ib and ia != {**base, **preset_of(s)}:
        cps.append("settings")
    json.dump(cps, open(f"{a}/checkpoints.json", "w"), indent=1)
    summary["families"][spec["family"]] += len(cps)
    summary["sessions"][s] = {"status": [status(a), status(b)], "kept": len(cps), "dropped": dropped}
print(json.dumps(summary, indent=1))
PY
tar -czf /out/gui.tgz -C /out gui && rm -rf /out/gui
ls -la /out; head -c 3000 /out/summary.json
SH
chmod +x "$out/solution/solve.sh"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/summary.json /out/version.txt /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"
echo "GUI harvest probe. Run it with the oracle agent; solution/solve.sh does everything." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_openscad-gui-harvest"
description = "Throwaway: records openscad-rebuild GUI sessions. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 14400
user = "dev"
network_mode = "no-network"

[environment]
build_timeout_sec = 10800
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

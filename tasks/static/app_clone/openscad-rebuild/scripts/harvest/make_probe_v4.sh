#!/bin/bash
# Dataset v4's harvest in one throwaway Harbor task (run with the oracle agent on Oddish):
#   - the GUI harvest of make_gui_probe.sh (every session twice, stable checkpoints), and before it
#   - the command-line cases in CASES.jsonl (record.py, twice each) and
#   - the gold's times on the performance models (perf.py --gold-only), with the machine idle.
#   scripts/harvest/make_probe_v4.sh OUTDIR CASES.jsonl DATA_BUNDLE.tar
#   oddish run OUTDIR/swe-m2_software-engineering_openscad-gui-harvest -a oracle --n-trials 1 --artifact /out
# DATA_BUNDLE.tar holds data/, examples/ and gen/ (as for make_probe.sh). Results in /out:
# rec.tgz (command line), gui.tgz (GUI, without screenshots), perf.json, summary.json.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
out=$(bash "$here/make_gui_probe.sh" "$1" | tail -1)
cp "$here/record.py" "$task/tests/verifier/perf.py" "$task/tests/verifier/perf_cases.py" "$out/solution/"
cp "$2" "$out/solution/cases.jsonl"; cp "$3" "$out/solution/data.tar"
python3 - "$out/solution/solve.sh" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
cli = '''mkdir -p /tmp/src4 && tar -xf "$here/data.tar" -C /tmp/src4
Xvfb :7 -screen 0 1280x1024x24 >/dev/null 2>&1 & export DISPLAY=:7; sleep 2
timeout 7200 python3 "$here/record.py" "$here/cases.jsonl" /out/rec --openscad /usr/local/bin/openscad \\
  --data /tmp/src4/data --extra-data /nonexistent --examples /tmp/src4/examples --gen /tmp/src4/gen \\
  --jobs "$(nproc)" > /out/record.log 2>&1
tar -czf /out/rec.tgz -C /out rec && rm -rf /out/rec
'''
anchor = "mkdir -p /out/gui\n"
assert anchor in s
s = s.replace(anchor, cli + anchor, 1)
perf = '''pkill -u "$(id -u)" -f "gui_driver|openscad" 2>/dev/null; sleep 5
PERF_GOLD_ROOT=/tmp/perf-gold timeout 3600 python3 "$here/perf.py" /usr/local/bin/openscad /bin/false /out/perf --gold-only \\
  > /out/perf.log 2>&1
cp /out/perf/perf.json /out/perf.json 2>/dev/null
'''
anchor = "tar -czf /out/gui.tgz -C /out gui"
assert anchor in s
s = s.replace(anchor, perf + 'find /out/gui -type d -name shots -prune -exec rm -rf {} +\n' + anchor, 1)
s = s.replace("timeout 400 python3", "timeout 600 python3")
open(p, "w").write(s)
PY
sed -i.bak -e 's/^timeout_sec = 14400/timeout_sec = 21600/' -e 's/openscad-gui-harvest"/openscad-harvest-v4"/' \
  -e 's/records openscad-rebuild GUI sessions/records openscad-rebuild dataset v4 (CLI, GUI, perf timings)/' "$out/task.toml"
rm -f "$out/task.toml.bak"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/summary.json ] && [ -s /out/rec.tgz ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/summary.json /out/version.txt /out/perf.json /out/perf.log /out/record.log /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"
echo "$out"

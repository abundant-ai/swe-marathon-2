#!/bin/bash
# Assembles a throwaway Harbor task that runs the feasibility probe on Oddish (amd64):
# gold build from scripts/gold/Dockerfile, the bundled ccx suite three times (1, 1, 4 threads),
# the lockdown probe, the cgx GUI probe and the run comparison. Results in /out.
#   scripts/feasibility/make_probe.sh OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_calculix-probe -a oracle --n-trials 1 --artifact /out
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
out=$1/swe-m2_software-engineering_calculix-probe
rm -rf "$out"; mkdir -p "$out/environment" "$out/solution" "$out/tests"
cp "$task/scripts/gold/Dockerfile" "$out/environment/Dockerfile"
printf "**/.git\n" > "$out/environment/.dockerignore"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
# Probe only: a folder for the results.
RUN mkdir -p /out
DOCKER
cp "$here/run_suite.sh" "$here/compare_runs.py" "$here/lockdown_probe.sh" "$here/gui_probe.sh" "$out/solution/"
cat > "$out/solution/solve.sh" <<'SH'
#!/bin/bash
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
trap 'pkill -f "Xvfb|cgx|xterm" 2>/dev/null; true' EXIT
{ ccx -v; uname -m; nproc; } > /out/version.txt 2>&1
bash "$here/run_suite.sh" /out/runs/A 1 900 > /out/runA.log 2>&1 &
bash "$here/run_suite.sh" /out/runs/B 1 900 > /out/runB.log 2>&1 &
bash "$here/run_suite.sh" /out/runs/C 4 900 > /out/runC.log 2>&1 &
wait
python3 "$here/compare_runs.py" /out/runs/A /out/runs/B /out/runs/C --json /out/summary.json > /out/compare.txt 2>&1
timeout 300 bash "$here/gui_probe.sh" /out/gui > /out/gui.log 2>&1
bash "$here/lockdown_probe.sh" > /out/lockdown.txt 2>&1
tar -czf /out/runs.tgz -C /out runs && rm -rf /out/runs
ls -la /out; cat /out/version.txt /out/compare.txt /out/lockdown.txt
SH
chmod +x "$out/solution/solve.sh"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/compare.txt /out/lockdown.txt /out/version.txt /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"
echo "Feasibility probe. Run it with the oracle agent; solution/solve.sh does everything." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_calculix-probe"
description = "Throwaway: CalculiX gold feasibility probe on amd64. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 7200
user = "root"
network_mode = "no-network"

[environment]
build_timeout_sec = 3600
cpus = 8
memory_mb = 16384
storage_mb = 20480
gpus = 0
workdir = "/out"
network_mode = "no-network"

[verifier]
timeout_sec = 600
network_mode = "no-network"
TOML
echo "$out"

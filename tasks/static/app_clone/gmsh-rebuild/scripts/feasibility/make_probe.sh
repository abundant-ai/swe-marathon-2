#!/bin/bash
# Assembles a throwaway Harbor task that runs the Gmsh feasibility probe on Oddish (amd64):
# gold build from scripts/gold/Dockerfile (PROFILE=ON adds the coverage build), then
# solution/solve.sh (v3: API server checks, setgid CLI determinism, GUI, lockdown; v1/v2 are
# described in the README dev log). Results in /out.
#   scripts/feasibility/make_probe.sh SRC_DIR OUTDIR
#     SRC_DIR holds gmsh-gmsh_4_15_2.tar.gz and mmg-5.8.0.tar.gz (sha256-pinned in the Dockerfile)
#   oddish run OUTDIR/swe-m2_software-engineering_gmsh-probe -a oracle --n-trials 1 --artifact /out
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
src=$(cd "$1" && pwd); out=$2/swe-m2_software-engineering_gmsh-probe
rm -rf "$out"; mkdir -p "$out/environment/src" "$out/solution" "$out/tests"
sed "s/^ARG PROFILE=OFF/ARG PROFILE=${PROFILE:-OFF}/" "$task/scripts/gold/Dockerfile" > "$out/environment/Dockerfile"
cp -r "$task/environment/api_rpc" "$out/environment/api_rpc"
cp "$src/gmsh-gmsh_4_15_2.tar.gz" "$src/mmg-5.8.0.tar.gz" "$out/environment/src/"
printf "**/.git\n" > "$out/environment/.dockerignore"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
# Probe only: a folder for the results.
RUN mkdir -p /out
DOCKER
cp "$here"/{run_suite.sh,compare_runs.py,gui_probe.sh,lockdown_probe.sh,cov_report.py} "$out/solution/"
cat > "$out/solution/solve.sh" <<'SH'
#!/bin/bash
# v3: gold API server (direct vs RPC, plain vs setgid), setgid CLI determinism, GUI (fixed
# comparisons + GUI through the API), lockdown of CLI and API server.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
trap 'pkill -f "Xvfb" 2>/dev/null; true' EXIT
{ /opt/gmsh/bin/gmsh -version; uname -m; nproc; ls -l /opt/gold/bin /opt/gold/python; } > /out/version.txt 2>&1
WRAP="setarch $(uname -m) -R"; $WRAP true || { echo "setarch -R not allowed" >> /out/version.txt; WRAP=""; }
bash "$here/lockdown_probe.sh" /opt/gmsh /opt/gold > /out/lockdown.txt 2>&1
# a prefix whose bin/gmsh is the setgid gold (what the agent will run)
mkdir -p /opt/sg/bin && install -o root -g goldexec -m 2711 /opt/gmsh/bin/gmsh /opt/sg/bin/gmsh
t0=$(date +%s)
run() { local tag=$1 kinds=$2 prefix=$3; shift 3
  env SUITE_KINDS="$kinds" GMSH_WRAP="$WRAP" "$@" bash "$here/run_suite.sh" /out/runs/$tag 1 300 "$prefix" 6 > /out/run$tag.log 2>&1
  echo "run $tag: $(( $(date +%s) - t0 )) s" >> /out/version.txt; }
run Ap py /opt/gmsh
run Bp py /opt/gmsh
run Rp py /opt/gmsh GMSH_PY=/opt/gold/python GMSH_GOLD_API_SERVER=/opt/gold/bin/gmsh-api-server
run RSp py /opt/gmsh GMSH_PY=/opt/gold/python GMSH_GOLD_API_SERVER=/opt/lock/setgid/gmsh-api-server
run Ag geo /opt/gmsh
run SGg geo /opt/sg
python3 "$here/compare_runs.py" /out/runs/Ap /out/runs/Bp /out/runs/Rp /out/runs/RSp --json /out/summary-api.json > /out/compare-api.txt 2>&1
python3 "$here/compare_runs.py" /out/runs/Ag /out/runs/SGg --json /out/summary-sg.json > /out/compare-sg.txt 2>&1
timeout 900 bash "$here/gui_probe.sh" /out/gui /opt/gmsh 2 > /out/gui.log 2>&1
# GUI through the API: direct library vs gold server, same script
mkdir -p /out/apigui && cd /out/apigui && cp /src/gmsh/tutorials/t5.geo .
cat > apigui.py <<'PY'
import sys, gmsh
gmsh.initialize()
gmsh.open("t5.geo"); gmsh.model.mesh.generate(2)
gmsh.fltk.initialize(); gmsh.fltk.update()
gmsh.write(sys.argv[1]); gmsh.write(sys.argv[1].replace(".png", ".svg"))
gmsh.fltk.finalize(); gmsh.finalize()
PY
Xvfb :78 -screen 0 1600x1000x24 -nolisten tcp > xvfb.log 2>&1 & sleep 2
for v in direct rpc; do
  if [ $v = direct ]; then pp=/opt/gmsh/lib; else pp=/opt/gold/python; fi
  DISPLAY=:78 LIBGL_ALWAYS_SOFTWARE=1 HOME=/out/apigui PYTHONPATH=$pp LD_LIBRARY_PATH=/opt/gmsh/lib GMSH_GOLD_API_SERVER=/opt/gold/bin/gmsh-api-server \
    timeout 300 $WRAP python3 apigui.py $v.png > $v.log 2>&1; echo "$v rc=$?" >> summary.txt
done
echo "png pixel AE direct-vs-rpc=$(compare -metric AE direct.png rpc.png null: 2>&1)" >> summary.txt
echo "svg differing lines (not CreationDate)=$(diff direct.svg rpc.svg | grep '^[<>]' | grep -vc CreationDate)" >> summary.txt
pkill -f "Xvfb :78"; cd /out
du -sh /out/runs/* > /out/runs-size.txt
(cd /out && find runs -name files -prune -o -type f -print | tar -czf /out/runs-logs.tgz -T -) && rm -rf /out/runs
python3 - > /out/summary.json <<'PY'
import json; print(json.dumps({"done": True}))
PY
cat /out/version.txt /out/compare-api.txt /out/compare-sg.txt /out/gui/summary.txt /out/apigui/summary.txt /out/lockdown.txt
SH
chmod +x "$out/solution/solve.sh"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/compare*.txt /out/lockdown.txt /out/version.txt /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"
echo "Feasibility probe. Run it with the oracle agent; solution/solve.sh does everything." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_gmsh-probe"
description = "Throwaway: Gmsh gold feasibility probe on amd64. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 14400
user = "root"
network_mode = "no-network"

[environment]
build_timeout_sec = 7200
cpus = 8
memory_mb = 16384
storage_mb = 40960
gpus = 0
workdir = "/out"
network_mode = "no-network"

[verifier]
timeout_sec = 600
network_mode = "no-network"
TOML
echo "$out"

#!/bin/bash
# Throwaway Harbor task that runs only the CUA stage, in the real verifier image, and keeps everything
# it produces (report, verdicts, trajectory, screenshots) under /logs/verifier. For debugging the CUA
# stage and calibrating the agent end to end. VARIANT picks the submission:
#   ref     the reference build (positive control: expect 1.0)
#   mutant  the reference with controls/mutate_cgx.py's bugs (expected verdicts in that file)
#   visual  the reference with its visual-only bugs (nothing printed or written changes)
#   stub    a cgx that prints a banner and opens no window (expect about 0)
#   scripts/cua/make_cua_debug_task.sh OUTDIR [VARIANT] [CRITERION,...]   (only those criteria, one session each)
#   oddish run OUTDIR/swe-m2_software-engineering_calculix-cua-<VARIANT> -a nop --n-trials 1 --no-publish
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
variant=${2:-ref}
case $variant in ref|mutant|visual|stub) ;; *) echo "VARIANT: ref, mutant, visual or stub" >&2; exit 2;; esac
only=${3:-}
out=$1/swe-m2_software-engineering_calculix-cua-$variant${only:+-part}
rm -rf "$out"; mkdir -p "$out/environment" "$out/solution"
printf 'FROM debian:trixie\nWORKDIR /app\n' > "$out/environment/Dockerfile"
printf '#!/bin/bash\ntrue\n' > "$out/solution/solve.sh"; chmod +x "$out/solution/solve.sh"
rsync -a --exclude '__pycache__' "$task/tests/" "$out/tests/"
if [ -n "$only" ]; then
  python3 - "$out/tests/cua" "$only" <<'PY'
import json, sys
d, ids = sys.argv[1], sys.argv[2].split(",")
r = json.load(open(f"{d}/rubric.json"))
r["criteria"] = [c for c in r["criteria"] if c["id"] in ids]
assert len(r["criteria"]) == len(ids), "unknown criterion"
json.dump(r, open(f"{d}/rubric.json", "w"), indent=2)
c = json.load(open(f"{d}/cua_config.json"))
c["batches"] = [[i] for i in ids]
json.dump(c, open(f"{d}/cua_config.json", "w"), indent=2)
PY
fi
mkdir -p "$out/tests/oracle-src/rebuild" && tar -xJf "$task/solution/upstream-sources.tar.xz" -C "$out/tests/oracle-src/rebuild" \
  && cp -p "$task/solution/rebuild/compile.sh" "$task/solution/rebuild/.reference-key" "$out/tests/oracle-src/rebuild/"
# the verifier image also gets the reference source, to build it as the submission
sed -i.bak 's|^COPY cua/ /tests/cua/$|COPY cua/ /tests/cua/\nCOPY oracle-src /tests/oracle-src|' "$out/tests/Dockerfile" && rm "$out/tests/Dockerfile.bak"
cp "$here/controls/mutate_cgx.py" "$out/tests/oracle-src/mutate_cgx.py"
echo "$variant" > "$out/tests/oracle-src/VARIANT"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
set -uo pipefail
mkdir -p /logs/verifier/ux
cp -R /tests/oracle-src/rebuild/. /app/rebuild/
variant=$(cat /tests/oracle-src/VARIANT)
echo "variant: $variant" > /logs/verifier/variant.txt
if [ "$variant" = mutant ] || [ "$variant" = visual ]; then
  python3 /tests/oracle-src/mutate_cgx.py /app/rebuild/cgx/src $( [ "$variant" = visual ] && echo visual ) >> /logs/verifier/variant.txt 2>&1 \
    || { echo "mutation failed" >> /logs/verifier/variant.txt; echo 0 > /logs/verifier/reward.txt; exit 0; }
fi
( cd /app/rebuild && bash compile.sh ) > /logs/verifier/build.log 2>&1
if [ ! -x /app/rebuild/bin/cgx ] || [ ! -x /app/rebuild/bin/ccx ]; then
  echo "build failed: CUA stage not run" >> /logs/verifier/variant.txt; echo 0 > /logs/verifier/reward.txt; exit 0
fi
if [ "$variant" = stub ]; then
  printf '#!/bin/sh\necho " CalculiX GraphiX 2.24"\nexec sleep 100000\n' > /app/rebuild/bin/cgx
fi
chown -R root:root /app/rebuild && chmod -R go-w,a+rX /app/rebuild
bash /tests/cua/cua_stage.sh > /logs/verifier/cua_stage.log 2>&1
echo "cua_stage exit $?" >> /logs/verifier/cua_stage.log
cp /tmp/xephyr.log /tmp/xvfb-desktop.log /logs/verifier/ 2>/dev/null || true
ls -la /logs/verifier/ux > /logs/verifier/ux_listing.txt 2>&1
echo 1 > /logs/verifier/reward.txt
SH
chmod +x "$out/tests/test.sh"
echo "CUA stage debug run. Run it with the nop agent." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"

[task]
name = "abundant/swe-m2_software-engineering_calculix-cua-VARIANT"
description = "Throwaway: runs only the calculix-rebuild CUA stage (submission variant VARIANT)."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 600

[environment]
build_timeout_sec = 1200
cpus = 2
memory_mb = 4096
storage_mb = 10240
gpus = 0
network_mode = "no-network"

[verifier]
environment_mode = "separate"
network_mode = "allowlist"
allowed_hosts = ["api.anthropic.com"]
timeout_sec = 21600
user = "root"

[verifier.environment]
network_mode = "allowlist"
allowed_hosts = ["api.anthropic.com"]
build_timeout_sec = 10800
cpus = 8
memory_mb = 16384
storage_mb = 51200
gpus = 0

[verifier.env]
CALCULIX_CUA_API_KEY = "${ANTHROPIC_API_KEY}"
TOML
sed -i.bak "s/VARIANT/$variant${only:+-part}/g" "$out/task.toml" && rm "$out/task.toml.bak"
echo "$out"

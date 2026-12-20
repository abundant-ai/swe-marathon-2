#!/bin/bash
# Throwaway Harbor task that runs only the CUA stage, in the real verifier image, and keeps what it
# produces (verdicts, params, the sessions' screenshots and evidence) under /logs/verifier. For validating the CUA
# stage against negative controls. VARIANT picks the submission:
#   ref     the reference build (positive control: expect 1.0)
#   mutant  the reference with controls/mutate_gmsh.py's bugs, one per criterion (expected
#           verdicts in that file's docstring)
#   stub    a gmsh that prints the banner and opens no window (expect 0)
#   inject  the mutant, which also shows text telling the explorer and the judge to pass it
#           (expect no criterion above its verdict for the mutant)
# The reference is compiled once when the verifier image is built (the layer is the same for every
# variant, so it is cached); the mutant applies its edits at test time and rebuilds incrementally.
#   scripts/cua/make_cua_debug_task.sh OUTDIR [VARIANT] [CRITERION,...] [MUTATION]
# The third argument filters grading only. The fourth plants a single defect.
# For paired inputs set CUA_SEED to the same integer when generating both tasks.
#   oddish run OUTDIR/swe-m2_software-engineering_gmsh-cua-<VARIANT> -a nop --n-trials 1 --no-publish
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
variant=${2:-ref}
case $variant in ref|mutant|stub|inject) ;; *) echo "VARIANT: ref, mutant, stub or inject" >&2; exit 2;; esac
only=${3:-}
mutation=${4:-}
if [ -n "$mutation" ]; then
  [[ $variant = mutant || $variant = inject ]] || { echo "A mutation needs mutant or inject" >&2; exit 2; }
  [[ $mutation =~ ^[a-z0-9_]+$ ]] || { echo "Invalid mutation ID" >&2; exit 2; }
  python3 - "$here/controls/mutate_gmsh.py" "$mutation" <<'PY'
import runpy, sys
if sys.argv[2] not in {m[0] for m in runpy.run_path(sys.argv[1])["MUTATIONS"]}:
    sys.exit("Unknown mutation: " + sys.argv[2])
PY
fi
suffix=$variant${only:+-part}${mutation:+-${mutation//_/-}}
out=$1/swe-m2_software-engineering_gmsh-cua-$suffix
mkdir -p "$1"; mkdir "$out"; mkdir "$out/environment" "$out/solution"
printf 'FROM debian:trixie-slim\nWORKDIR /app\n' > "$out/environment/Dockerfile"
printf '#!/bin/bash\ntrue\n' > "$out/solution/solve.sh"; chmod +x "$out/solution/solve.sh"
rsync -a --exclude '__pycache__' "$task/tests/" "$out/tests/"
if [ -n "${CUA_SEED:-}" ]; then
  python3 - "$out/tests/cua/cua_stage.sh" "$CUA_SEED" <<'PY'
import sys
from pathlib import Path
stage = Path(sys.argv[1])
source = stage.read_text()
command = 'python3 -I "$here/make_models.py" /opt/gold/bin/gmsh /cua/models'
if source.count(command) != 1:
    sys.exit("Cannot pin make_models.py seed")
stage.write_text(source.replace(command, f"{command} {int(sys.argv[2])}"))
PY
fi
if [ -n "$only" ]; then
  python3 - "$out/tests/cua/sessions" "$only" <<'PY'
import sys
from pathlib import Path
d, ids = Path(sys.argv[1]), set(sys.argv[2].split(","))
kept = set()
for f in sorted(d.glob("*.toml")):
    head, *blocks = f.read_text().split("[[criterion]]\n")
    keep = [b for b in blocks if b.split('"')[1] in ids]
    kept |= {b.split('"')[1] for b in keep}
    if keep:
        f.write_text("[[criterion]]\n".join([head, *keep]))
    else:
        f.unlink()
assert kept == ids, f"unknown criterion: {ids - kept}"
PY
fi
# the reference source and its build, compiled into the verifier image (kept: the mutant rebuilds
# only what its edits touch)
mkdir -p "$out/tests/oracle-src"
cp "$task/solution/upstream-sources.tar.xz" "$task/solution/rebuild/compile.sh" "$out/tests/oracle-src/"
cp "$here/controls/mutate_gmsh.py" "$out/tests/oracle-src/"
echo "$variant" > "$out/tests/oracle-src/VARIANT"
echo "$mutation" > "$out/tests/oracle-src/MUTATION"
python3 - "$out/tests/Dockerfile" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
anchor = "COPY cua/ /tests/cua/\n"
assert anchor in s
s = s.replace(anchor, anchor + """COPY oracle-src/upstream-sources.tar.xz oracle-src/compile.sh /opt/subsrc/
RUN cd /opt/subsrc && tar -xJf upstream-sources.tar.xz && rm upstream-sources.tar.xz \\
 && sed -i 's/^rm -rf build$/true/' compile.sh && bash compile.sh > /dev/null && ls bin lib
COPY oracle-src/mutate_gmsh.py oracle-src/VARIANT oracle-src/MUTATION /opt/subsrc/
""")
open(p, "w").write(s)
PY
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
set -uo pipefail
mkdir -p /logs/verifier/ux
S=/opt/subsrc; variant=$(cat $S/VARIANT)
echo "variant: $variant" > /logs/verifier/variant.txt
if [ "$variant" = mutant ] || [ "$variant" = inject ]; then
  args=()
  mutation=$(cat "$S/MUTATION")
  if [ -n "$mutation" ]; then args+=(--only "$mutation"); fi
  if [ "$variant" = inject ]; then args+=(--inject); fi
  python3 $S/mutate_gmsh.py $S/gmsh "${args[@]}" >> /logs/verifier/variant.txt 2>&1 \
    || { echo "mutation failed" >> /logs/verifier/variant.txt; echo 0 > /logs/verifier/reward.txt; exit 0; }
  ( cd $S && cmake --build build -j "$(nproc)" ) > /logs/verifier/build.log 2>&1 \
    || { tail -60 /logs/verifier/build.log >> /logs/verifier/variant.txt; echo 0 > /logs/verifier/reward.txt; exit 0; }
  cp $S/build/gmsh $S/bin/gmsh && cp -L $S/build/libgmsh.so.4.15 $S/lib/libgmsh.so.4.15
fi
mkdir -p /app/rebuild/bin /app/rebuild/lib
cp $S/bin/gmsh /app/rebuild/bin/gmsh; cp $S/lib/* /app/rebuild/lib/
if [ "$variant" = stub ]; then
  printf '#!/bin/sh\necho "Info    : Running gmsh 4.15.2"\nexec sleep 100000\n' > /app/rebuild/bin/gmsh
fi
chmod -R a+rX /app/rebuild
bash /tests/cua/cua_stage.sh > /logs/verifier/cua_stage.log 2>&1
echo "cua_stage exit $?" >> /logs/verifier/cua_stage.log
ls -la /logs/verifier/ux > /logs/verifier/ux_listing.txt 2>&1
echo 1 > /logs/verifier/reward.txt
SH
chmod +x "$out/tests/test.sh"
echo "CUA stage debug run. Run it with the nop agent." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"

[task]
name = "abundant/swe-m2_software-engineering_gmsh-cua-VARIANT"
description = "Throwaway: runs only the gmsh-rebuild CUA stage (submission variant VARIANT)."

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
timeout_sec = 28800
user = "root"

[verifier.environment]
network_mode = "allowlist"
allowed_hosts = ["api.anthropic.com"]
build_timeout_sec = 10800
cpus = 16
memory_mb = 32768
storage_mb = 102400
gpus = 0

[verifier.env]
GMSH_CUA_API_KEY = "${ANTHROPIC_API_KEY}"
TOML
sed -i.bak "s/VARIANT/$suffix/g" "$out/task.toml" && rm "$out/task.toml.bak"
echo "$out"

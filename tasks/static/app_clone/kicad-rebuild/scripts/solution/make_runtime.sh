#!/bin/bash
# Assembles a throwaway Harbor task that packs the parts of the installed KiCad the agent's user
# cannot read (kicad-cli, its .kiface plug-ins, KiCad's own shared libraries and its plug-in
# folder) from the agent's image into /out/kicad-bin.tar.xz, for the reference solution, which
# runs as that user. Run it with the oracle agent only:
#   scripts/solution/make_runtime.sh OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_kicad-runtime -a oracle --n-trials 1 --artifact /out
# then copy kicad-bin.tar.xz to experiment/solution/; scripts/package.sh puts it in solution/.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
out=$1/swe-m2_software-engineering_kicad-runtime
rm -rf "$out"; mkdir -p "$out/solution" "$out/tests"
cp -a "$task/environment" "$out/environment"
cat > "$out/instruction.md" <<'MD'
Throwaway packing task; run with the oracle agent only.
MD
cat > "$out/solution/solve.sh" <<'SOLVE'
#!/bin/bash
set -euo pipefail
mkdir -p /out
cd /
tar -cJf /out/kicad-bin.tar.xz usr/bin/kicad-cli usr/bin/_*.kiface \
    usr/lib/x86_64-linux-gnu/libkicommon.so* usr/lib/x86_64-linux-gnu/libkigal.so* \
    usr/lib/x86_64-linux-gnu/libkiapi.so* usr/lib/x86_64-linux-gnu/libkicad_3dsg.so* \
    usr/lib/x86_64-linux-gnu/kicad
sha256sum /out/kicad-bin.tar.xz > /out/kicad-bin.tar.xz.sha256
ls -la /out
SOLVE
cat > "$out/tests/test.sh" <<'TEST'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/kicad-bin.tar.xz ]; then echo 1 > /logs/verifier/reward.txt; else echo 0 > /logs/verifier/reward.txt; fi
TEST
chmod +x "$out/solution/solve.sh" "$out/tests/test.sh"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"

[task]
name = "abundant/swe-m2_software-engineering_kicad-runtime"
description = "Throwaway: packs the locked KiCad binaries for the kicad-rebuild reference solution."
authors = [{ name = "Adnan El Assadi", email = "adnanelassadi@cmail.carleton.ca" }]

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 1800
user = "root"

[environment]
network_mode = "no-network"
build_timeout_sec = 3600
cpus = 4
memory_mb = 8192
storage_mb = 40960
workdir = "/app"

[verifier]
timeout_sec = 600
TOML
echo "$out"

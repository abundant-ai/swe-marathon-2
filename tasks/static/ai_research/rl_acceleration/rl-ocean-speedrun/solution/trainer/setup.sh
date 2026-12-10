#!/usr/bin/env bash
# Prepare the trainer once (solve time): patch PufferLib's sources and collect the CUDA libraries
# its build links against, with the unversioned names the pip CUDA packages lack.
set -euo pipefail
HERE=$(dirname "$(readlink -f "$0")")
cd "$HERE"
rm -rf puf culib
cp -r vendor/pufferlib puf
python3 patch_rng.py puf/src/pufferl.cu
python3 patch_vclip.py puf/src/algo.cu
python3 patch_record.py puf/src/pufferl.cu
NV=$(python3 -c 'import nvidia, os; print(os.path.dirname(nvidia.__path__[0]) + "/nvidia")' 2>/dev/null || true)
[ -d "$NV" ] || NV=$(ls -d /opt/venv/lib/python3*/site-packages/nvidia | head -1)
C=$(ls -d "$NV"/cu1* | tail -1)
mkdir culib
for f in "$C"/lib/*.so.* "$NV"/nccl/lib/libnccl.so.*; do
  b=$(basename "$f"); ln -sf "$f" "culib/$b"; ln -sf "$f" "culib/${b%%.so*}.so"
done
gcc -shared -fPIC -I"$C/include" nvmlstub.c -o culib/libnvidia-ml.so
printf 'NV=%s\nC=%s\n' "$NV" "$C" > paths.sh
echo "trainer ready: $C"

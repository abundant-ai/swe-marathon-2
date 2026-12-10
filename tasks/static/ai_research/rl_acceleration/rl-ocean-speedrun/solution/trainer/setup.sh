#!/usr/bin/env bash
# Prepare the trainer once (solve time): patch PufferLib's sources, build a link-time stand-in for
# the driver's NVML library, and note where the pip CUDA packages are.
set -euo pipefail
HERE=$(dirname "$(readlink -f "$0")")
cd "$HERE"
rm -rf puf stub
cp -r vendor/pufferlib puf
python3 patch_rng.py puf/src/pufferl.cu
python3 patch_vclip.py puf/src/algo.cu
python3 patch_record.py puf/src/pufferl.cu
NV=$(ls -d /opt/venv/lib/python3*/site-packages/nvidia | head -1)
C=$(ls -d "$NV"/cu1* | tail -1)
mkdir stub
gcc -shared -fPIC -Wl,-soname,libnvidia-ml.so.1 -I"$C/include" nvmlstub.c -o stub/libnvidia-ml.so
printf 'NV=%s\nC=%s\n' "$NV" "$C" > paths.sh
echo "trainer ready: $C"

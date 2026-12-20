#!/bin/bash
# Run OpenSCAD's ctest suite with argv_logger.sh mounted over /bc/openscad.
set -u
apt-get update -qq >/dev/null && apt-get install -y -qq xvfb >/dev/null 2>&1
: > /out/invocations.jsonl
Xvfb :7 -screen 0 1280x1024x24 >/dev/null 2>&1 & export DISPLAY=:7; sleep 2
cd /bc && timeout 2700 ctest -j8 --timeout 120 > /out/extract-ctest.log 2>&1
tail -3 /out/extract-ctest.log; wc -l /out/invocations.jsonl

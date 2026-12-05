#!/bin/bash
# usage: run.sh [cases.jsonl] -- records + coverage merged with the base trace
H=$(cd "$(dirname "$0")/../.." && pwd); G=$H/features/dynamics
SHARED=${SHARED:?set SHARED to the folder holding docs/ and shared/ (manuals and the base coverage trace)}
CASES=${1:-cases.jsonl}
docker run --rm --cpus 1 --memory 1g -v $H:/h:ro -v $G:/g -v $SHARED/shared:/shared:ro \
  calculix-gold:2.24-cov bash -c "
    SRC=/src/CalculiX/ccx_2.24/src
    python3 /h/record.py /g/$CASES /g /tmp/rec --jobs 1 --timeout 120 $DISCARD
    cp /tmp/rec/records.jsonl /g/records.jsonl
    if [ -z \"$DISCARD\" ]; then rm -rf /g/out; mkdir -p /g/out; for d in /tmp/rec/*/r1; do c=\$(basename \$(dirname \$d)); cp \$d/stdout /g/out/\$c.stdout; cp \$d/*.dat /g/out/ 2>/dev/null; done; fi
    gcovr -r \$SRC \$SRC --json /tmp/mine.json 2>/dev/null; cp /tmp/mine.json /g/mine_trace.json
    gcovr --add-tracefile /shared/base_ccx_trace.json --add-tracefile /tmp/mine.json \
          --json-summary /g/cov_merged_summary.json --print-summary 2>/dev/null | grep lines"

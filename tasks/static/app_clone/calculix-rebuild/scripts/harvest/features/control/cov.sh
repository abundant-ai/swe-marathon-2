#!/bin/bash
# cov.sh: record all control cases on the coverage gold, merge with the base trace
SHARED=${SHARED:?set SHARED to the folder holding docs/ and shared/ (manuals and the base coverage trace)}
T=$(cd "$(dirname "$0")/../../../.." && pwd)
H=$T/scripts/harvest; G=$H/features/control
docker run --rm --cpus 1 --memory 1g -v $H:/h:ro -v $G:/g -v $SHARED/shared:/shared:ro \
  calculix-gold:2.24-cov bash -c '
    SRC=/src/CalculiX/ccx_2.24/src
    python3 /h/record.py /g/cases.jsonl /g /tmp/rec --jobs 1 --timeout 120 --discard > /dev/null
    cp /tmp/rec/records.jsonl /g/records.jsonl
    gcovr -r $SRC $SRC --json /tmp/mine.json 2>/dev/null
    cp /tmp/mine.json /g/mine_trace.json
    gcovr --add-tracefile /shared/base_ccx_trace.json --add-tracefile /tmp/mine.json \
          --json-summary /g/cov_merged_summary.json --print-summary 2>/dev/null | grep lines'

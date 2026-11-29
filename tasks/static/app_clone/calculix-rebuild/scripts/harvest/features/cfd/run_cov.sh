#!/bin/bash
# run_cov.sh: record all cases twice on the coverage gold and merge coverage with the base trace
T=$(cd "$(dirname "$0")/../../../.." && pwd)
SHARED=${SHARED:?set SHARED to the folder holding docs/ and shared/ (manuals and the base coverage trace)}
H=$T/scripts/harvest; G=$H/features/cfd
cat $G/cases_gen.jsonl $G/cases_ft.jsonl 2>/dev/null > $G/cases.jsonl
docker run --rm --cpus 1 --memory 1g -v $H:/h:ro -v $G:/g -v $SHARED/shared:/shared:ro \
  calculix-gold:2.24-cov bash -c '
    SRC=/src/CalculiX/ccx_2.24/src
    python3 /h/record.py /g/cases.jsonl /g /tmp/rec --jobs 1 --timeout 120 --discard
    cp /tmp/rec/records.jsonl /g/records.jsonl
    gcovr -r $SRC $SRC --json /tmp/mine.json 2>/dev/null
    cp /tmp/mine.json /g/.mine_trace.json
    gcovr --add-tracefile /shared/base_ccx_trace.json --add-tracefile /tmp/mine.json \
          --json-summary /g/cov_merged_summary.json --print-summary 2>/dev/null | grep lines'

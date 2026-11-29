#!/bin/bash
# record all cases twice on the coverage build and merge coverage with the base tracefile
#   (run inside calculix-gold:2.24-cov with /h harvest scripts, /g this folder, /shared base traces)
SRC=/src/CalculiX/ccx_2.24/src
python3 /h/record.py /g/cases.jsonl /g /tmp/rec --jobs 1 --timeout 120 --discard | tail -3
cp /tmp/rec/records.jsonl /g/records.jsonl
gcovr -r $SRC $SRC --json /tmp/mine.json 2>/dev/null
cp /tmp/mine.json /g/cov_mine_trace.json
gcovr --add-tracefile /shared/base_ccx_trace.json --add-tracefile /tmp/mine.json \
      --json-summary /g/cov_merged_summary.json --print-summary 2>/dev/null | grep lines

#!/bin/bash
# run_cov.sh SHARED_DIR: record all cases (twice each) on the gcov gold build and merge coverage
G=$(cd "$(dirname "$0")" && pwd); H=$(cd $G/../.. && pwd); SHARED=$1
docker run --rm -e KEEP_TRACE --cpus 1 --memory 1g -v $H:/h:ro -v $G:/g -v $SHARED/shared:/shared:ro \
  calculix-gold:2.24-cov bash -c '
    SRC=/src/CalculiX/ccx_2.24/src
    python3 /h/record.py /g/cases.jsonl /g /tmp/rec --jobs 1 --timeout 120 --discard
    cp /tmp/rec/records.jsonl /g/records.jsonl
    gcovr -r $SRC $SRC --json /tmp/mine.json 2>/dev/null
    [ -n "$KEEP_TRACE" ] && cp /tmp/mine.json /g/cov_mine.json
    gcovr --add-tracefile /shared/base_ccx_trace.json --add-tracefile /tmp/mine.json \
          --json-summary /g/cov_merged_summary.json --print-summary 2>/dev/null | grep lines'

#!/bin/bash
# look.sh [id-regex]: record matching cases once on the gold (no coverage) into $OUT for inspection
G=$(cd $(dirname $0); pwd); H=$(cd $G/../..; pwd); OUT=${OUT:-/tmp/cgxam_look}
mkdir -p $OUT; grep -E "\"id\": \"(${1:-.*})\"" $G/cases.jsonl > $OUT/sel.jsonl
docker run --rm --cpus 1 --memory 1g -v $H:/h:ro -v $G:/g:ro -v $OUT:/o calculix-gold:2.24 bash -c \
  'python3 /h/record.py /o/sel.jsonl /g /o/rec --jobs 1 --timeout 60'

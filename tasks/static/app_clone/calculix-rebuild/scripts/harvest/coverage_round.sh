#!/usr/bin/env bash
# One coverage round in the PROFILE=ON image: suite (self-contained cases), generated decks,
# mutated decks and option sweeps, each recorded twice (outputs discarded), then gcovr per set
# cumulatively; the final full tracefile (cov_ccx_trace.json) can be merged with later rounds.
#   coverage_round.sh <harvest_scripts_dir> <trace_dir> <gen_dir> <out_dir>
set -uo pipefail
H=$1; TRACE=$2; GEN=$3; OUT=$4; mkdir -p "$OUT"
TEST=/src/CalculiX/ccx_2.24/test; SRC=/src/CalculiX/ccx_2.24/src
cov() { gcovr -j 8 -r $SRC $SRC --json-summary "$OUT/cov_$1.json" --print-summary 2>/dev/null | grep -E "lines" | sed "s/^/$1: /"; }
python3 "$H/suite_cases.py" "$TRACE" "$TEST" "$OUT/suite.jsonl"
python3 "$H/record.py" "$OUT/suite.jsonl" "$TEST" /tmp/rec_suite --jobs 8 --timeout 900 --discard | sed 's/^/suite rec: /'
cp /tmp/rec_suite/records.jsonl "$OUT/rec_suite.jsonl"; cov suite
python3 "$H/record.py" "$GEN/cases.jsonl" "$GEN" /tmp/rec_gen --jobs 8 --timeout 600 --discard | sed 's/^/gen rec: /'
cp /tmp/rec_gen/records.jsonl "$OUT/rec_gen.jsonl"; cov suite_gen
python3 "$H/mutate_cases.py" "$OUT/suite.jsonl" "$TEST" /tmp/mut
python3 "$H/record.py" /tmp/mut/cases.jsonl /tmp/mut /tmp/rec_mut --jobs 10 --timeout 120 --discard | sed 's/^/mut rec: /'
cp /tmp/rec_mut/records.jsonl "$OUT/rec_mut.jsonl"; cov suite_gen_mut
python3 "$H/option_cases.py" "$OUT/suite.jsonl" "$TEST" /tmp/opt
python3 "$H/record.py" /tmp/opt/cases.jsonl /tmp/opt /tmp/rec_opt --jobs 10 --timeout 120 --discard | sed 's/^/opt rec: /'
cp /tmp/rec_opt/records.jsonl "$OUT/rec_opt.jsonl"; cov suite_gen_mut_opt
gcovr -j 8 -r $SRC $SRC --json "$OUT/cov_ccx_trace.json" 2>/dev/null

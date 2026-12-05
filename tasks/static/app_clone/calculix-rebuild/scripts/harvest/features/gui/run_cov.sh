#!/usr/bin/env bash
# run inside calculix-gold:2.24-cov with /h (harvest, ro), /g (this folder), /shared (ro):
# sessions twice each, stability check over runs/, coverage of this container's runs written to
# cov_gui_trace_<tag>.json and merged (all such traces) with the base cgx trace.
#   run_cov.sh [session,session,...|all] [tag]
set -u
SRC=/src/CalculiX/cgx_2.24/src
OUT=/g/runs; mkdir -p $OUT
python3 /g/sessions_extra.py ${1:-all} $OUT --runs 2 --display :41 >> $OUT/run.log 2>&1
python3 /h/gui_stability.py $OUT > $OUT/stability.txt 2>&1
cd $SRC && gcovr -r $SRC $SRC --json /g/cov_gui_trace_${2:-1}.json 2>/dev/null
args=""; for t in /g/cov_gui_trace_*.json; do args="$args --add-tracefile $t"; done
gcovr --add-tracefile /shared/base_cgx_trace.json $args \
      --json-summary /g/cov_merged_summary.json --print-summary 2>/dev/null | grep -i lines

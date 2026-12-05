#!/bin/bash
# quick check: run each listed deck once (gold, no coverage), print rc, time and key messages
#   quick.sh <deck_dir> <work_dir> id...
D=$1; W=$2; shift 2
for id in "$@"; do
  rm -rf $W/$id; mkdir -p $W/$id; cp $D/$id.inp $W/$id/; cd $W/$id
  s=$(date +%s); timeout 300 ccx -i $id > stdout 2>&1; rc=$?; e=$(date +%s)
  printf "%-36s rc=%s t=%s inc=%s %s\n" $id $rc $((e-s)) "$(grep -c 'increment .* attempt' stdout)" "$(grep -E '\*ERROR|\*WARNING|divergence|Job finished' stdout | grep -v 'reading \*STATIC' | sort | uniq -c | head -5 | tr -s ' ' | tr '\n' '|' | cut -c1-220)"
done

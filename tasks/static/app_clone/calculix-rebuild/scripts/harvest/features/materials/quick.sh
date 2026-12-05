#!/bin/bash
# quick.sh [pattern] [outdir]: run matching decks once on the gold ccx (no coverage);
# prints rc, wall time and the first distinct error/warning lines; keeps outputs in outdir.
G=$(cd "$(dirname "$0")" && pwd)
O=${2:-/tmp/matquick}; mkdir -p $O
docker run --rm --cpus 1 --memory 1g -v $G:/g -v $O:/o calculix-gold:2.24 bash -c '
for f in /g/decks/f_mat_*'"${1:-}"'*.inp; do
  id=$(basename $f .inp); rm -rf /o/$id; mkdir -p /o/$id; cp $f /o/$id/; cd /o/$id
  s=$(date +%s%N); OMP_NUM_THREADS=1 timeout 120 ccx -i $id > out.txt 2>&1; rc=$?; e=$(date +%s%N)
  printf "%-48s rc=%-3s %6dms  %s\n" $id $rc $(( (e-s)/1000000 )) "$(grep -E "ERROR|too many|nonexist|egative" out.txt | sort -u | head -2 | tr "\n" "|" | cut -c1-160)"
done'

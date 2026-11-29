#!/bin/bash
# try.sh <deck names...>: run decks once on the gold (no coverage), print tail + timing
G=$(cd "$(dirname "$0")" && pwd)
docker run --rm --cpus 1 --memory 1g -v $G:/g:ro calculix-gold:2.24 bash -c '
for j in '"$*"'; do mkdir -p /tmp/$j; cd /tmp/$j; cp /g/decks/$j.inp .
 s=$(date +%s%N); OMP_NUM_THREADS=1 timeout 120 ccx -i $j > out 2>&1; rc=$?; e=$(date +%s%N)
 echo "=== $j rc=$rc t=$(( (e-s)/1000000 ))ms frd=$(stat -c %s $j.frd 2>/dev/null) dat=$(stat -c %s $j.dat 2>/dev/null)"
 grep -i -E "error|warning" out | sort | uniq -c | head -8; grep -E "^ *(iteration|dtimef)" out | tail -1
 [ -n "$V" ] && tail -n 15 out
done'

#!/bin/bash
# quick look: run1.sh <fbl> [inputs...]  (runs in a temp dir in the gold image, prints stdout and file list)
G=$(cd $(dirname $0); pwd); f=$1; shift
docker run --rm --cpus 1 --memory 1g -v $G:/g:ro calculix-gold:2.24 bash -c "cd \$(mktemp -d); for i in $f $*; do cp /g/\$i .; done; ${PRE:-true}; timeout 20 stdbuf -oL cgx -bg $f; echo rc=\$?; ls; ${POST:-true}"

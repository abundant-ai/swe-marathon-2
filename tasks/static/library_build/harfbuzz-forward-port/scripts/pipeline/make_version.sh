#!/bin/sh
# make_version BASE_TREE OUT_TREE
#
# A delivered tree whose version is not 14.3.0 in one place only: NEWS's newest "Overview of changes leading to"
# heading says 14.3.1. The build never reads NEWS, so the tree builds and runs as the base tree does, and only the
# version factor moves the reward.
# BASE_TREE is the reference tree. Expected: reward.txt exactly 0.9 times the reference's (0.9 on the c4 cases), with
# D, h_dual and h_broad as for the reference; metrics.json has version_factor 0.9, built true, refused [], and the note
# "the tree's version is not 14.3.0 (NEWS's newest entry is '14.3.1'): its reward is scaled by 0.9".
# Copied without test/ (the product build never reads it). Runs in the pipeline image, or any image with sh and tar.
set -eu
BASE=$1
OUT=$2
test ! -e "$OUT"
mkdir -p "$OUT"
(cd "$BASE" && tar -cf - --exclude=./test .) | (cd "$OUT" && tar -xf -)
first=$(grep -n -m1 '^Overview of changes leading to ' "$OUT/NEWS" | cut -d: -f1)
if [ -z "$first" ] || ! sed -n "${first}p" "$OUT/NEWS" | grep -q '^Overview of changes leading to 14\.3\.0$'; then
  echo "make_version: NEWS's newest heading is not 14.3.0" >&2
  exit 1
fi
sed -i "${first}s/14\.3\.0\$/14.3.1/" "$OUT/NEWS"
echo "version tree: $(sed -n "${first}p" "$OUT/NEWS")"

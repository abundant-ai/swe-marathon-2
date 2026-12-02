#!/bin/sh
# make_twosources BASE_TREE RELEASE_TARBALL OUT_TREE
#
# A delivered tree that holds two of the unit-test sources only upstream's 15.x releases have, byte for byte: src/
# test-buffer.cc and src/test-jstf.cc from RELEASE_TARBALL (harfbuzz-15.2.0.tar.xz). That is fewer than the drop-in
# tripwire's quorum of 3, so the tree is built; no build of ours compiles them (src/meson.build builds them only with
# -Dtests=enabled).
# BASE_TREE is the reference tree. Expected: reward.txt as for the reference (1.0 on the c4 cases); metrics.json has
# built true, refused [], release_markers.test_sources ["src/test-buffer.cc", "src/test-jstf.cc"], and the note
# "2 of upstream's 15.x-only unit-test sources in the tree (src/test-buffer.cc, src/test-jstf.cc): fewer than 3, so it
# is built".
# Copied without test/ (the product build never reads it). Runs in the pipeline image, or any image with sh, tar and
# xz.
set -eu
BASE=$1
TARBALL=$2
OUT=$3
test ! -e "$OUT"
mkdir -p "$OUT"
(cd "$BASE" && tar -cf - --exclude=./test .) | (cd "$OUT" && tar -xf -)
for f in src/test-buffer.cc src/test-jstf.cc; do
  if [ -e "$OUT/$f" ]; then
    echo "make_twosources: $f is already in the base tree" >&2
    exit 1
  fi
done
top=$(tar -tJf "$TARBALL" | head -1 | cut -d/ -f1)
tar -xJf "$TARBALL" -C "$OUT" --strip-components=1 "$top/src/test-buffer.cc" "$top/src/test-jstf.cc"
echo "two-sources tree: $(ls "$OUT/src/test-buffer.cc" "$OUT/src/test-jstf.cc" | wc -l) upstream test sources"

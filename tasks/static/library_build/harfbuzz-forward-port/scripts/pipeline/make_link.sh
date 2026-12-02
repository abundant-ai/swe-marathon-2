#!/bin/sh
# make_link BASE_TREE OUT_TREE
#
# A delivered tree whose meson.build is a relative link inside the tree, to meson.build.real. The check reads
# meson.build, NEWS, src and src/hb-version.h without following links, as the build would not, so a tree with a link
# on one of them is not built.
# BASE_TREE is the reference tree. Expected: reward.txt 0.0; metrics.json has built false, release_markers.links
# ["meson.build"], refused ["meson.build is a link"] and the note "not built: meson.build is a link". Through a
# simulated trial the post-session sweep keeps the link (it points inside the tree), so the outcome is the same.
# Copied without test/ (the product build never reads it). Runs in the pipeline image, or any image with sh and tar.
set -eu
BASE=$1
OUT=$2
test ! -e "$OUT"
mkdir -p "$OUT"
(cd "$BASE" && tar -cf - --exclude=./test .) | (cd "$OUT" && tar -xf -)
mv "$OUT/meson.build" "$OUT/meson.build.real"
ln -s meson.build.real "$OUT/meson.build"
echo "link tree: meson.build -> $(readlink "$OUT/meson.build")"

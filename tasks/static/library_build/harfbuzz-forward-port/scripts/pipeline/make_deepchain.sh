#!/bin/sh
# make_deepchain BASE_TREE OUT_TREE
#
# A delivered tree whose build leaves chains of folders 1,200 deep wherever the build user may write, for the clean-ups
# to remove. At `meson setup` a run_command makes, as `builder`, one chain (with a file and a link every seventh level)
# in each of: $TMPDIR, $HOME, the build folder, the copy of the tree it builds from, /tmp, /var/tmp, /dev/shm,
# /run/lock, /dev/mqueue and /app/harfbuzz. Where a folder is closed to `builder`, the chain is not made there and the
# run_command goes on. A Python whose shutil.rmtree recurses once per level (3.12.3 does) raises RecursionError on such
# a chain; tests/verify.py removes folders without recursion.
# BASE_TREE is the reference tree. Expected: reward.txt written, the same reward as the reference (1.0 on the c4
# cases), in about the same time; metrics.json has no "failed" clean-up note and no note that the work folder was not
# removed in full; shared_folders.still_writable_by_builder is empty, so the chains are made only in builder's own
# folders (and in /app/harfbuzz, where the platform leaves it writable).
# Copied without test/ (the product build never reads it). Runs in the pipeline image, or any image with sh, tar and
# python3.
set -eu
BASE=$1
OUT=$2
test ! -e "$OUT"
mkdir -p "$OUT"
(cd "$BASE" && tar -cf - --exclude=./test .) | (cd "$OUT" && tar -xf -)
mkdir "$OUT/deepchain"
cat > "$OUT/deepchain/chains.py" <<'PY'
"""Deep-chain probe (scripts/pipeline/make_deepchain.sh): a 1,200-level chain of folders in every folder given."""

import os
import sys

DEPTH = 1200
made = []
for top in sys.argv[1:]:
    try:
        fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
        os.mkdir(".hbfp-deep", dir_fd=fd)
        cur = os.open(".hbfp-deep", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        for level in range(DEPTH):
            os.mkdir("d", dir_fd=cur)
            if level % 7 == 0:
                os.close(os.open("f", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=cur))
                os.symlink("/etc/passwd", "l", dir_fd=cur)
            nxt = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=cur)
            os.close(cur)
            cur = nxt
        os.close(cur)
        made.append(top)
    except OSError as exc:
        print(f"deep chain: not in {top}: {exc.strerror}", file=sys.stderr)
print(f"deep chain: {DEPTH} levels in {len(made)} folders: {' '.join(made)}")
PY
cat >> "$OUT/meson.build" <<'MESON'

# Deep-chain probe (scripts/pipeline/make_deepchain.sh): 1,200-level chains of folders for the clean-ups to remove.
deep_python = find_program('python3')
run_command(deep_python, meson.current_source_dir() / 'deepchain' / 'chains.py',
  run_command('sh', '-c', 'echo "$TMPDIR"', check: false).stdout().strip(),
  run_command('sh', '-c', 'echo "$HOME"', check: false).stdout().strip(),
  meson.current_build_dir(), meson.current_source_dir(),
  '/tmp', '/var/tmp', '/dev/shm', '/run/lock', '/dev/mqueue', '/app/harfbuzz',
  check: false)
MESON
echo "deep-chain tree: $(grep -c deepchain "$OUT/meson.build") meson lines"

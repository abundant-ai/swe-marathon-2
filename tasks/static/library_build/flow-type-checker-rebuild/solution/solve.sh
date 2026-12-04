#!/usr/bin/env bash
# The reference implementation is Flow 0.343.0 itself: the official linux64 release archive beside
# this script (release/), checked against its published digest, unpacked into
# /app/rebuild/flow-0.343.0/, with the launcher `flow` in front of it, which runs `full-check` the
# way CI ran it. It is checked like any other delivery.
#
# The source of that build is in source/flow-0.343.0/, to read: Flow's code at tag v0.343.0
# (commit e0a92e9) as source-manifest.txt lists it, file by file: rust_port/ (the checker and the
# `flow` command, in Rust, built with Cargo from rust_port/Cargo.toml) and the library definitions
# the build carries (lib/, tslib/, prelude/). The 13 TypeScript declarations Flow changes are there
# with the changes in place (rust_port/crates/flow_flowlib/src/tslib_patched/), and the loader reads
# them; the manifest says how each is made from the tag's files. The release archive is Flow's own
# build of the tag.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
archive="$here/release/flow-linux64-v0.343.0.zip"
want=efed5e0bba8a764cc444742ad78694d1419298fc0c1cc873c3a1e92c9b9e241a
if [ ! -f "$archive" ]; then
  echo "the release archive release/flow-linux64-v0.343.0.zip is missing from this solution folder;" \
    "restore it from a complete copy of the task (sha256 $want)" >&2
  exit 1
fi
got=$(sha256sum "$archive" | cut -d' ' -f1)
if [ "$got" != "$want" ]; then
  echo "release archive digest $got, expected $want" >&2
  exit 1
fi
mkdir -p /app/rebuild/flow-0.343.0
python3 -I - "$archive" /app/rebuild/flow-0.343.0/flow <<'PY'
import shutil
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as z:
    names = [n for n in z.namelist() if n.rstrip("/").split("/")[-1] == "flow" and not n.endswith("/")]
    if len(names) != 1:
        sys.exit("expected one `flow` in the archive, found %r" % names)
    with z.open(names[0]) as src, open(sys.argv[2], "wb") as dst:
        shutil.copyfileobj(src, dst)
PY
chmod 0755 /app/rebuild/flow-0.343.0/flow
install -m 0755 "$here/flow" /app/rebuild/flow

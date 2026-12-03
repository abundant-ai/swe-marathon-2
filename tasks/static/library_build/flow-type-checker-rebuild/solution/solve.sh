#!/usr/bin/env bash
# The reference implementation is Flow 0.343.0 itself: the official linux64 release archive,
# checked against its published digest, unpacked into /app/rebuild/flow-0.343.0/, with the
# launcher `flow` in front of it, which runs `full-check` the way CI ran it.
#
# The brief rules out running Flow's own build, so the check refuses any delivery that holds it,
# except in its reference mode: the seal file copied here holds a random value only this solution
# has, and the checking image holds the digest of exactly this sealed folder
# (tests/flowcheck/seal.py, tests/reference-tree.txt). Everything else is checked as usual.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
archive="$here/release/flow-linux64-v0.343.0.zip"
want=efed5e0bba8a764cc444742ad78694d1419298fc0c1cc873c3a1e92c9b9e241a
if [ ! -f "$archive" ]; then
  echo "release archive not staged: run scripts/stage_oracle.py before packaging ($archive)" >&2
  exit 1
fi
got=$(sha256sum "$archive" | cut -d' ' -f1)
if [ "$got" != "$want" ]; then
  echo "release archive digest $got, expected $want" >&2
  exit 1
fi
mkdir -p /app/rebuild/flow-0.343.0
python3 -I - "$archive" /app/rebuild/flow-0.343.0/flow <<'EOF'
import shutil
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as z:
    names = [n for n in z.namelist() if n.rstrip("/").split("/")[-1] == "flow" and not n.endswith("/")]
    if len(names) != 1:
        sys.exit("expected one `flow` in the archive, found %r" % names)
    with z.open(names[0]) as src, open(sys.argv[2], "wb") as dst:
        shutil.copyfileobj(src, dst)
EOF
chmod 0755 /app/rebuild/flow-0.343.0/flow
install -m 0755 "$here/flow" /app/rebuild/flow
install -m 0644 "$here/reference-seal" /app/rebuild/.reference-seal

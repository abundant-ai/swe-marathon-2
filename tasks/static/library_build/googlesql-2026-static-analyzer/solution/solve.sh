#!/usr/bin/env bash
# The reference: GoogleSQL 2026.12.1's own analyzer, through its official execute_query release
# build for linux x86_64 (execute_query.xz, unchanged but for xz compression; ATTRIBUTION.txt has
# its provenance and digests), wrapped by gsqla, which runs it on the catalog and the input as one
# session and converts its analysis into the result lines the brief describes.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
echo "f98e690ca54feecd17bfcfc1bb3e6a950fad1dbf40a41dd2c6d0d7263bfba5e3  $here/execute_query.xz" | sha256sum -c -
mkdir -p /app/analyzer/bin
python3 -I -c 'import lzma, sys; open(sys.argv[2], "wb").write(lzma.decompress(open(sys.argv[1], "rb").read()))' \
    "$here/execute_query.xz" /app/analyzer/bin/execute_query
echo "1f0b770667c5db4fde700ade06a31a290f3d5ef1224b25256776e08f2ac0ebaf  /app/analyzer/bin/execute_query" | sha256sum -c -
chmod 0755 /app/analyzer/bin/execute_query
install -m 0755 "$here/gsqla" /app/analyzer/bin/gsqla

# The wrapper must give the recorded result for every example statement; any difference stops here.
python3 -I - <<'PY'
import glob, json, os, subprocess, sys
same = total = 0
for path in sorted(glob.glob("/app/examples/*/*/*.sql")):
    catalog = os.path.join(os.path.dirname(os.path.dirname(path)), "catalog.sql")
    out = subprocess.run(["/app/analyzer/bin/gsqla", "--catalog", catalog, path],
                         capture_output=True, text=True).stdout.splitlines()
    with open(path[:-4] + ".out.jsonl") as h:
        want = h.read().splitlines()
    total += len(want)
    same += sum(1 for a, b in zip(out, want) if json.loads(a) == json.loads(b))
print(f"examples: {same} of {total} results as recorded")
if total == 0 or same != total:
    sys.exit(1)
PY

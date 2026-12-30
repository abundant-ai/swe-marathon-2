#!/usr/bin/env bash
# Create oracle .reference-key + tests/verifier/reference.sha256 (and optional trimmed source tarball).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/../.." && pwd)
key="$task/solution/.reference-key"
sha="$task/tests/verifier/reference.sha256"

if [ ! -f "$key" ]; then
  python3 -c 'import secrets; print(secrets.token_hex(32))' > "$key"
fi
sha256sum "$key" | awk '{print $1}' > "$sha"
echo "Oracle key ready: $sha ($(cat "$sha"))"

#!/usr/bin/env bash
# Creates a task-specific .reference-key inside solution/ (git-ignored) and writes its SHA-256
# digest to tests/verifier/reference.sha256 so the verifier exempts only the upstream oracle.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/../.." && pwd)
key="$task/solution/.reference-key"
if [ ! -s "$key" ]; then
  python3 -c 'import secrets; print(secrets.token_hex(32))' > "$key"
  chmod 600 "$key"
fi
sha256sum "$key" | awk '{print $1}' > "$task/tests/verifier/reference.sha256"
echo "Reference key digest written to $task/tests/verifier/reference.sha256"

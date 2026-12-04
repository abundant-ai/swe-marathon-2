#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
src="$(mktemp -d)"
build="$(mktemp -d)"
# The sources in the archive beside this script already carry the hardening.
tar -xzf "$here/upstream.tar.gz" -C "$src"
sh "$here/hardening/build.sh" "$src" "$build" "$(nproc)" > "$build.log" 2>&1 || { cat "$build.log" >&2; exit 1; }
mkdir -p /app/rebuild
install -m 0755 "$build/goose" /app/rebuild/goose
rm -rf /app/rebuild/tcclib
cp -a "$build/tcclib" /app/rebuild/tcclib
install -m 0644 "$src/LICENSE" /app/rebuild/LICENSE
# The installed layout passes the same smoke test; the build's link and hashes (build.sh's build.txt)
# and its log are kept under /logs/agent.
bash "$here/hardening/smoke.sh" /app/rebuild/goose
cat "$build/build.txt"
(mkdir -p /logs/agent && cp "$build/build.txt" /logs/agent/build.txt && cp "$build.log" /logs/agent/build.log) || true
rm -rf "$build" "$src" "$build.log"

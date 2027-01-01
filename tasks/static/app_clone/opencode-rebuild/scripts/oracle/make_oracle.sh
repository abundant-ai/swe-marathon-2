#!/usr/bin/env bash
# Generate solution/.reference-key and tests/verifier/reference.sha256 for opencode-rebuild.
# Pass --with-archive to also stage linux/amd64 source + frozen node_modules parts into experiment/oracle/.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/../.." && pwd)
key="$task/solution/.reference-key"
digest="$task/tests/verifier/reference.sha256"

if [ ! -f "$key" ]; then
  python3 -c 'import secrets; print(secrets.token_hex(32))' > "$key"
  chmod 0600 "$key"
fi
sha256sum "$key" | awk '{print $1}' > "$digest"
echo "Updated $digest from $key"

if [ "${1:-}" = "--with-archive" ]; then
  out="$task/experiment/oracle"
  mkdir -p "$out"
  rm -f "$out"/opencode-src.tar.xz "$out"/opencode-deps.tar.xz.* "$out"/app-archive.bin
  echo "Building linux/amd64 offline oracle archives into $out..."
  docker run --rm --platform linux/amd64 -v "$out:/out" debian:trixie bash -lc '
    set -euxo pipefail
    export DEBIAN_FRONTEND=noninteractive
    apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git xz-utils unzip python3 >/dev/null
    curl -fsSL https://bun.sh/install | BUN_INSTALL=/usr/local bash -s "bun-v1.4.4" >/dev/null

    # 1. Fetch unmodified v2.6.6 source + frozen linux-x64 node_modules
    curl -fsSL "https://github.com/anomalyco/opencode/archive/refs/tags/v2.6.6.tar.gz" -o /tmp/src.tgz
    mkdir -p /src && tar -xzf /tmp/src.tgz -C /src && mv /src/opencode-2.6.6 /src/opencode && rm -f /tmp/src.tgz
    cd /src/opencode
    bun install --frozen-lockfile

    # 3. Trim non-CLI heavy assets (desktop Rust/WASM, cli-rs, ai-rs, share-music) while keeping full TS CLI/server/TUI build intact
    rm -rf packages/desktop packages/cli-rs packages/ai-rs packages/web packages/data/app/public/share-music docs
    find .github -mindepth 1 ! -name TEAM_MEMBERS -exec rm -rf {} + 2>/dev/null || true

    # 4. Pack source (excluding node_modules) and linux-x64 node_modules (split into <=75 MiB parts for Oddish 100 MiB member limit)
    tar --exclude="./node_modules" --exclude="./packages/*/node_modules" --exclude="./packages/*/*/node_modules" -c . | xz -6 -T0 > /out/opencode-src.tar.xz
    find . -maxdepth 4 -type d -name node_modules -print0 | tar --null -T - -c | xz -6 -T0 | split -b 75m -d - /out/opencode-deps.tar.xz.
    ls -lh /out/
  '
  ls -lh "$out/"
fi

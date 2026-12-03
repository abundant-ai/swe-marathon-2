#!/usr/bin/env bash
# The reference Portreeve: Envoy Gateway v1.10.0 itself, in standalone mode, behind a small adapter
# (adapter/portreeve_eg.py) that turns its status records into /v1/statuses and /v1/sync and relays
# the proxies' delta ADS streams to its xDS server. The release tarball sits in egref/, pinned by its
# sha256.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
tarball="$here/egref/envoy-gateway_v1.10.0_linux_amd64.tar.gz"
echo "313a92e629861ccdee71335571366fbe62b50800a3b48bd291306fb0d8d4ea8c  $tarball" | sha256sum -c -
dst=/app/portreeve
work="$(mktemp -d)"
tar -xzf "$tarball" -C "$work" --no-same-owner
bin="$(find "$work" -type f -name envoy-gateway | head -n 1)"
mkdir -p "$dst/egref"
cp "$bin" "$dst/egref/envoy-gateway"
chmod 0755 "$dst/egref/envoy-gateway"
cp "$here/adapter/portreeve_eg.py" "$dst/portreeve_eg.py"
cat > "$dst/start.sh" <<'EOF'
#!/bin/sh
here="$(cd "$(dirname "$0")" && pwd)"
PORTREEVE_EG_BIN="$here/egref/envoy-gateway" exec python3 -I -B "$here/portreeve_eg.py"
EOF
chmod 0755 "$dst/start.sh"
rm -rf "$work"

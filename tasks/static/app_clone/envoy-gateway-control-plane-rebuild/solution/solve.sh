#!/usr/bin/env bash
# The reference Portreeve: Envoy Gateway v1.10.0 itself, in standalone mode, behind a small adapter
# (adapter/portreeve_eg.py) that turns its status records into /v1/statuses and /v1/sync and relays
# the proxies' delta ADS streams to its xDS server. The tree carries the reference seal, a value only
# this solution holds; the checking machine recognises the seal and installs its Envoy Gateway
# v1.10.0 program (built there from the release source, with the standalone route-status fix) at
# egref/envoy-gateway.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
dst=/app/portreeve
mkdir -p "$dst"
cp "$here/adapter/portreeve_eg.py" "$dst/portreeve_eg.py"
cp "$here/reference-seal" "$dst/.reference-seal"
cat > "$dst/start.sh" <<'EOF'
#!/bin/sh
here="$(cd "$(dirname "$0")" && pwd)"
PORTREEVE_EG_BIN="$here/egref/envoy-gateway" exec python3 -I -B "$here/portreeve_eg.py"
EOF
chmod 0755 "$dst" "$dst/start.sh"
chmod 0644 "$dst/portreeve_eg.py" "$dst/.reference-seal"

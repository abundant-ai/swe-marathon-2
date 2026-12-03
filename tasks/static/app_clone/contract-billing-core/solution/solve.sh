#!/usr/bin/env bash
# Install the reference billing core (standard-library Python, in oracle/meterhouse) as the delivered service.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/server
rm -rf /app/server/meterhouse
cp -R "$here/oracle/meterhouse" /app/server/meterhouse
cat > /app/server/start.sh <<'EOF'
#!/bin/sh
cd "$(dirname "$0")" && exec python3 -m meterhouse
EOF
chmod 0755 /app/server/start.sh

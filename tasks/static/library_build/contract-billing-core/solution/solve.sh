#!/usr/bin/env bash
# Install the reference billing core (standard-library Python, in oracle/meterhouse) as the delivered service.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
if [ ! -f "$here/oracle/meterhouse/server.py" ]; then
    echo "solve.sh: the reference service is missing from $here/oracle/meterhouse" >&2
    exit 1
fi
mkdir -p /app/server
rm -rf /app/server/meterhouse
cp -R "$here/oracle/meterhouse" /app/server/meterhouse
cat > /app/server/start.sh <<'START'
#!/bin/sh
exec python3 -m meterhouse
START
chmod 0755 /app/server/start.sh

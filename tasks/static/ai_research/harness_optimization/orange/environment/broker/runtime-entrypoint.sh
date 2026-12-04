#!/bin/bash
set -euo pipefail

# This script is root. Resolve its own commands from system directories only;
# /app belongs to the application user. Later sessions get the image PATH.
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Start protected services before the development user can run application code.
mkdir -p /run/orange-broker/private
chmod 700 /run/orange-broker/private
# The service outlives this script. Start it from / and with -P so Python
# does not add the working directory, /app, to its import path.
(
  cd /
  PYTHONPATH="/opt/broker:/opt/resources" \
    exec /opt/application/bin/python -P -m orange_broker.startup \
    >/run/orange-broker/private/startup.log 2>&1
) &
broker_pid=$!
for ((attempt = 0; attempt < 240; attempt++)); do
  if [[ -S /run/orange-broker/service.sock ]]; then
    if [[ $# -eq 0 ]]; then
      wait "$broker_pid"
    else
      exec "$@"
    fi
    exit
  fi
  if ! kill -0 "$broker_pid" 2>/dev/null; then
    cat /run/orange-broker/private/startup.log >&2
    exit 1
  fi
  sleep 1
done
echo "Orange runtime did not start within 240 seconds" >&2
exit 1

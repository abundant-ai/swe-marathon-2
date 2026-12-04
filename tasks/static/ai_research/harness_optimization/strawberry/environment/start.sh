#!/bin/sh
set -eu
if [ -n "${STRAWBERRY_TERRA_KEY:-}" ]; then
    /opt/venv/bin/python -I /opt/public_gateway.py >/dev/null 2>&1 &
    # Hold the first command until the gateway accepts connections, for at
    # most 20 seconds, so an immediate request cannot arrive too early.
    /opt/venv/bin/python -I -c '
import os, socket, sys, time
pid = int(sys.argv[1])
for _ in range(200):
    try:
        socket.create_connection(("127.0.0.1", 8088), timeout=1).close()
        sys.exit(0)
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except OSError:
        break
    time.sleep(0.1)
sys.exit(1)
' "$!" || echo "start.sh: the model gateway did not start" >&2
fi
unset STRAWBERRY_TERRA_KEY OPENAI_API_KEY
exec "$@"

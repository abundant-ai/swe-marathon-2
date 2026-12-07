#!/usr/bin/env bash
# Lock down the submission and shared temp space, run the verifier, clean up.
set -uo pipefail
chown -R root:root /app 2>/dev/null || true
chmod -R u+rwX,go-rwx /app 2>/dev/null || true
chmod 0700 /tmp /var/tmp 2>/dev/null || true
for d in /dev/shm /dev/mqueue /run/lock /var/lock; do [ -d "$d" ] && chmod 0700 "$d" 2>/dev/null || true; done
USERS=mcsand0,mcsand1,mcsand2,mcsand3,mcsand4,mcsand5
python3 -I -B /tests/verify.py --app /app --library /opt/verifier-lib --worker /opt/verifier-lib/worker.py \
    --scratch /var/lib/mc-scratch --output /logs/verifier --sandbox-user "$USERS"
status=$?
for u in ${USERS//,/ }; do pkill -KILL -u "$u" 2>/dev/null || true; done
chmod -R a+rX /logs/verifier 2>/dev/null || true
exit "$status"

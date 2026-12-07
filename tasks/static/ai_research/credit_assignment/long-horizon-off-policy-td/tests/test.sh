#!/usr/bin/env bash
# Thin adapter: lock down the submission and shared temp space, run the verifier, clean up.
set -uo pipefail
chown -R root:root /app 2>/dev/null || true
chmod -R u+rwX,go-rwx /app 2>/dev/null || true
chmod 0700 /tmp /var/tmp 2>/dev/null || true
[ -d /dev/shm ] && chmod 0700 /dev/shm 2>/dev/null || true
# Other places sandbox users could share through: POSIX message queues and lock directories.
for d in /dev/mqueue /run/lock /var/lock; do [ -d "$d" ] && chmod 0700 "$d" 2>/dev/null || true; done
python3 -I -B /tests/verify.py --app /app --library /opt/verifier-lib --worker /opt/verifier-lib/worker.py \
    --scratch /var/lib/td-scratch --output /logs/verifier --sandbox-user tdsand0,tdsand1,tdsand2,tdsand3
status=$?
for u in tdsand0 tdsand1 tdsand2 tdsand3; do pkill -KILL -u "$u" 2>/dev/null || true; done
pkill -KILL -u leanbuild 2>/dev/null || true
chmod -R a+rX /logs/verifier 2>/dev/null || true
exit "$status"

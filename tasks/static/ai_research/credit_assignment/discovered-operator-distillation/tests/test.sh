#!/usr/bin/env bash
# Thin adapter: lock down the submission and shared temp space, run the verifier, clean up.
set -uo pipefail
chown -R root:root /app 2>/dev/null || true
chmod -R u+rwX,go-rwx /app 2>/dev/null || true
# The rule processes run as sandbox users and import /app/rule_discovery, which may load its own files
# by absolute path, so that one tree stays world-readable (never writable).
chmod go+x /app 2>/dev/null || true
chmod -R a+rX,go-w /app/rule_discovery 2>/dev/null || true
chmod 0700 /tmp /var/tmp 2>/dev/null || true
[ -d /dev/shm ] && chmod 0700 /dev/shm 2>/dev/null || true
for d in /dev/mqueue /run/lock /var/lock; do [ -d "$d" ] && chmod 0700 "$d" 2>/dev/null || true; done
python3 -I -B /tests/verify.py --app /app --library /opt/verifier-lib --worker /opt/verifier-lib/worker.py \
    --rule-python /opt/rule-env/bin/python --scratch /var/lib/dod-scratch --output /logs/verifier \
    --sandbox-user dodsand0,dodsand1,dodsand2,dodsand3
status=$?
for u in dodsand0 dodsand1 dodsand2 dodsand3; do pkill -KILL -u "$u" 2>/dev/null || true; done
chmod -R a+rX /logs/verifier 2>/dev/null || true
exit "$status"

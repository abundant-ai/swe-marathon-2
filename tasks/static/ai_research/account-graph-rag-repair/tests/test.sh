#!/bin/bash
# Grade the delivered account graph service. Runs as root; the service runs as the unprivileged user svc.
set -u
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
mkdir -p /logs/verifier
chown root:root /logs /logs/verifier
chmod 0755 /logs
chmod 0700 /logs/verifier
for d in /logs/*; do
  [ -d "$d" ] && [ "$d" != /logs/verifier ] && chmod go-w "$d"
done
python3 -I /tests/grade.py > /logs/verifier/grade.log 2>&1
rc=$?
python3 -I -c "import sys; sys.path.insert(0, '/tests'); import pwd, run_service; run_service.sweep(pwd.getpwnam('svc').pw_uid)"
echo "grade exit $rc" >> /logs/verifier/grade.log
exit $rc

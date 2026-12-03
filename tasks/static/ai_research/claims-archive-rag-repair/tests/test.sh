#!/bin/bash
# Grade the delivered archive service. Runs as root; the service itself runs as the unprivileged user svc.
set -u
export PATH=/usr/local/bin:/usr/bin:/bin
mkdir -p /logs/verifier
chown root:root /logs /logs/verifier
chmod 0755 /logs
chmod 0700 /logs/verifier
for d in /logs/*; do
  [ -d "$d" ] && [ "$d" != /logs/verifier ] && chmod go-w "$d"
done
nvidia-smi > /logs/verifier/nvidia-smi.txt 2>&1
python3 /tests/netcheck.py /logs/verifier/netcheck.json > /dev/null 2>&1
install -m 0644 /tests/netcheck.py /var/grade/netcheck.py
(cd /var/grade && runuser -u svc -- python3 /var/grade/netcheck.py -) > /logs/verifier/netcheck-svc.json 2>&1
rm -f /var/grade/netcheck.py
python3 /tests/grade.py > /logs/verifier/grade.log 2>&1
rc=$?
python3 -c "import sys; sys.path.insert(0, '/tests'); import run_service, pwd; run_service.sweep(pwd.getpwnam('svc').pw_uid)"
echo "grade exit $rc" >> /logs/verifier/grade.log
exit $rc

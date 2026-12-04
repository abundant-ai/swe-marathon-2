#!/bin/bash
# Count the delivered archive service. Runs as root; the service itself runs as the unprivileged user svc.
# Every step has its own time limit, so the reward is written well inside the checking machine's window.
set -u
cd /tests || exit 3
export PATH=/usr/local/bin:/usr/bin:/bin
mkdir -p /logs/verifier
chown root:root /logs /logs/verifier
chmod 0755 /logs
chmod 0700 /logs/verifier
for d in /logs/*; do
  [ -d "$d" ] && [ "$d" != /logs/verifier ] && chmod go-w "$d"
done
timeout -k 10 120 nvidia-smi > /logs/verifier/nvidia-smi.txt 2>&1
timeout -k 10 300 python3 -I /tests/netcheck.py /logs/verifier/netcheck.json > /dev/null 2>&1
install -m 0644 /tests/netcheck.py /var/grade/netcheck.py
(cd /var/grade && timeout -k 10 300 /usr/sbin/runuser -u svc -- python3 -I /var/grade/netcheck.py -) > /logs/verifier/netcheck-svc.json 2>&1
rm -f /var/grade/netcheck.py
timeout -k 30 4400 python3 -I /tests/grade.py 4300 > /logs/verifier/grade.log 2>&1
rc=$?
timeout -k 10 120 python3 -I -c "import sys; sys.path.insert(0, '/tests'); import run_service, pwd; run_service.sweep(pwd.getpwnam('svc').pw_uid)"
echo "grade exit $rc" >> /logs/verifier/grade.log
if [ -s /logs/verifier/reward.txt ]; then
  exit 0
fi
exit 3

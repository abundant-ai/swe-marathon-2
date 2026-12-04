#!/bin/bash
# Grade the delivered account graph service. Runs as root; the service runs as the unprivileged user svc.
# /logs/verifier stays readable by the machine that collects reward.txt and metrics.json (both root's,
# 0644); every other folder under /logs is root's alone.
set -u
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
mkdir -p /logs/verifier
chown root:root /logs /logs/verifier
chmod 0755 /logs /logs/verifier
for d in /logs/*; do
  if [ -d "$d" ] && [ ! -L "$d" ] && [ "$d" != /logs/verifier ]; then
    chown root:root "$d" && chmod 0700 "$d"
  fi
done
timeout --kill-after=60 3900 python3 -I /tests/grade.py > /logs/verifier/grade.log 2>&1
rc=$?
if [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ]; then
  # The grader itself overran (its own deadline is 3,600 s): no reward, so the grading runs again.
  rm -f /logs/verifier/reward.txt
  printf '{"lost": "the grader did not finish within 3900 s"}\n' > /logs/verifier/metrics.json
  chmod 0644 /logs/verifier/metrics.json
  echo "grade.py stopped at its time limit (exit $rc); no reward written" >> /logs/verifier/grade.log
fi
python3 -I -c "import sys; sys.path.insert(0, '/tests'); import pwd, run_service; run_service.sweep(pwd.getpwnam('svc').pw_uid)"
echo "grade exit $rc" >> /logs/verifier/grade.log
exit $rc

#!/usr/bin/env bash
set -euo pipefail
# The program's users may write only into the new folders made for each of its runs.
for d in /tmp /var/tmp /dev/shm /run/lock; do
  if [ -d "$d" ] && [ ! -L "$d" ]; then chmod 1770 "$d" || true; fi
done
mkdir -p /logs/verifier
exec python3 -I -B /tests/grader/score.py /tests/private /app/witness /logs/verifier \
  /var/lib/witness-collect/out/manifest.json

#!/bin/sh
set -eu
rm -f /logs/verifier/reward.txt /logs/verifier/score_raw.json /logs/verifier/metrics.json
exec python3 -I -B /tests/grade_artifacts.py /tests/edition /var/lib/table-handoff /logs/verifier --seal-sha256 "$(cat /tests/edition.sha256)"

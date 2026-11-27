#!/bin/sh
set -eu
umask 077
mkdir -p /logs/verifier
chmod 0700 /tests /logs/verifier
(
    cd /logs/verifier
    rm -rf -- reward.txt reward.json results.json frames events.jsonl replay.jsonl \
        executables.jsonl player.log vision.log findings.json decisions.json \
        jev-scores.json judge-spans.jsonl policy-error.txt
)
find -P /app/game -xdev \( -type f -o -type d \) -exec chown --no-dereference player:player {} +
chmod 0700 /app/game
exec /usr/local/bin/python -IB /tests/verify.py

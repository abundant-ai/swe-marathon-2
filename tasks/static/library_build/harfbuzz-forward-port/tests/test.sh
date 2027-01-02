#!/usr/bin/env bash
set -euo pipefail
umask 022
# A fixed PATH of root-owned folders, whatever PATH this was started with.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd /tests
exec /usr/bin/python3 -I -B /tests/verify.py

#!/bin/bash
# Root entry point. Resolve every command from system directories only, so a
# file in the restored submission can never stand in for one.
set -euo pipefail
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
unset BASH_ENV ENV CDPATH PYTHONSTARTUP PYTHONHOME PYTHONPATH LD_PRELOAD LD_AUDIT
cd /tests
exec /opt/verifier/bin/python -I /tests/verify.py

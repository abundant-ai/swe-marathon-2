#!/usr/bin/env bash
# Thin adapter: start the Python entry point with a system-only environment.
set -euo pipefail
export PATH="/opt/runtime/bin:/usr/local/nvidia/bin:/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
unset BASH_ENV ENV CDPATH PYTHONSTARTUP PYTHONHOME PYTHONPATH LD_PRELOAD LD_AUDIT
cd /
exec /opt/runtime/bin/python -I -B /tests/verify.py

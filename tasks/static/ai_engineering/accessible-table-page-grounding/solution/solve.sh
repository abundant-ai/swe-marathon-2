#!/bin/sh
set -eu

set -- /usr/local/bin/python3 -B /app/export_navigation.py \
    /app/publications /app/submission \
    /usr/local/bin/python3 -B /solution/reprint.py
if [ "$(id -u)" -eq 0 ]; then
    set -- runuser -u operator -- "$@"
fi
exec "$@"

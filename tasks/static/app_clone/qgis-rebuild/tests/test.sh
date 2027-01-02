#!/usr/bin/env bash
set -euo pipefail
mkdir -p /var/lib/qgis-grade/tmp /var/lib/qgis-work
chmod 700 /var/lib/qgis-grade /var/lib/qgis-grade/tmp
chmod 711 /var/lib/qgis-work
export HOME=/root
export TMPDIR=/var/lib/qgis-grade/tmp
export LC_ALL=C.UTF-8
export LANG=C.UTF-8
cd /tests
exec /opt/cmp/bin/python -I /tests/verify.py

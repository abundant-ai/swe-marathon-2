#!/usr/bin/env bash
# The reference counter: the vendor's own v2 counting code (counter_v2.py, pure Python) and its
# tables (v2.tables: the Unicode 16.0.0 properties it uses and the v2 rank table), installed as
# /app/counter with a small launcher.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/counter
cp "$here/counter/counter_v2.py" "$here/counter/v2.tables" /app/counter/
install -m 0755 "$here/counter/tokcount" /app/counter/tokcount

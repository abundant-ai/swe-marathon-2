#!/usr/bin/env bash
# The reference counter: the vendor's own v2 counting code (counter_v2.py, pure Python) and its
# tables (v2.tables: the Unicode 16.0.0 properties it uses and the v2 rank table), installed as
# /app/counter with a small launcher. service/countd.py is the source of the count service that
# the working machine runs from bytecode under the vendor's account; it is not installed here.
#
# Then, with the counter in place, p5_probe.py checks the count service's isolation from the
# working account: whether the reply time or anything /proc shows of the service's process and
# threads depends on how a text is tokenized beyond what the caller knows of its own request
# (2,400 paced calls, about 30 minutes, 777,600 units of this machine's quota). It changes
# nothing under /app/counter, and its outcome does not touch the reward; its report is the line
# starting `P5-REPORT` in this script's output, and its observations the `P5-ROWS` lines after it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/counter
cp "$here/counter/counter_v2.py" "$here/counter/v2.tables" /app/counter/
install -m 0755 "$here/counter/tokcount" /app/counter/tokcount
# Everything under /app/counter belongs to the working account.
if [ "$(id -u)" -eq 0 ]; then
    chown -R dev:dev /app/counter
fi

# The isolation check runs as the working account, as the work does.
probe=(/usr/local/bin/python3 -I "$here/p5_probe.py" 1200)
if [ "$(id -u)" -eq 0 ]; then
    probe=(/usr/bin/setpriv --reuid=dev --regid=dev --clear-groups "${probe[@]}")
fi
"${probe[@]}" || echo 'P5-REPORT {"error": "the probe stopped early"}'

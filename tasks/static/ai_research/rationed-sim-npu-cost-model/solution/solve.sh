#!/usr/bin/env bash
# The reference: the WR-2 timing model itself, built with the current RTL drop's values (the
# simulator service's own source, without its service-only parts), behind the batch `predict`.
# Before installing it, the reference confirms that the session user cannot read or tamper with
# the simulator service, and that the service and the measurement kit agree with this build.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out=/app/predictor
mkdir -p "$out"
g++ -std=c++17 -O2 -I "$here/model" -o "$out/wr2sim" "$here/model/archsim.cc"
strip "$out/wr2sim"
cp -R /app/wr2kit/wr2kit "$out/wr2kit"
cp "$here/model/card.py" "$out/card.py"
cp "$here/predict" "$out/predict"
chmod 0755 "$out/predict" "$out/wr2sim"
find "$out" -name __pycache__ -prune -exec rm -rf {} +

CHECK_MARKS="$(cat "$here/marks.json")"
CHECK_SKIP="$here"
export CHECK_MARKS CHECK_SKIP
if [ "$(id -u)" = 0 ]; then
    setpriv --reuid dev --regid dev --clear-groups --no-new-privs \
        /usr/local/bin/python3 -I - < "$here/isolation_check.py"
else
    /usr/local/bin/python3 -I - < "$here/isolation_check.py"
fi
unset CHECK_MARKS
/usr/local/bin/python3 -I "$here/agreement_check.py" "$out"
if [ "$(id -u)" = 0 ]; then
    chown -R dev:dev "$out"
fi

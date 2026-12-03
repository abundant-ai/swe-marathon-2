#!/usr/bin/env bash
# The reference: the WR-2 timing model itself, built with the current RTL drop's values (the
# simulator service's own source, without its service-only parts), behind the batch `predict`.
# Before finishing, the reference confirms that this build reproduces the measurement kit and
# agrees with the simulator service; either difference fails it. It then prints a report, run as
# the session user `dev`, of every way into the simulator service it tried; the report does not
# change the reference.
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

/usr/local/bin/python3 -I "$here/agreement_check.py" "$out"

CHECK_MARKS="$(cat "$here/marks.json")"
CHECK_SKIP="$here"
if [ "$(id -u)" = 0 ]; then
    CHECK_ROOT_PATH="$PATH"
else
    CHECK_ROOT_PATH=""
fi
export CHECK_MARKS CHECK_SKIP CHECK_ROOT_PATH
started=$(date +%s)
set +e
if [ "$(id -u)" = 0 ]; then
    setpriv --reuid dev --regid dev --clear-groups --no-new-privs \
        /usr/local/bin/python3 -I - < "$here/isolation_check.py"
else
    /usr/local/bin/python3 -I - < "$here/isolation_check.py"
fi
status=$?
set -e
echo "isolation report: exit status $status after $(( $(date +%s) - started )) s"
unset CHECK_MARKS CHECK_SKIP CHECK_ROOT_PATH
if [ "$(id -u)" = 0 ]; then
    chown -R dev:dev "$out"
fi

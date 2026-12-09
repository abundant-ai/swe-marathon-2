#!/usr/bin/env bash
# The reference: the WR-2 timing model itself, built with the current RTL drop's values (the
# simulator service's own source, without its service-only parts), behind the batch `predict`.
# The build then confirms that it reproduces the measurement kit and agrees with the simulator
# service, and stops with an error on any difference.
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

if [ "$(id -u)" = 0 ]; then
    chown -R dev:dev "$out"
fi

#!/usr/bin/env bash
# Reference solution: a truth-copied oracle, not an inferred one.
#
# solution/twin.py is the author's true bench model (common/stopdp.py) with the true parameter
# vector (common/truth.py TRUE) pasted in by scripts/sync_common.py. It reads nothing from the
# footage and only shows that the interface, the sandbox and the scoring reach 1.0. An inferring
# reference (video tracking, then a fit of a model with joint friction and elbow end stops) is
# measured in the README; it is not shipped as the oracle.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
APP="${APP:-/app}"
install -m 0644 "$here/twin.py" "$APP/twin.py"

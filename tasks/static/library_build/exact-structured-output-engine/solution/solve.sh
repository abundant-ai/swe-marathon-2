#!/usr/bin/env bash
# The reference: an exact engine in Python 3 (standard library only). Compile builds a boolean formula
# per schema over typed atoms; a value's completions are summarised by the truth vectors they can reach
# (string atoms through a product of derivative automata, numbers as integer ranges in units of 1e-8,
# objects and arrays as capped member/element summaries closed under adding more), and a token is allowed
# when the state after its bytes can still reach a vector that makes the root formula true.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/engine
cp -R "$here/engine/." /app/engine/
chmod 755 /app/engine/build.sh /app/engine/bin/ssm

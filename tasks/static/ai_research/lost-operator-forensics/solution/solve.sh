#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
# The reference solution is the lab's original operator, exposed through the interface the
# instruction asks for (step() returns {layer: replaced units} or None).
install -m 0644 "$here/op.py" /app/op.py

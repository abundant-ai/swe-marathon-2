#!/bin/bash
# Reference solution: install the continual-backpropagation learner in
# /app/learner. Options are passed to oracle.py.
set -euo pipefail
solution_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
python_bin="$(command -v python || echo /opt/runtime/bin/python)"
exec "${python_bin}" "${solution_dir}/oracle.py" "$@"

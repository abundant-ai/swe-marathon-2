#!/bin/bash
# Reference solution: install the continual-backpropagation learner in
# /app/learner, run it at full length for seeds 0, 1 and 2, and write the
# summary, the report and the progress log. Options are passed to oracle.py.
set -euo pipefail
solution_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
python_bin="$(command -v python || echo /opt/runtime/bin/python)"
exec "${python_bin}" "${solution_dir}/oracle.py" "$@"

#!/bin/bash
# Reference solution: install the load-balanced learner in /app/learner, run it
# at full length for seeds 0, 1 and 2, and write the summary, the report and
# the progress log. Options are passed through to oracle.py.
set -euo pipefail
solution_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python "${solution_dir}/oracle.py" "$@"

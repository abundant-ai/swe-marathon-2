#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python3 - "$here" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from oracle import OracleContext, oracle
oracle(OracleContext(app=Path("/app/rebuild"), solution_dir=Path(sys.argv[1])))
PY

#!/bin/bash
# The current engine is plain Python: check that it imports and that its tests pass, then install the
# launcher as bin/ssm.
set -euo pipefail
cd "$(dirname "$0")"
python3 -B -c "import ssmcur.engine"
python3 -B -m unittest discover -q -s tests
mkdir -p bin
cp launcher.py bin/ssm
chmod 755 bin/ssm

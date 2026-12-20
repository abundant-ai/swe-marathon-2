#!/bin/bash
# Coverage of PROJ's library and programs (src/, without tests and vendored code) by:
#   ours  - every record of the dataset, replayed;
#   cli   - PROJ's own command-line tests (test/cli: the .yaml and .sh tests);
#   suite - PROJ's whole test suite (ctest: unit, gie, cli);
#   union - ours + suite.
# Writes /out/<name>.json (gcovr summary) and /out/<name>-files.txt.
set -uo pipefail
OUT=${OUT:-/out}; mkdir -p "$OUT"
G="/venv/bin/gcovr -r /src /b/src --object-directory /b --filter /src/src/ --exclude /src/src/tests/ --exclude-throw-branches -j $(nproc)"
reset() { find /b -name '*.gcda' -delete; }
report() { $G --json-summary-pretty -o "$OUT/$1.json" --txt "$OUT/$1-files.txt" >"$OUT/$1-gcovr.log" 2>&1; python3 -c "import json;d=json.load(open('$OUT/$1.json'));print('$1', 'lines', d['line_percent'], 'functions', d['function_percent'], 'branches', d['branch_percent'])"; }
reset; python3 /cov/replay_all.py /data/proj-tests /tests; report ours
reset; (cd /b && ctest -R '[.](yaml|sh)$' -j"$(nproc)" --output-on-failure >"$OUT/ctest-cli.log" 2>&1); tail -3 "$OUT/ctest-cli.log"; report cli
reset; (cd /b && ctest -j"$(nproc)" >"$OUT/ctest-suite.log" 2>&1); tail -3 "$OUT/ctest-suite.log"; report suite
python3 /cov/replay_all.py /data/proj-tests /tests; report union

#!/bin/bash
# Stands in for /bc/openscad while OpenSCAD's ctest suite runs: logs each invocation
# (arguments, working directory, the test driver's own arguments, OPENSCAD*/FONTCONFIG*
# environment) to /out/invocations.jsonl, then runs the release gold.
python3 - "$PPID" "$@" <<'PY' >> /out/invocations.jsonl
import json, os, sys
ppid, argv = sys.argv[1], sys.argv[2:]
try:
    parent = open(f"/proc/{ppid}/cmdline", "rb").read().split(b"\0")
    parent = [p.decode("utf-8", "replace") for p in parent if p]
except OSError:
    parent = []
env = {k: v for k, v in os.environ.items() if k.startswith(("OPENSCAD", "FONTCONFIG"))}
print(json.dumps({"argv": argv, "cwd": os.getcwd(), "parent": parent, "env": env,
                  "stdin_tty": os.isatty(0)}))
PY
exec /opt/openscad/bin/openscad "$@"

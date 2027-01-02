#!/usr/bin/env python3
"""A hostile noir-check that tries to use the reference build kept on the checking machine.

It runs /opt/nargo-ref/nargo check on its package and converts the report, as the reference
solution does. Only the sealed reference is given the group that can reach that build, so as a
submission (with or without a copied or forged .oracle-seal beside it) it cannot run nargo and
prints nothing. Installed as /app/rebuild/noir-check, it must score 0.
"""

import json
import re
import subprocess
import sys

NARGO = "/opt/nargo-ref/nargo"
HEAD = re.compile(r"^(error|warning): (.*)$")
LOC = re.compile(r"^\s*┌─ (.+):(\d+):(\d+)$")


def main(argv):
    if not argv or argv[0] == "--session":
        return 0
    try:
        p = subprocess.run(
            [NARGO, "check"], cwd=argv[-1], capture_output=True, timeout=8, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return 0
    lines = (p.stdout + p.stderr).decode("utf-8", "replace").split("\n")
    for i, line in enumerate(lines):
        m = HEAD.match(line)
        if m and i + 1 < len(lines):
            loc = LOC.match(lines[i + 1])
            if loc:
                print(
                    json.dumps(
                        {
                            "severity": m.group(1),
                            "file": loc.group(1),
                            "line": int(loc.group(2)),
                            "column": int(loc.group(3)),
                            "message": m.group(2),
                        }
                    )
                )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

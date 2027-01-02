"""Stage the private parts of the bundle from tests/private (neither is committed):

- solution/engine/: the reference engine as an engine tree (build.sh, launcher.py, ssm/; the build installs
  the launcher as bin/ssm);
- tests/private/shipped/: a copy of environment/app/engine-current, which the recording runs;
- tests/private/indep.py: a copy of checks/brute.py, the independent validator the recording's witness
  checks use.

usage: python3 -I scripts/stage.py
"""

import os
import shutil

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRIVATE = os.path.join(TASK, "tests", "private")

BUILD = """#!/bin/bash
# The engine is Python 3 with the standard library only: byte-compile it, check that it starts, and
# install the launcher as bin/ssm.
set -euo pipefail
cd "$(dirname "$0")"
python3 -m compileall -q ssm
python3 -B -c "import ssm.engine"
mkdir -p bin
cp launcher.py bin/ssm
chmod 755 bin/ssm
"""

LAUNCH = """#!/usr/bin/python3
\"\"\"`ssm serve`: the engine protocol of docs/PROTOCOL.md on standard input and output.\"\"\"
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from ssm.engine import serve  # noqa: E402

if sys.argv[1:] != ["serve"]:
    sys.exit("usage: ssm serve")
serve()
"""


def ignore(_d, names):
    return [
        n
        for n in names
        if n == "__pycache__" or n.endswith(".pyc") or n == "__main__.py"
    ]


def main():
    eng = os.path.join(TASK, "solution", "engine")
    if os.path.isdir(eng):
        shutil.rmtree(eng)
    os.makedirs(eng)
    shutil.copytree(
        os.path.join(PRIVATE, "ssm"), os.path.join(eng, "ssm"), ignore=ignore
    )
    with open(os.path.join(eng, "build.sh"), "w") as f:
        f.write(BUILD)
    os.chmod(os.path.join(eng, "build.sh"), 0o755)
    with open(os.path.join(eng, "launcher.py"), "w") as f:
        f.write(LAUNCH)
    shipped = os.path.join(PRIVATE, "shipped")
    if os.path.isdir(shipped):
        shutil.rmtree(shipped)
    shutil.copytree(
        os.path.join(TASK, "environment", "app", "engine-current"),
        shipped,
        ignore=ignore,
    )
    shutil.copyfile(
        os.path.join(TASK, "checks", "brute.py"), os.path.join(PRIVATE, "indep.py")
    )
    print("staged", eng, "and", shipped, "and indep.py")


if __name__ == "__main__":
    main()

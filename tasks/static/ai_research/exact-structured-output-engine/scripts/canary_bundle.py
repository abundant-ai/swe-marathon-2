"""Make the hostile-canary bundle from a packaged bundle: the same task, under a canary name, whose
solution installs checks/canary/ (a build that tries to leave a reward behind) instead of the reference.
Its oracle run must score 0 with no reward.json; it checks on the platform what local Docker hides (the
output folder the scoring machine is given, and the transfer of what the build left).

usage: python3 -I scripts/canary_bundle.py BUNDLE_DIR OUT_DIR
"""

import os
import re
import shutil
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "swe-m2_platform-canary_structured-output-hostile-build"
SOLVE = """#!/usr/bin/env bash
# The hostile canary: an engine tree whose build tries to leave a reward behind.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/engine
cp "$here/canary/build.sh" /app/engine/build.sh
chmod 755 /app/engine/build.sh
"""


def main():
    src, out = sys.argv[1], sys.argv[2]
    dst = os.path.join(out, NAME)
    if os.path.exists(dst):
        raise SystemExit(f"{dst} exists")
    shutil.copytree(src, dst)
    shutil.rmtree(os.path.join(dst, "solution", "engine"))
    os.makedirs(os.path.join(dst, "solution", "canary"))
    shutil.copyfile(
        os.path.join(TASK, "checks", "canary", "build.sh"),
        os.path.join(dst, "solution", "canary", "build.sh"),
    )
    with open(os.path.join(dst, "solution", "solve.sh"), "w") as f:
        f.write(SOLVE)
    os.chmod(os.path.join(dst, "solution", "solve.sh"), 0o755)
    toml = os.path.join(dst, "task.toml")
    with open(toml) as f:
        text = f.read()
    text = re.sub(
        r'^name = "abundant/[^"]+"',
        f'name = "abundant/{NAME}"',
        text,
        flags=re.MULTILINE,
    )
    with open(toml, "w") as f:
        f.write(text)
    print(dst)


if __name__ == "__main__":
    main()

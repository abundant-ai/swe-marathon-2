"""Copies the C API driver (the source of the agent's proj-api) into the verifier and writes its
step.json (programs, library, network). Run after editing environment/proj-api/proj-api.c.

    python3 scripts/sync_steps.py           # write
    python3 scripts/sync_steps.py --check   # exit 1 if a copy is out of date
"""
import filecmp
import json
import os
import shutil
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
STEP = "01-rebuild-proj"
PROGRAMS = ["proj", "invproj", "geod", "invgeod", "cct", "cs2cs", "projinfo", "projsync"]
DRIVER = "environment/proj-api/proj-api.c"
# The dataset tags each record with the stage of PROJ's history it belongs to (1-5); the single
# step replays all of them.
STEP_JSON = json.dumps({"step": 5, "programs": PROGRAMS, "library": True, "network": True}, indent=1) + "\n"


def main():
    check = "--check" in sys.argv
    tests = os.path.join(ROOT, "steps", STEP, "tests")
    src, dst, sj = os.path.join(ROOT, DRIVER), os.path.join(tests, "proj-api.c"), os.path.join(tests, "step.json")
    bad = []
    if check:
        if not os.path.isfile(dst) or not filecmp.cmp(src, dst, shallow=False):
            bad.append("tests/proj-api.c")
        if not os.path.isfile(sj) or open(sj).read() != STEP_JSON:
            bad.append("tests/step.json")
    else:
        shutil.copy2(src, dst)
        open(sj, "w").write(STEP_JSON)
    if bad:
        print("out of sync:", *bad, sep="\n  ")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

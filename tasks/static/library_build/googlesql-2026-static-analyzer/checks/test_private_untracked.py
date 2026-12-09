"""The private documents, their recorded results and the reference binary never enter Git: only the
public verifier files of tests/ and the readable parts of solution/ are tracked.
Run: python3 checks/test_private_untracked.py"""

import os
import subprocess
import sys

TASK = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
NEVER = ("tests/private/", "solution/execute_query")


def main():
    out = subprocess.run(
        ["git", "ls-files", "--", "tests", "solution"],
        cwd=TASK,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    bad = [p for p in out if p.startswith(NEVER)]
    for p in bad:
        print("tracked but private:", p)
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "tests/private/gold.json"], cwd=TASK, check=False
    ).returncode
    if ignored != 0:
        print("tests/private/ is not ignored by Git")
    if bad or ignored != 0:
        sys.exit(1)
    print(f"{len(out)} tracked files in tests/ and solution/, none private")


if __name__ == "__main__":
    main()

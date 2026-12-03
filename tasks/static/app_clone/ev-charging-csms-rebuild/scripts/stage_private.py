"""Stage the private material into this task's git-ignored folders before packaging.

usage: python3 -I scripts/stage_private.py PRIVATE_DIR

PRIVATE_DIR is the private folder kept outside every repository. It holds:
- solution/switchyard/: the reference service (switchyard.py, start.sh, schemas/);
- cases/cases.json, cases/truth.json, cases/marker.txt: the private lab programs, their expected forms and the
  markers. The program builders and the independent checks that produced them (gen/) stay in PRIVATE_DIR.

They land in solution/switchyard/ and tests/private/ (both git-ignored). The lab copy the checking machine uses
(tests/verifier/labcore.py) must equal the shipped one (environment/lab/labcore.py); this script stops if not.
"""

import filecmp
import hashlib
import os
import shutil
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def replace_tree(src, dst):
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def main():
    priv = os.path.abspath(sys.argv[1])
    a = os.path.join(TASK, "environment", "lab", "labcore.py")
    b = os.path.join(TASK, "tests", "verifier", "labcore.py")
    if not filecmp.cmp(a, b, shallow=False):
        sys.exit("tests/verifier/labcore.py differs from environment/lab/labcore.py")
    replace_tree(
        os.path.join(priv, "solution", "switchyard"),
        os.path.join(TASK, "solution", "switchyard"),
    )
    dst = os.path.join(TASK, "tests", "private")
    os.makedirs(dst, exist_ok=True)
    for name in ("cases.json", "truth.json", "marker.txt"):
        shutil.copyfile(os.path.join(priv, "cases", name), os.path.join(dst, name))
    for name in ("cases.json", "truth.json", "marker.txt"):
        print(name, digest(os.path.join(dst, name)))
    print(
        "switchyard.py",
        digest(os.path.join(TASK, "solution", "switchyard", "switchyard.py")),
    )


if __name__ == "__main__":
    main()

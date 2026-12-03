"""The digest of the reference's delivered folder, which the checking image holds.

usage: python3 -I scripts/reference_tree.py [--write]

solution/solve.sh delivers three files: the launcher (`flow`, from solution/flow), the release
build (`flow-0.343.0/flow`, whose digest is flowcheck.seal.RELEASE_BUILD_SHA256) and the seal
(`.reference-seal`, from solution/reference-seal). This prints the digest flowcheck.seal computes
for that folder and, with --write, stores it in tests/reference-tree.txt. scripts/package.py
refuses to package when the stored digest is not this one.
"""

import hashlib
import os
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
from flowcheck import seal

STORED = os.path.join(TASK, "tests", "reference-tree.txt")


def file_sha256(rel):
    with open(os.path.join(TASK, rel), "rb") as h:
        return hashlib.sha256(h.read()).hexdigest()


def digest():
    entries = [
        {"path": "flow", "type": "file", "sha256": file_sha256("solution/flow")},
        {"path": "flow-0.343.0", "type": "dir"},
        {
            "path": "flow-0.343.0/flow",
            "type": "file",
            "sha256": seal.RELEASE_BUILD_SHA256,
        },
        {
            "path": seal.SEAL_NAME,
            "type": "file",
            "sha256": file_sha256("solution/reference-seal"),
        },
    ]
    return seal.tree_digest(entries)


def main():
    value = digest()
    print(value)
    if "--write" in sys.argv[1:]:
        with open(STORED, "w", encoding="utf-8") as h:
            h.write(value + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

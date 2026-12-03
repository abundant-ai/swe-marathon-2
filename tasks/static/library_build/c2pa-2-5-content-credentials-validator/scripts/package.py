"""Stage the private inputs into this task folder before upload.

Usage: python scripts/package.py PRIVATE_DIR CASE_SET

PRIVATE_DIR holds `validator/` (the reference validator) and `out/CASE_SET/` (cases/<id>/{asset, trust.json,
gold.json} and index.jsonl). Both staged folders are ignored by git.
"""

import json
import os
import shutil
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    private, case_set = sys.argv[1], sys.argv[2]
    src_cases = os.path.join(private, "out", case_set)
    dst_private = os.path.join(TASK, "tests", "private")
    if os.path.exists(dst_private):
        shutil.rmtree(dst_private)
    os.makedirs(os.path.join(dst_private, "cases"))
    index = []
    with open(os.path.join(src_cases, "index.jsonl")) as f:
        for line in f:
            r = json.loads(line)
            index.append({"id": r["id"], "family": r["family"], "asset": r["asset"]})
            shutil.copytree(
                os.path.join(src_cases, "cases", r["id"]),
                os.path.join(dst_private, "cases", r["id"]),
            )
    with open(os.path.join(dst_private, "index.json"), "w") as f:
        json.dump(index, f, indent=1)
    dst_solution = os.path.join(TASK, "solution", "validator")
    if os.path.exists(dst_solution):
        shutil.rmtree(dst_solution)
    shutil.copytree(
        os.path.join(private, "validator"),
        dst_solution,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    print(f"staged {len(index)} cases and the reference validator")


if __name__ == "__main__":
    main()

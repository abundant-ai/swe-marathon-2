"""Lay out today's drawn archive the way the archive server keeps it.

Usage: stage_today.py DRAWN DEST

DRAWN is the document generator's output for today's archive; every one of its own checks must have passed.
DEST gets archive/, questions.jsonl, tables.jsonl and answers.jsonl (each audited answer's question family under
"family"). Nothing else leaves DRAWN.
"""

import json
import os
import shutil
import sys


def main(drawn, dest):
    if os.path.exists(os.path.join(drawn, "NOT_FINAL")):
        sys.exit("today's drawn archive did not pass its checks")
    with open(os.path.join(drawn, "checks.json"), encoding="utf-8") as fh:
        if not json.load(fh).get("all_pass"):
            sys.exit("today's drawn archive did not pass its checks")
    os.makedirs(dest, exist_ok=False)
    shutil.copytree(os.path.join(drawn, "archive"), os.path.join(dest, "archive"))
    for f in ("questions.jsonl", "tables.jsonl"):
        shutil.copyfile(os.path.join(drawn, f), os.path.join(dest, f))
    n = 0
    with (
        open(os.path.join(drawn, "answers.jsonl"), encoding="utf-8") as fh,
        open(os.path.join(dest, "answers.jsonl"), "w", encoding="utf-8") as out,
    ):
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            if "slice" in row:
                row["family"] = row.pop("slice")
            out.write(json.dumps(row, sort_keys=True) + "\n")
            n += 1
    pdfs = sum(
        1 for f in os.listdir(os.path.join(dest, "archive")) if f.endswith(".pdf")
    )
    print(f"today's archive: {pdfs} documents, {n} audited answers")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))

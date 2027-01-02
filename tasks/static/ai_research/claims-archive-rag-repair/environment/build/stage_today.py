"""Lay out today's drawn archive the way the archive server keeps it.

Usage: stage_today.py DRAWN DEST

DRAWN is the document generator's output for today's archive; every one of its own checks must have passed.
DEST gets archive/, questions.jsonl, tables.jsonl and answers.jsonl (each audited answer's question family under
"family"). The auditors audit half of each family's questions (a question with nothing on file together with its
twin) and half of the table requests, chosen by the sha256 of their ids; the rest are left out. Nothing else leaves
DRAWN.
"""

import hashlib
import json
import os
import shutil
import sys

SHARE = 0.5


def read_jsonl(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as out:
        out.writelines(json.dumps(row, sort_keys=True) + "\n" for row in rows)


def key(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def audited(answers):
    """The ids kept: per family, half of its questions, or of its pairs, by the sha256 of the id (or pair id)."""
    groups = {}
    for a in answers:
        unit = a.get("pair") or a["id"]
        groups.setdefault(a["family"], {}).setdefault(unit, []).append(a["id"])
    keep = set()
    for units in groups.values():
        order = sorted(units, key=key)
        for unit in order[: round(SHARE * len(order))]:
            keep.update(units[unit])
    return keep


def main(drawn, dest):
    if os.path.exists(os.path.join(drawn, "NOT_FINAL")):
        sys.exit("today's drawn archive did not pass its checks")
    with open(os.path.join(drawn, "checks.json"), encoding="utf-8") as fh:
        if not json.load(fh).get("all_pass"):
            sys.exit("today's drawn archive did not pass its checks")
    answers = []
    for row in read_jsonl(os.path.join(drawn, "answers.jsonl")):
        if "slice" in row:
            row["family"] = row.pop("slice")
        answers.append(row)
    keep = audited(answers)
    tables = read_jsonl(os.path.join(drawn, "tables.jsonl"))
    tkeep = set(
        sorted((t["id"] for t in tables), key=key)[: round(SHARE * len(tables))]
    )
    os.makedirs(dest, exist_ok=False)
    shutil.copytree(os.path.join(drawn, "archive"), os.path.join(dest, "archive"))
    questions = [
        q for q in read_jsonl(os.path.join(drawn, "questions.jsonl")) if q["id"] in keep
    ]
    write_jsonl(os.path.join(dest, "questions.jsonl"), questions)
    write_jsonl(
        os.path.join(dest, "answers.jsonl"), [a for a in answers if a["id"] in keep]
    )
    write_jsonl(
        os.path.join(dest, "tables.jsonl"), [t for t in tables if t["id"] in tkeep]
    )
    pdfs = sum(
        1 for f in os.listdir(os.path.join(dest, "archive")) if f.endswith(".pdf")
    )
    print(
        f"today's archive: {pdfs} documents, {len(keep)} audited answers, {len(tkeep)} table requests"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))

"""Split a drawn archive into what the service is given and what only the checking code reads.

Usage: prepare_next.py DRAWN SERVED KEY

SERVED gets the archive (archive/) and the requests (requests/questions_1.jsonl, requests/questions_2.jsonl,
requests/table_requests.jsonl); the checking image keeps the requests in a folder only root can enter.
KEY gets the expected answers (gold.jsonl), the table checks (table_checks.jsonl), the generator's check record
(draw_checks.json, every self-check of this draw with its result) and next.json, which records the page count and
the sha256 of every served file. Nothing else leaves DRAWN.
"""

import hashlib
import json
import os
import shutil
import sys

SERVED_FILES = ("questions_1.jsonl", "questions_2.jsonl", "table_requests.jsonl")
KEY_FILES = ("gold.jsonl", "table_checks.jsonl")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_jsonl(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def main(drawn, served, key):
    if os.path.exists(os.path.join(drawn, "NOT_FINAL")):
        sys.exit("the drawn archive did not pass its checks")
    with open(os.path.join(drawn, "checks.json"), encoding="utf-8") as fh:
        checks = json.load(fh)
    if not checks.get("all_pass"):
        sys.exit("the drawn archive did not pass its checks")
    os.makedirs(served, exist_ok=False)
    os.makedirs(key, exist_ok=False)
    shutil.copytree(os.path.join(drawn, "archive"), os.path.join(served, "archive"))
    os.makedirs(os.path.join(served, "requests"))
    for f in SERVED_FILES:
        shutil.copy(os.path.join(drawn, f), os.path.join(served, "requests", f))
    for f in KEY_FILES:
        shutil.copy(os.path.join(drawn, f), os.path.join(key, f))
    shutil.copy(
        os.path.join(drawn, "checks.json"), os.path.join(key, "draw_checks.json")
    )
    docs = read_jsonl(os.path.join(drawn, "docs.jsonl"))
    served_hashes = {}
    for root, dirs, files in os.walk(served):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(root, f)
            served_hashes[os.path.relpath(p, served)] = sha256(p)
    pdfs = [r for r in served_hashes if r.startswith("archive/") and r.endswith(".pdf")]
    if len(pdfs) != len(docs):
        sys.exit(f"archive holds {len(pdfs)} files for {len(docs)} documents")
    record = {
        "pages": sum(d["pages"] for d in docs),
        "documents": len(docs),
        "questions": sum(
            len(read_jsonl(os.path.join(served, "requests", f)))
            for f in SERVED_FILES[:2]
        ),
        "table_requests": len(
            read_jsonl(os.path.join(served, "requests", "table_requests.jsonl"))
        ),
        "served_sha256": served_hashes,
    }
    with open(os.path.join(key, "next.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=1, sort_keys=True)
    print(
        f"pages {record['pages']}, documents {record['documents']},"
        f" questions {record['questions']}, table requests {record['table_requests']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))

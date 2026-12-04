"""Write the example projects out as folders.

usage: python3 unpack.py examples.json DEST

For each example: DEST/<id>/project/ holds its Python files, DEST/<id>/expected.jsonl holds the
diagnostics ty 1.0.0 reported on it (one JSON object per line: path, line, column, end_line,
end_column, rule, severity and message), and DEST/<id>/exit_status holds ty's exit status.
"""

import json
import os
import sys


def main():
    with open(sys.argv[1], encoding="utf-8") as h:
        rows = json.load(h)
    dest = sys.argv[2]
    for r in rows:
        top = os.path.join(dest, r["id"])
        for rel, text in r["files"].items():
            path = os.path.join(top, "project", *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as h:
                h.write(text)
        with open(os.path.join(top, "expected.jsonl"), "w", encoding="utf-8") as h:
            h.writelines(json.dumps(d, sort_keys=True) + "\n" for d in r["diagnostics"])
        with open(os.path.join(top, "exit_status"), "w", encoding="utf-8") as h:
            h.write(f"{r['exit']}\n")
    print(len(rows), "examples")
    return 0


if __name__ == "__main__":
    sys.exit(main())

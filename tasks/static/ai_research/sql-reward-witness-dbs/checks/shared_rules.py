"""The rule definitions environment/tools/check.py shares with tests/grader/rules.py, compared in source.

check.py carries its own copy of the rules so that it runs on the working machine without the grader; every
definition listed here must be identical (by syntax tree, so comments and blank lines do not count) in both files.

usage: python3 -I shared_rules.py RULES.py CHECK.py
"""

import ast
import sys

SHARED = (
    "MAX_ROWS",
    "MAX_DBS",
    "MAX_INT",
    "MAX_TEXT",
    "QUERY_SECONDS",
    "DB_NAMES",
    "MAX_DB_BYTES",
    "SHUFFLES",
    "ALL_ORDERS",
    "CONFIG",
    "ASSERT_RE",
    "DATE_RE",
    "TS_RE",
    "DEC_RE",
    "DECTYPE_RE",
    "INT_TYPES",
    "_Q",
    "_CTX",
    "_ORDERED",
    "connect",
    "Schema",
    "_valid_date",
    "check_value",
    "check_object",
    "permute",
    "_Watchdog",
    "_num",
    "canon_value",
    "Result",
    "results_match",
    "outer_ordered",
    "_outer_ordered",
    "Database",
    "check_database",
    "_fail",
    "read_outputs",
    "folder_digest",
)


def definitions(path):
    with open(path, encoding="utf-8") as h:
        tree = ast.parse(h.read())
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = ast.dump(node.value)
    return out


def differences(rules_path, check_path):
    a, b = definitions(rules_path), definitions(check_path)
    return [n for n in SHARED if n not in a or n not in b or a[n] != b[n]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    diff = differences(sys.argv[1], sys.argv[2])
    for n in diff:
        print("DIFFERENT " + n)
    print("%d of %d shared definitions differ" % (len(diff), len(SHARED)))
    sys.exit(1 if diff else 0)

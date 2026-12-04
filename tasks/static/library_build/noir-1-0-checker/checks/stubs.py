"""Rewards of simple stand-in checkers on the private packages (needs tests/private).

usage: python checks/stubs.py
Each stand-in sees only the package text, as a delivered checker would.
"""

import collections
import gzip
import json
import os
import re
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
from verifier import score

LET = re.compile(r"^(\s*)let (mut )?([a-z_][a-z0-9_]*)", re.MULTILINE)
FN = re.compile(
    r"^(\s*)(pub(\(crate\))? )?(unconstrained |comptime )?fn ([a-z_][a-z0-9_]*)",
    re.MULTILINE,
)


def diag(sev, path, line, col, msg):
    return {"severity": sev, "file": path, "line": line, "column": col, "message": msg}


def every_let(files):
    out = []
    for path, text in files.items():
        if not path.endswith(".nr"):
            continue
        for m in LET.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            col = len(m.group(1)) + 5 + (4 if m.group(2) else 0)
            out.append(
                diag("warning", path, line, col, f"unused variable {m.group(3)}")
            )
    return out


def first_line_of_fn(files):
    out = []
    for path, text in files.items():
        if not path.endswith(".nr"):
            continue
        for m in FN.finditer(text):
            line = text.count("\n", 0, m.start()) + 2
            out.append(
                diag(
                    "error",
                    path,
                    line,
                    5,
                    "Call to unconstrained function from constrained function is "
                    "unsafe and must be in an unconstrained function or unsafe block",
                )
            )
    return out


def syntax_rules(files):
    """The runtime rules a line scan can see: loops, jumps, mutable globals, oracle placement."""
    out = []
    for path, text in files.items():
        if not path.endswith(".nr"):
            continue
        lines = text.split("\n")
        uncons = False
        for i, ln in enumerate(lines, 1):
            m = FN.match(ln)
            if m:
                uncons = bool(m.group(4) and "unconstrained" in m.group(4))
            s = ln.lstrip()
            col = len(ln) - len(s) + 1
            if s.startswith("while ") and not uncons:
                out.append(
                    diag(
                        "error",
                        path,
                        i,
                        col,
                        "`while` is only allowed in unconstrained functions",
                    )
                )
            if s.startswith("loop") and not uncons:
                out.append(
                    diag(
                        "error",
                        path,
                        i,
                        col,
                        "`loop` is only allowed in unconstrained functions",
                    )
                )
            for kw in ("break", "continue"):
                if re.search(rf"\b{kw};", s) and not uncons:
                    out.append(
                        diag(
                            "error",
                            path,
                            i,
                            ln.index(kw) + 1,
                            f"{kw} is only allowed in unconstrained functions",
                        )
                    )
            if s.startswith("mut global "):
                out.append(
                    diag(
                        "error",
                        path,
                        i,
                        col + 11,
                        "Only `comptime` globals may be mutable",
                    )
                )
            if (
                s.startswith("#[oracle(")
                and i < len(lines)
                and "unconstrained" not in lines[i]
            ):
                out.append(
                    diag(
                        "error",
                        path,
                        i,
                        col,
                        "Usage of the `#[oracle]` function attribute is only "
                        "valid on unconstrained functions",
                    )
                )
    return out


def main():
    with gzip.open(os.path.join(TASK, "tests", "private", "units.jsonl.gz"), "rt") as f:
        units = [json.loads(line) for line in f]
    with open(os.path.join(TASK, "tests", "verifier", "expected.json")) as f:
        expected = json.load(f)["gold"]
    for name, stub in (
        ("every let", every_let),
        ("first line of every fn", first_line_of_fn),
        ("syntax-only runtime rules", syntax_rules),
        ("empty", lambda files: []),
    ):
        fams = {f: score.new_family() for f in score.WEIGHTS}
        for u in units:
            if u["shape"] == "session":
                files = dict(u["package"])
                k = 0
                for s in u["steps"]:
                    if "set" in s:
                        files[s["set"]] = s["text"]
                    elif "delete" in s:
                        files.pop(s["delete"], None)
                    elif s.get("check"):
                        g = u["gold"][k]
                        k += 1
                        score.add_unit(fams["S"], "S", g, stub(files), False, not g)
            else:
                score.add_unit(
                    fams[u["family"]],
                    u["family"],
                    u["gold"],
                    stub(u["package"]),
                    False,
                    u["shape"] == "clean",
                )
        rew, per = score.reward(fams, expected)
        nz = {f: round(v, 3) for f, v in per.items() if v}
        print(f"{name}: reward {rew:.4f} {nz}")
    collections.Counter()


if __name__ == "__main__":
    main()

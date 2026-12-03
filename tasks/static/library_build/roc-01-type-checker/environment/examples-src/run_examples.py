"""Run a checker on every example program and list the ones that differ from the release build.

usage: python3 /app/examples/run_examples.py PROGRAM [NAME ...] [-v]

Each example folder is copied to a new folder and PROGRAM is run there as
`PROGRAM --no-color main.roc`, with a limit of 8 seconds. Its output (both streams) is compared
with what the Roc 0.1.0 release build printed (outputs.json) the way /app/CHECKING.md describes:
the report headers as a multiset, and for the titles with type text, the type text of matching
reports in normal form. With -v, each difference is shown.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
HEADER = re.compile(r"^── ([✗●]) (.+?) ─+ (\S.*)$")
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\S")
TYPED = {
    "type mismatch",
    "missing method",
    "type does not support equality",
    "non exhaustive match",
    "non exhaustive destructure",
}


def blocks(body):
    out, i, n = [], 0, len(body)
    while i < n:
        line = body[i]
        if line.rstrip().endswith(":") and not line.startswith(" "):
            j = i + 1
            if j < n and body[j].strip() == "":
                j += 1
            run = []
            while j < n and body[j].startswith("    ") and body[j].strip():
                run.append(body[j].strip())
                j += 1
            if run and not run[0].startswith("- "):
                out.append(" ".join(run))
            i = j if run else i + 1
        else:
            i += 1
    return out


def is_variable(tok, prev, nxt):
    """A type variable: a lower-case name or `_name`; a bare `_` (a catch-all) is not one."""
    if tok == "_" or not (tok[0].islower() or tok[0] == "_"):
        return False
    return nxt != ":" and prev != "."


def normal(block_list):
    names, out = {}, []
    for b in block_list:
        toks = TOKEN.findall(b)
        res = []
        for k, t in enumerate(toks):
            nxt = toks[k + 1] if k + 1 < len(toks) else ""
            prev = toks[k - 1] if k else ""
            if is_variable(t, prev, nxt):
                names.setdefault(t, f"'{len(names)}")
                t = names[t]
            res.append(t)
        out.append(re.sub(r",(?=[\]\)\}])", "", "".join(res)))
    return out


def reports(text):
    out, cur = [], None
    for line in text.split("\n"):
        m = HEADER.match(line)
        if m:
            cur = [m.group(1), m.group(2), m.group(3), []]
            out.append(cur)
        elif line.startswith("── "):
            cur = None
        elif cur is not None:
            cur[3].append(line)
    return [
        ((mk, t, loc), normal(blocks(body)) if t in TYPED else None)
        for mk, t, loc, body in out
    ]


def run(program, folder):
    top = tempfile.mkdtemp(prefix="ex-")
    try:
        work = os.path.join(top, "p")
        shutil.copytree(folder, work)
        try:
            p = subprocess.run(
                [program, "--no-color", "main.roc"],
                check=False,
                cwd=work,
                capture_output=True,
                timeout=8,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            return None, "over 8 s"
        except OSError as e:
            return None, f"cannot run: {e.strerror}"
        return p.stderr.decode("utf-8", "replace") + "\n" + p.stdout.decode(
            "utf-8", "replace"
        ), ""
    finally:
        shutil.rmtree(top, ignore_errors=True)


def main(argv):
    verbose = "-v" in argv
    args = [a for a in argv if a != "-v"]
    if not args:
        sys.exit(__doc__)
    program = os.path.abspath(args[0])
    with open(os.path.join(HERE, "outputs.json"), encoding="utf-8") as h:
        outputs = json.load(h)
    names = args[1:] or sorted(outputs)
    differ = 0
    for name in names:
        want = reports(outputs[name]["stderr"] + "\n" + outputs[name]["stdout"])
        text, why = run(program, os.path.join(HERE, name))
        if text is None:
            differ += 1
            print(f"{name}: {why}")
            continue
        got = reports(text)
        w, g = Counter(k for k, _ in want), Counter(k for k, _ in got)
        notes = [f"  missing: {k}" for k in sorted((w - g).elements())] + [
            f"  extra:   {k}" for k in sorted((g - w).elements())
        ]
        pool = {}
        for k, t in got:
            pool.setdefault(k, []).append(t)
        for k, t in want:
            if t is None or not pool.get(k):
                continue
            if t in pool[k]:
                pool[k].remove(t)
            else:
                notes.append(
                    f"  types of {k}:\n    want {t}\n    got  {pool[k].pop(0)}"
                )
        if notes:
            differ += 1
            print(name + (":\n" + "\n".join(notes) if verbose else ""))
    print(f"{len(names) - differ} of {len(names)} examples match")
    return 0 if differ == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

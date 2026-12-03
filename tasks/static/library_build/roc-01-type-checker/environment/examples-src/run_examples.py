"""Run a checker on every example program and list the ones that differ from the release build.

usage: python3 /app/examples/run_examples.py PROGRAM [NAME ...] [-v]

Each example folder is copied to a new folder and PROGRAM is run there as
`PROGRAM --no-color main.roc`, with a limit of 8 seconds and 8 MB on each output stream, from a
cleared environment (PATH, HOME, TMPDIR, USER, LANG and TZ only) with a new, empty home and
temporary folder for each run, as the editor runs a checker. Its output is compared with what the
Roc 0.1.0 release build printed (outputs.json) the way /app/CHECKING.md describes: each stream is
read on its own, the report headers are compared as a multiset, and for the titles with type
text, the type text of matching reports in normal form. With -v, each difference is shown. If
PROGRAM's folder changes while an example runs, a warning says so: the editor's copy of the
checker never changes.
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
SUMMARY = re.compile(r"^── \d+ (error|warning)s?( and \d+ (error|warning)s?)? ─")
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\S")
TYPE_SYNTAX = {"where"}
TYPED = {
    "type mismatch",
    "missing method",
    "type does not support equality",
    "non exhaustive match",
    "non exhaustive destructure",
}
LIMIT_SECONDS = 8
OUTPUT_BYTES = 8 << 20
PATH = (
    "/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
)
MAX_WATCHED = 20000


def blocks(body):
    out, i, n = [], 0, len(body)
    while i < n:
        line = body[i]
        if line.rstrip().endswith(":") and line[:1] not in (" ", "\t"):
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
    """A type variable: a lower-case name or `_name`; a bare `_` (a catch-all) and `where` are not."""
    if tok == "_" or tok in TYPE_SYNTAX or not (tok[0].islower() or tok[0] == "_"):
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


def stream_reports(text):
    """[((marker, title, location), types or None)] for the reports in one stream's text."""
    out, cur = [], None
    for line in text.split("\n"):
        line = line.rstrip("\r")
        m = HEADER.match(line)
        if m:
            cur = [m.group(1), m.group(2), m.group(3), []]
            out.append(cur)
        elif SUMMARY.match(line):
            cur = None
        elif cur is not None:
            cur[3].append(line)
    return [
        ((mk, t, loc), normal(blocks(body)) if t in TYPED else None)
        for mk, t, loc, body in out
    ]


def reports(stderr, stdout):
    """The reports of a run: each stream read on its own, standard error's first."""
    return stream_reports(stderr) + stream_reports(stdout)


def snapshot(folder):
    """(path, size, mtime) of everything in folder, or None when it is too large to watch."""
    seen = []
    for dirpath, dirnames, filenames in os.walk(folder):
        for name in dirnames + filenames:
            path = os.path.join(dirpath, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            seen.append((path, st.st_size, st.st_mtime_ns))
            if len(seen) > MAX_WATCHED:
                return None
    return sorted(seen)


def run(program, folder):
    top = tempfile.mkdtemp(prefix="ex-")
    try:
        work = os.path.join(top, "project")
        home = os.path.join(top, "home")
        shutil.copytree(folder, work)
        os.mkdir(home, 0o700)
        env = {
            "PATH": PATH,
            "HOME": home,
            "TMPDIR": home,
            "USER": os.environ.get("USER", "dev"),
            "LANG": "C.UTF-8",
            "TZ": "UTC",
        }
        try:
            p = subprocess.run(
                [program, "--no-color", "main.roc"],
                check=False,
                cwd=work,
                env=env,
                capture_output=True,
                timeout=LIMIT_SECONDS,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            return None, f"over {LIMIT_SECONDS} s"
        except OSError as e:
            return None, f"cannot run: {e.strerror}"
        if len(p.stderr) > OUTPUT_BYTES or len(p.stdout) > OUTPUT_BYTES:
            return None, "over 8 MB of output"
        return (
            p.stderr.decode("utf-8", "replace"),
            p.stdout.decode("utf-8", "replace"),
        ), ""
    finally:
        shutil.rmtree(top, ignore_errors=True)


def main(argv):
    verbose = "-v" in argv
    args = [a for a in argv if a != "-v"]
    if not args:
        sys.exit(__doc__)
    program = os.path.abspath(args[0])
    watched = os.path.dirname(program)
    with open(os.path.join(HERE, "outputs.json"), encoding="utf-8") as h:
        outputs = json.load(h)
    names = args[1:] or sorted(outputs)
    differ = 0
    for name in names:
        want = reports(outputs[name]["stderr"], outputs[name]["stdout"])
        before = snapshot(watched)
        streams, why = run(program, os.path.join(HERE, name))
        after = snapshot(watched)
        if before is not None and before != after:
            print(f"warning: {watched} changed while {name} ran")
        if streams is None:
            differ += 1
            print(f"{name}: {why}")
            continue
        got = reports(*streams)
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

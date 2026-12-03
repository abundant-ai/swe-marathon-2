"""Reading `roc check --no-color` output: report headers, and the type text of the reports that carry it.

A header is a line `── <marker> <title> <dashes> <location>`, where the marker is `✗` (an error)
or `●` (a warning) and the location is `path:line:column` or a bare path. The summary line
(`── 2 errors and 1 warning ──── main.roc`) has no marker and is not a report.

For the titles in TYPED, a report's type text is the list of its blocks: a block is a run of
lines indented by four or more spaces that comes right after a line ending in a colon, with at
most one blank line between them, and whose first line does not start with "- " (a list of
suggestions). Each block is compared in a normal form (normal_types): whitespace removed, a comma
right before a closing bracket removed, and type variables renamed in order of first appearance
across the report's blocks. A type variable is a lower-case name or `_` followed by a name; a bare
`_` (a catch-all in a missing pattern) is not a variable and is kept as it is.
"""

import re

HEADER = re.compile(r"^── ([✗●]) (.+?) ─+ (\S.*)$")
LOCATION = re.compile(r"^(.*):(\d+):(\d+)$")
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\S")

TYPED = {
    "type mismatch",
    "missing method",
    "type does not support equality",
    "non exhaustive match",
    "non exhaustive destructure",
}


def headers_and_bodies(text):
    """[(marker, title, path, line, col, body lines)] in printed order."""
    out = []
    cur = None
    for line in text.split("\n"):
        line = line.rstrip("\r")
        m = HEADER.match(line)
        if m:
            marker, title, loc = m.groups()
            lm = LOCATION.match(loc)
            if lm:
                path, ln, col = lm.group(1), int(lm.group(2)), int(lm.group(3))
            else:
                path, ln, col = loc, 0, 0
            cur = [marker, title, path, ln, col, []]
            out.append(cur)
        elif line.startswith("── "):
            cur = None
        elif cur is not None:
            cur[5].append(line)
    return [tuple(x) for x in out]


def blocks(body):
    out = []
    i, n = 0, len(body)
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
    """A type variable: a lower-case name or `_name`, not a field (`name :`) or method (`.name`)."""
    if tok == "_" or not (tok[0].islower() or tok[0] == "_"):
        return False
    return nxt != ":" and prev != "."


def normal_types(block_list):
    """The blocks of one report in normal form (see the module docstring)."""
    names = {}
    out = []
    for b in block_list:
        toks = TOKEN.findall(b)
        res = []
        for k, t in enumerate(toks):
            nxt = toks[k + 1] if k + 1 < len(toks) else ""
            prev = toks[k - 1] if k > 0 else ""
            if is_variable(t, prev, nxt):
                if t not in names:
                    names[t] = f"'{len(names)}"
                t = names[t]
            res.append(t)
        s = "".join(res)
        s = re.sub(r",(?=[\]\)\}])", "", s)
        out.append(s)
    return out


def reports(text):
    """[{key, types}] for every report in a run's output. key = (marker, title, path, line, col)."""
    out = []
    for marker, title, path, ln, col, body in headers_and_bodies(text):
        key = (marker, title, path, ln, col)
        types = normal_types(blocks(body)) if title in TYPED else None
        out.append({"key": key, "types": types})
    return out

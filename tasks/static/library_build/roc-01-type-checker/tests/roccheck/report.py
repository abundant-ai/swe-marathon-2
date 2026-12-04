"""Reading `roc check --no-color` output: report headers, and the type text of the reports that carry it.

Each output stream is read on its own (reports_of), and the reports of standard error and
standard output are put together afterwards, so text on one stream never runs into a report on
the other.

A header is a line `── <marker> <title> <dashes> <location>`, where the marker is `✗` (an error)
or `●` (a warning) and the location is `path:line:column` or a bare path. The summary line
(`── 2 errors and 1 warning ──── main.roc`) has no marker and is not a report. A report's body is
every line after its header up to the next header or summary line; any other line, whatever it
starts with, is part of the body.

For the titles in TYPED, a report's type text is the list of its blocks: a block is a run of
lines indented by four or more spaces that comes right after an introducing line, with at most one
blank line between them, and whose first line does not start with "- " (a list of suggestions).
An introducing line starts with neither a space nor a tab and its last character is a colon
(nothing, not even a space, after it; a carriage return before the line break is not part of the
line). A block ends at its first blank line or at a line indented by fewer than four spaces.

Each block is compared in a normal form (normal_types): the block is split into tokens (a name, a
run of digits, or any other single character that is not white space), so white space and line
breaks only separate tokens; a comma right before a closing bracket is dropped; type variables are
renamed in order of first appearance across the report's blocks; and the tokens are joined with
one space, so two names apart are never read as one. A type variable is a lower-case name or `_`
followed by a name; a bare `_` (a catch-all in a missing pattern) is not a variable and is kept as
it is, and neither is a word of the type syntax itself (`where`). For the titles in PATTERNS, the
second block is the list of missing patterns, one per line: each line is put in normal form on
its own, so the list keeps where one pattern ends and the next begins.
"""

import re

HEADER = re.compile(r"^── ([✗●]) (.+?) ─+ (\S.*)$")
SUMMARY = re.compile(r"^── \d+ (error|warning)s?( and \d+ (error|warning)s?)? ─")
LOCATION = re.compile(r"^(.*):(\d{1,9}):(\d{1,9})$")
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+|\S")
CLOSING = {"]", ")", "}"}
TYPE_SYNTAX = {"where"}

TYPED = {
    "type mismatch",
    "missing method",
    "type does not support equality",
    "non exhaustive match",
    "non exhaustive destructure",
}
PATTERNS = {"non exhaustive match", "non exhaustive destructure"}
PATTERN_BLOCK = 1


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
        elif SUMMARY.match(line):
            cur = None
        elif cur is not None:
            cur[5].append(line)
    return [tuple(x) for x in out]


def unread_rules(text):
    """Lines that start like a header (`── `) but are neither a header nor a summary line."""
    return [
        line.rstrip("\r")
        for line in text.split("\n")
        if line.startswith("── ")
        and not HEADER.match(line.rstrip("\r"))
        and not SUMMARY.match(line)
    ]


def introduces(line):
    """Whether a line introduces type text: it starts with neither a space nor a tab and its last
    character is a colon."""
    return line.endswith(":") and line[:1] not in (" ", "\t")


def blocks(body):
    """The type text of one report's body: a list of blocks, each a list of its lines without
    their indentation."""
    out = []
    i, n = 0, len(body)
    while i < n:
        if introduces(body[i]):
            j = i + 1
            if j < n and body[j].strip() == "":
                j += 1
            run = []
            while j < n and body[j].startswith("    ") and body[j].strip():
                run.append(body[j].strip())
                j += 1
            if run and not run[0].startswith("- "):
                out.append(run)
            i = j if run else i + 1
        else:
            i += 1
    return out


def suggestions(body):
    """Whether the body holds a list of suggestions (an indented line starting with "- ")."""
    return any(
        line.startswith("    ") and line.strip().startswith("- ") for line in body
    )


def introduces_types(body):
    """Whether the body has a line that could introduce type text."""
    return any(introduces(line) for line in body)


def is_variable(tok, prev, nxt):
    """A type variable: a lower-case name or `_name`, not a field (`name :`), a method (`.name`)
    or a word of the type syntax (`where`)."""
    if tok == "_" or tok in TYPE_SYNTAX or not (tok[0].islower() or tok[0] == "_"):
        return False
    return nxt != ":" and prev != "."


def _normal(text, names):
    """One piece of type text in normal form; names maps the report's type variables so far."""
    toks = TOKEN.findall(text)
    res = []
    for k, t in enumerate(toks):
        nxt = toks[k + 1] if k + 1 < len(toks) else ""
        prev = toks[k - 1] if k > 0 else ""
        if t == "," and nxt in CLOSING:
            continue
        if is_variable(t, prev, nxt):
            if t not in names:
                names[t] = f"'{len(names)}"
            t = names[t]
        res.append(t)
    return " ".join(res)


def normal_types(block_list, patterns=False):
    """The blocks of one report in normal form (see the module docstring). With patterns, the
    block at PATTERN_BLOCK is a list of missing patterns, one per line."""
    names = {}
    out = []
    for i, lines in enumerate(block_list):
        if patterns and i == PATTERN_BLOCK:
            out.append("\n".join(_normal(line, names) for line in lines))
        else:
            out.append(_normal(" ".join(lines), names))
    return out


def reports(text):
    """[{key, types}] for every report in one stream's text. key = (marker, title, path, line, col)."""
    out = []
    for marker, title, path, ln, col, body in headers_and_bodies(text):
        key = (marker, title, path, ln, col)
        types = (
            normal_types(blocks(body), title in PATTERNS) if title in TYPED else None
        )
        out.append({"key": key, "types": types})
    return out


def reports_of(stderr, stdout):
    """The reports of a run: those of standard error, then those of standard output, each stream
    read on its own."""
    return reports(stderr) + reports(stdout)

"""Text a checked project may not share with an example candidate or a code block of the docs.

A checked project is refused when one of its source files
- equals a file of an example candidate (white space aside);
- shares WINDOW_LINES consecutive lines (white space aside) with a candidate or a docs code block;
- or shares a run of TOKEN_RUN tokens with one once names, strings and numbers are replaced by
  placeholders, so a renamed copy is caught too.
"""

import hashlib
import re

WINDOW_LINES = 4
TOKEN_RUN = 30

_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_TOKEN = re.compile(
    r"[A-Za-z_$][\w$]*|\d[\w.]*|'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"|`(?:\\.|[^`\\])*`|\S"
)
# Names kept as they are: the language's keywords and the built-in type names.
_KEEP = {
    "async",
    "await",
    "break",
    "case",
    "catch",
    "class",
    "const",
    "continue",
    "debugger",
    "declare",
    "default",
    "delete",
    "do",
    "else",
    "enum",
    "export",
    "extends",
    "false",
    "finally",
    "for",
    "from",
    "function",
    "hook",
    "component",
    "if",
    "implements",
    "import",
    "in",
    "instanceof",
    "interface",
    "let",
    "match",
    "module",
    "new",
    "null",
    "of",
    "opaque",
    "renders",
    "return",
    "static",
    "super",
    "switch",
    "this",
    "throw",
    "true",
    "try",
    "type",
    "typeof",
    "var",
    "void",
    "while",
    "with",
    "yield",
    "as",
    "keyof",
    "any",
    "mixed",
    "empty",
    "number",
    "string",
    "boolean",
    "bigint",
    "symbol",
    "Array",
    "ReadonlyArray",
    "Object",
    "Function",
    "Promise",
    "React",
    "Map",
    "Set",
    "$ReadOnly",
    "$Keys",
    "$Values",
    "$Exact",
    "Partial",
    "Required",
    "Readonly",
    "NonNullable",
    "Class",
}


def norm_lines(text):
    return [re.sub(r"\s+", "", ln) for ln in text.splitlines() if ln.strip()]


def windows(lines, k=WINDOW_LINES):
    return {tuple(lines[i : i + k]) for i in range(len(lines) - k + 1)}


def tokens(text):
    out = []
    for t in _TOKEN.findall(_COMMENT.sub(" ", text)):
        if t[0].isalpha() or t[0] in "_$":
            out.append(t if t in _KEEP else "I")
        elif t[0].isdigit():
            out.append("N")
        elif t[0] in "'\"`":
            out.append("S")
        else:
            out.append(t)
    return out


def token_runs(text, k=TOKEN_RUN):
    toks = tokens(text)
    return {
        hashlib.blake2b(" ".join(toks[i : i + k]).encode(), digest_size=8).digest()
        for i in range(len(toks) - k + 1)
    }


def docs_blocks(text):
    """The fenced code blocks of one documentation page."""
    return [
        m.group(1)
        for m in re.finditer(r"^```[^\n]*\n(.*?)^```", text, re.MULTILINE | re.DOTALL)
    ]


class Index:
    """The files, line windows and token runs of the texts a checked project may not share."""

    def __init__(self, candidate_files, blocks):
        self.files, self.windows, self.runs = set(), set(), set()
        for text in candidate_files:
            lines = norm_lines(text)
            self.files.add("\n".join(lines))
            self.windows |= windows(lines)
            self.runs |= token_runs(text)
        for text in blocks:
            self.windows |= windows(norm_lines(text))
            self.runs |= token_runs(text)

    def clash(self, files):
        """Why the project shares text it may not, or None."""
        for path, text in files.items():
            if path == ".flowconfig":
                continue
            lines = norm_lines(text)
            if "\n".join(lines) in self.files:
                return "shares a whole file with an example"
            if windows(lines) & self.windows:
                return "shares four lines with an example or a docs code block"
            if token_runs(text) & self.runs:
                return (
                    "shares a renamed run of code with an example or a docs code block"
                )
        return None

"""Kinds of syntax slips, and the core-subset constructs a script uses.

The kind of a syntax error is read from the first message of the first parse error Flow printed:
- eof: the input ends too early (a missing closing brace, bracket or parenthesis);
- string: an unterminated string or another character the tokenizer rejects;
- keyword: a keyword where it cannot stand (a stray `let` or `return`, for example);
- token: any other unexpected or missing token.
The checked syntax slips use only kinds and constructs that the examples show.
"""

import json
import re

KINDS = ("eof", "string", "keyword", "token")
KEYWORDS = [
    "break",
    "case",
    "catch",
    "class",
    "const",
    "continue",
    "debugger",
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
    "function",
    "if",
    "import",
    "in",
    "instanceof",
    "let",
    "new",
    "null",
    "return",
    "super",
    "switch",
    "this",
    "throw",
    "true",
    "try",
    "typeof",
    "var",
    "void",
    "while",
    "with",
    "yield",
]

CONSTRUCTS = {
    "let": re.compile(r"\blet\s"),
    "const": re.compile(r"\bconst\s"),
    "function": re.compile(r"\bfunction\s"),
    "type-alias": re.compile(r"^\s*(export\s+)?type\s+\w+", re.MULTILINE),
    "if": re.compile(r"\bif\s*\("),
    "for": re.compile(r"\bfor\s*\("),
    "while": re.compile(r"\bwhile\s*\("),
    "return": re.compile(r"\breturn\b"),  # anti-cheat-ok: a JS keyword, not a library
    "import": re.compile(r"^\s*import\s", re.MULTILINE),
    "export": re.compile(r"^\s*export\s", re.MULTILINE),
    "tuple-annotation": re.compile(r":\s*\["),
    "object-annotation": re.compile(r":\s*\{"),
    "array-annotation": re.compile(r"\bArray<|\w\[\]"),
    "literal-annotation": re.compile(r":\s*('|\"|-?\d|true\b|false\b)"),
}


def slip_kind(stdout):
    """The kind of the first parse error of a full-check JSON output, or None without one."""
    try:
        data = json.loads(stdout)
    except (ValueError, TypeError, RecursionError):
        return None
    errors = data.get("errors") if isinstance(data, dict) else None
    for e in errors if isinstance(errors, list) else []:
        if not isinstance(e, dict) or e.get("kind") != "parse":
            continue
        msg = e.get("message") or []
        descr = msg[0].get("descr", "") if msg and isinstance(msg[0], dict) else ""
        if "end of input" in descr:
            return "eof"
        if "ILLEGAL" in descr or "nterminated" in descr:
            return "string"
        m = re.match(r"Unexpected token `(\w+)`", descr)
        if (
            (m and m.group(1) in KEYWORDS)
            or "Illegal return" in descr
            or "keyword" in descr
            or "reserved word" in descr
        ):
            return "keyword"
        return "token"
    return None


# Docblock pragmas (`@flow strict`, `@noflow`, `@jsx`, ...) in a project's comments.
PRAGMA = re.compile(
    r"(?<![\w@])@(noflow|flow(?:[ \t]+strict(?:-local)?)?|jsx(?:Runtime|ImportSource|Frag)?"
    r"|format|noformat|providesModule|preventMunge|generated)\b"
)


def pragmas(files):
    """The pragmas the comments of a project's source files use."""
    found = set()
    for path, text in files.items():
        if path == ".flowconfig":
            continue
        for m in re.finditer(r"/\*.*?\*/|//[^\n]*", text, re.DOTALL):
            for p in PRAGMA.finditer(m.group(0)):
                found.add(re.sub(r"\s+", " ", p.group(1)))
    return found


def constructs(files):
    """The core-subset constructs a project's source files use."""
    text = "\n".join(t for p, t in files.items() if p != ".flowconfig")
    return {name for name, rx in CONSTRUCTS.items() if rx.search(text)}

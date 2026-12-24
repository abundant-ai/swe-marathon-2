"""Gate: every message the shipped guide quotes as what the build prints is one the build prints.

A quote counts as a message when it stands in double quotes, in ``…``, or in a single-backtick
span that reads as text (words, not code), in a sentence that says a command fails, errors,
rejects, denies, reports, warns or surfaces something, or gives what you get otherwise.
Placeholders in it match any text: `…`, `<name>`, `{x}`, and a backquoted single token such as
`fn`, `Ns::Fn` or `?x`. A backquoted span with a space in it, such as `def cedar`, stays literal.
The quote passes when some recorded answer of the release build holds it, or when
`quoted_unreachable.json` lists it with the reason no case can hold it. Anything else is printed
and fails the gate.

Usage: python3 -I quoted_messages.py --docs DOCS --gold REF.json [--allow quoted_unreachable.json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

CONTEXT = re.compile(
    r"\b(fails?|failing|errors?|rejects?|rejected|reports?|reported|warns?|warning|surfaces? as|"
    r"message|prints?|says|reads|denies|diagnostic|otherwise|violations?|you get|so does)\b",
    re.IGNORECASE,
)


def quotes(s: str) -> list[str]:
    """The double-quoted spans outside code, and the ``…`` code spans that start with a letter."""
    out, opened, i = [], None, 0
    while i < len(s):
        if s[i] == "`":
            j = i
            while j < len(s) and s[j] == "`":
                j += 1
            close = s.find(s[i:j], j)
            if close == -1:
                i = j
                continue
            span = s[j:close]
            doubled = j - i == 2 and span[:1].isalpha()
            textual = j - i == 1 and TEXTUAL.match(span) is not None
            if opened is None and (doubled or textual):
                out.append(span)
            i = close + (j - i)
            continue
        if s[i] == '"':
            if opened is None:
                opened = i + 1
            else:
                out.append(s[opened:i])
                opened = None
        i += 1
    return [q.strip() for q in out if 12 <= len(q.strip()) <= 240]


# A single-backtick span read as a message: words with spaces, no code punctuation.
TEXTUAL = re.compile(r"^[A-Za-z][A-Za-z0-9 ,'`.:_-]*\s[A-Za-z0-9 ,'`.:_-]{8,}$")
HOLE = re.compile(r"`[^`\s]*`|<[^>]*>|\{[^}]*\}|…|\.\.\.")


def sentences(text: str):
    """Paragraph-wise sentences, fenced code dropped."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    for para in re.split(r"\n\s*\n", text):
        flat = " ".join(para.split())
        yield from re.split(r"(?<=[.;:])\s+(?=[A-Z(])", flat)


def pattern(quote: str) -> re.Pattern:
    quote = re.sub(r"\s*(…|\.\.\.)\s*[;,.]?", "…", quote)
    parts, last = [], 0
    for m in HOLE.finditer(quote):
        parts.append(re.escape(quote[last : m.start()]))
        parts.append(r".{0,200}?")
        last = m.end()
    parts.append(re.escape(quote[last:].rstrip(".")))
    return re.compile("".join(parts), re.DOTALL)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--docs", type=Path, required=True)
    ap.add_argument("--gold", type=Path, required=True)
    ap.add_argument(
        "--allow",
        type=Path,
        default=Path(__file__).with_name("quoted_unreachable.json"),
    )
    a = ap.parse_args()
    allow = json.loads(a.allow.read_text()) if a.allow.is_file() else {}
    answers = [c["runs"][0]["norm"] for c in json.loads(a.gold.read_text()).values()]
    found, missing, allowed = 0, [], 0
    for path in sorted((a.docs / "guide").glob("*.md")):
        for s in sentences(path.read_text(encoding="utf-8")):
            if not CONTEXT.search(s):
                continue
            for quote in quotes(s):
                if len(re.sub(HOLE, "", quote).strip()) < 10:
                    continue
                rx = pattern(quote)
                if any(rx.search(ans) for ans in answers):
                    found += 1
                elif quote in allow:
                    allowed += 1
                else:
                    missing.append({"file": path.name, "quote": quote})
    print(
        json.dumps(
            {
                "held_by_answers": found,
                "listed_unreachable": allowed,
                "unmatched": len(missing),
            }
        )
    )
    for item in missing:
        print("UNMATCHED", item["file"], "|", item["quote"])
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())

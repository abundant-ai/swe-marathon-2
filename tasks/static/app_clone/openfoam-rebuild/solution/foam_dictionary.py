#!/usr/bin/env python3
"""Read or update a top-level scalar entry in an ASCII OpenFOAM dictionary."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TOKEN = re.compile(
    r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|[{};]|[^\s{};"/]+|/', re.DOTALL
)


def entry_span(text: str, key: str) -> tuple[int, int, int, int]:
    """Locate a top-level scalar entry while ignoring comments and nested dictionaries.

    Args:
        text: Original dictionary text.
        key: Exact top-level entry name.
    Returns:
        Start of key, start and end of value, and end of the semicolon.
    Raises:
        ValueError: The entry is missing or is not a scalar.
    """
    depth = 0
    tokens = [m for m in TOKEN.finditer(text) if not m[0].startswith(("//", "/*"))]
    for i, token in enumerate(tokens):
        if token[0] == "{":
            depth += 1
        elif token[0] == "}":
            depth -= 1
        elif depth == 0 and token[0] == key and i + 2 < len(tokens):
            value, end = tokens[i + 1 : i + 3]
            if end[0] == ";" and value[0] not in {"{", "}", ";"}:
                return token.start(), value.start(), value.end(), end.end()
    raise ValueError(f"no top-level scalar entry named {key}")


def main(argv: list[str]) -> int:
    """Run the supported entry-query and edit operations.

    Args:
        argv: Command arguments following the executable name.
    Returns:
        Zero on success, one if the entry cannot be read or edited.
    """
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("dictionary", type=Path)
    parser.add_argument("-entry", required=True)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("-value", action="store_true")
    actions.add_argument("-set", dest="new_value")
    actions.add_argument("-remove", action="store_true")
    options = parser.parse_args(argv)
    try:
        text = options.dictionary.read_text()
        start, begin, end, stop = entry_span(text, options.entry)
        if options.value:
            print(text[begin:end])
        elif options.remove:
            options.dictionary.write_text(text[:start] + text[stop:])
        else:
            options.dictionary.write_text(text[:begin] + options.new_value + text[end:])
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""Reading what a checker run printed.

A run's standard output is one JSON object per line. Every object needs "path" (a string),
"line" and "column" (whole numbers, 1 or more) and "rule" (a string); other keys are allowed
and not read. Blank lines are skipped. The exit status is 1 when at least one diagnostic was
printed and 0 when none was. Anything else makes the run a failed run.
"""

import json

MAX_OUTPUT_BYTES = 16 << 20
MAX_DIAGNOSTICS = 100_000


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def parse(data, exit_code):
    """(diagnostics, why). diagnostics is a sorted list of (path, line, column, rule) tuples,
    or None for a failed run, with `why` saying what was wrong."""
    if exit_code not in (0, 1):
        return None, f"exit status {exit_code}"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "output is not UTF-8"
    out = []
    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            return None, f"line {n} is not a JSON object"
        if not isinstance(obj, dict):
            return None, f"line {n} is not a JSON object"
        path, ln, col, rule = (
            obj.get("path"),
            obj.get("line"),
            obj.get("column"),
            obj.get("rule"),
        )
        if (
            not isinstance(path, str)
            or not isinstance(rule, str)
            or not _whole(ln)
            or not _whole(col)
        ):
            return (
                None,
                f"line {n} lacks a string path and rule or whole line and column",
            )
        out.append((path, ln, col, rule))
        if len(out) > MAX_DIAGNOSTICS:
            return None, "too many diagnostics"
    if (exit_code == 1) != bool(out):
        return None, f"exit status {exit_code} with {len(out)} diagnostics"
    out.sort()
    return out, ""

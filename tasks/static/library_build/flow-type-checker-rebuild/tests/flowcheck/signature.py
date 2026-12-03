"""What is compared of one `full-check --json` run.

A run's signature is its `passed` value, its exit status, and the sorted list (a multiset) of its
errors of level "error", each as (sorted error codes, primary path, start line, start column, end
line, end column). The primary location is the first message part's `loc`; a message part that
has no `loc` but carries `path`, `line`, `start`, `endline` and `end` gives the same values that
way. Message text, the other locations, warnings and the order of the errors are not part of it.

The whole output is read as one JSON document. It has no signature (None) when:
- it is longer than MAX_OUTPUT_BYTES, is not UTF-8, or is not one JSON document (anything but
  white space before or after the document counts);
- it is nested too deeply to read;
- `passed` is not true or false, or `errors` is not a list;
- an error's `error_codes` is present and is not a list of strings, or a line or column is
  present and is not a whole number (true, false and 1.0 are not whole numbers here);
- it lists more than MAX_ERRORS errors, or names a path longer than MAX_PATH characters.
"""

import json

MAX_OUTPUT_BYTES = 16 << 20
MAX_ERRORS = 5000
MAX_PATH = 1024

_NO_LOCATION = ("", None, None, None, None)


class _Malformed(Exception):
    pass


def _whole(value):
    if type(value) is not int:
        raise _Malformed
    return value


def _path(value):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > MAX_PATH:
        raise _Malformed
    return value


def _codes(err):
    if "error_codes" not in err or err["error_codes"] is None:
        return []
    codes = err["error_codes"]
    if not isinstance(codes, list) or not all(isinstance(c, str) for c in codes):
        raise _Malformed
    return sorted(codes)


def _location(err):
    msg = err.get("message")
    if not isinstance(msg, list) or not msg or not isinstance(msg[0], dict):
        return _NO_LOCATION
    first = msg[0]
    loc = first.get("loc")
    if loc is not None:
        if not isinstance(loc, dict):
            raise _Malformed
        s, t = loc.get("start"), loc.get("end")
        if not isinstance(s, dict) or not isinstance(t, dict):
            raise _Malformed
        return (
            _path(loc.get("source")),
            _whole(s.get("line")),
            _whole(s.get("column")),
            _whole(t.get("line")),
            _whole(t.get("column")),
        )
    if "path" in first:
        return (
            _path(first.get("path")),
            _whole(first.get("line")),
            _whole(first.get("start")),
            _whole(first.get("endline")),
            _whole(first.get("end")),
        )
    return _NO_LOCATION


def signature(stdout, exit_status):
    """The signature of one run, or None when its output is not full-check JSON as above.
    `stdout` is the whole output, as bytes or as text."""
    if isinstance(stdout, (bytes, bytearray)):
        if len(stdout) > MAX_OUTPUT_BYTES:
            return None
        try:
            stdout = bytes(stdout).decode("utf-8")
        except UnicodeDecodeError:
            return None
    elif len(stdout) > MAX_OUTPUT_BYTES:
        return None
    try:
        data = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("errors"), list):
        return None
    if type(data.get("passed")) is not bool or len(data["errors"]) > MAX_ERRORS:
        return None
    errors = []
    try:
        for e in data["errors"]:
            if not isinstance(e, dict) or e.get("level") != "error":
                continue
            errors.append([_codes(e), *_location(e)])
    except _Malformed:
        return None
    errors.sort(key=lambda x: json.dumps(x))
    return {"passed": data["passed"], "exit": exit_status, "errors": errors}


def describe(err):
    codes = ",".join(err[0]) or "(no code)"
    return f"{codes} at {err[1]}:{err[2]}:{err[3]}-{err[4]}:{err[5]}"

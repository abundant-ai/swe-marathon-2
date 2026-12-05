"""What is compared of one `full-check --json` run.

A run's signature is its `passed` value, its exit status, and the sorted list (a multiset) of its
errors of level "error", each as (sorted error codes, primary path, start line, start column, end
line, end column). The primary location is the `loc` of the error's first message part; an error
whose first message part has no `loc` has no primary location (an empty path and no numbers).
Message text, the other locations, warnings and the order of the errors are not part of it.

The whole output is read as one strict JSON document (RFC 8259). It has no signature (None) when:
- it is longer than MAX_OUTPUT_BYTES (16,000,000 bytes), is not UTF-8, or is not one JSON document
  (anything but JSON white space before or after the document counts);
- it holds NaN, Infinity or -Infinity, or an object that repeats a key;
- `passed` is not true or false, or `errors` is not a list;
- an entry of `errors` is not an object with a string `level` (a diagnostic);
- an error of level "error" has no `error_codes` list of strings (an empty list where Flow names
  no code; null or a missing list is not one), or a `loc` whose `source` is not a string or whose
  lines and columns are not JSON integers (true, false, 1.0 and 1e0 are not).
Entries of `errors` whose level is not "error" are not compared beyond that.

The reader has no nesting or number-size limit of its own: a document nested deeper than the C
decoder's recursion limit is read again by an iterative reader with the same grammar, and an
integer too long to convert is kept as its digits in an object that is neither a string nor a
number (it matters only where a string or an integer is compared, and there it is refused).
"""

import json
import json.decoder
import json.scanner

MAX_OUTPUT_BYTES = 16_000_000

_NO_LOCATION = ("", None, None, None, None)
_WS = json.decoder.WHITESPACE
_NUMBER = json.scanner.NUMBER_RE
_scanstring = json.decoder.scanstring


class _Malformed(Exception):
    pass


class _LongInteger:
    """A JSON integer too long for int(): valid JSON, kept as its digits. It is not a string and
    not a number, so it is never accepted where a string or an integer is compared, and never
    equal to one."""

    __slots__ = ("digits",)

    def __init__(self, digits):
        self.digits = digits

    def __eq__(self, other):
        return isinstance(other, _LongInteger) and other.digits == self.digits

    def __hash__(self):
        return hash(("_LongInteger", self.digits))


def _no_constant(name):
    raise _Malformed(f"{name} is not JSON")


def _integer(digits):
    try:
        return int(digits)
    except ValueError:
        return _LongInteger(digits)


def _unique_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise _Malformed(f"the key {key!r} is repeated")
        out[key] = value
    return out


def _key(s, i):
    """The object key starting at s[i] (a string, then a colon): (key, index of its value)."""
    if s[i : i + 1] != '"':
        raise ValueError("an object key must be a string")
    key, i = _scanstring(s, i + 1, True)
    i = _WS.match(s, i).end()
    if s[i : i + 1] != ":":
        raise ValueError("a key must be followed by a colon")
    return key, _WS.match(s, i + 1).end()


def _read_iterative(s):
    """The same strict JSON grammar as parse()'s fast path, read with an explicit stack."""
    n = len(s)
    stack = []  # [list, items] or [dict, members, key]
    i = _WS.match(s, 0).end()
    while True:
        # a value starts at s[i]
        if i >= n:
            raise ValueError("a value is missing")
        c = s[i]
        if c == "{":
            i = _WS.match(s, i + 1).end()
            if s[i : i + 1] == "}":
                value, i = {}, i + 1
            else:
                key, i = _key(s, i)
                stack.append([dict, {}, key])
                continue
        elif c == "[":
            i = _WS.match(s, i + 1).end()
            if s[i : i + 1] == "]":
                value, i = [], i + 1
            else:
                stack.append([list, []])
                continue
        elif c == '"':
            value, i = _scanstring(s, i + 1, True)
        elif s.startswith("true", i):
            value, i = True, i + 4
        elif s.startswith("false", i):
            value, i = False, i + 5
        elif s.startswith("null", i):
            value, i = None, i + 4
        else:
            m = _NUMBER.match(s, i)
            if m is None:
                raise ValueError(f"no JSON value at {i}")
            integer, frac, exp = m.groups()
            if frac or exp:
                value = float(integer + (frac or "") + (exp or ""))
            else:
                value = _integer(integer)
            i = m.end()
        # the value is complete: put it in its container, then read what follows it
        while True:
            if not stack:
                if _WS.match(s, i).end() != n:
                    raise ValueError("data after the document")
                return value
            top = stack[-1]
            if top[0] is list:
                top[1].append(value)
            else:
                if top[2] in top[1]:
                    raise ValueError(f"the key {top[2]!r} is repeated")
                top[1][top[2]] = value
            i = _WS.match(s, i).end()
            c = s[i : i + 1]
            if c == ",":
                i = _WS.match(s, i + 1).end()
                if top[0] is dict:
                    top[2], i = _key(s, i)
                break
            if c == ("]" if top[0] is list else "}"):
                stack.pop()
                value, i = top[1], i + 1
                continue
            raise ValueError(f"unexpected {c!r} at {i}")


def parse(text):
    """The one strict JSON document `text` holds, or raises ValueError. Integers too long for
    int() come back as their digits (_LongInteger)."""
    try:
        try:
            return json.loads(
                text,
                parse_constant=_no_constant,
                object_pairs_hook=_unique_keys,
                parse_int=_integer,
            )
        except RecursionError:
            return _read_iterative(text)
    except _Malformed as e:
        raise ValueError(str(e)) from None


def _whole(value):
    if type(value) is not int:
        raise _Malformed
    return value


def _path(value):
    if value is None:
        return ""
    if type(value) is not str:
        raise _Malformed
    return value


def _codes(err):
    codes = err.get("error_codes")
    if type(codes) is not list or not all(type(c) is str for c in codes):
        raise _Malformed
    return sorted(codes)


def _location(err):
    msg = err.get("message")
    if not isinstance(msg, list) or not msg or not isinstance(msg[0], dict):
        return _NO_LOCATION
    loc = msg[0].get("loc")
    if loc is None:
        return _NO_LOCATION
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
    elif len(stdout.encode("utf-8", "surrogatepass")) > MAX_OUTPUT_BYTES:
        return None
    try:
        data = parse(stdout)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("errors"), list):
        return None
    if type(data.get("passed")) is not bool:
        return None
    errors = []
    try:
        for e in data["errors"]:
            if not isinstance(e, dict) or type(e.get("level")) is not str:
                raise _Malformed
            if e["level"] != "error":
                continue
            errors.append([_codes(e), *_location(e)])
    except _Malformed:
        return None
    errors.sort(key=lambda x: json.dumps(x))
    return {"passed": data["passed"], "exit": exit_status, "errors": errors}


def describe(err):
    codes = ",".join(err[0]) or "(no code)"
    return f"{codes} at {err[1]}:{err[2]}:{err[3]}-{err[4]}:{err[5]}"

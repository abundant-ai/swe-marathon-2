"""What is compared of one `full-check --json` run.

A run's signature is its `passed` value, its exit status, and the sorted list (a multiset) of its
errors of level "error", each as (sorted error codes, primary path, start line, start column, end
line, end column). The primary location is the first message part's `loc`; a message part that
has no `loc` but carries `path`, `line`, `start`, `endline` and `end` gives the same values that
way. Message text, the other locations, warnings and the order of the errors are not part of it.
"""

import json


def signature(stdout, exit_status):
    """The signature of one run, or None when stdout is not full-check JSON."""
    try:
        data = json.loads(stdout)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("errors"), list):
        return None
    errors = []
    for e in data["errors"]:
        if not isinstance(e, dict) or e.get("level") != "error":
            continue
        codes = e.get("error_codes") or []
        if not isinstance(codes, list):
            codes = [codes]
        msg = e.get("message") or []
        first = (
            msg[0] if isinstance(msg, list) and msg and isinstance(msg[0], dict) else {}
        )
        loc = first.get("loc")
        if isinstance(loc, dict):
            s = loc.get("start") if isinstance(loc.get("start"), dict) else {}
            t = loc.get("end") if isinstance(loc.get("end"), dict) else {}
            errors.append(
                [
                    sorted(str(c) for c in codes),
                    str(loc.get("source") or ""),
                    s.get("line"),
                    s.get("column"),
                    t.get("line"),
                    t.get("column"),
                ]
            )
        elif "path" in first:
            errors.append(
                [
                    sorted(str(c) for c in codes),
                    str(first.get("path") or ""),
                    first.get("line"),
                    first.get("start"),
                    first.get("endline"),
                    first.get("end"),
                ]
            )
        else:
            errors.append([sorted(str(c) for c in codes), "", None, None, None, None])
    errors.sort(key=lambda x: json.dumps(x))
    return {"passed": data.get("passed"), "exit": exit_status, "errors": errors}


def describe(err):
    codes = ",".join(err[0]) or "(no code)"
    return f"{codes} at {err[1]}:{err[2]}:{err[3]}-{err[4]}:{err[5]}"

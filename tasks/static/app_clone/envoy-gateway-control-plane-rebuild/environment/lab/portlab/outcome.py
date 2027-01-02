"""The compared form of a request's outcome.

Compared: the status code (or how the connection ended), which backend answered, the method, path,
host and headers the backend received, the response headers, the body of any answer that did not
come from a backend, the certificate the client was shown, and how many times each backend received
the request. Never compared: x-request-id and the lab's own x-lab-rid, date and
x-envoy-upstream-service-time; a Retry-After value is reduced to whether it is a whole number of
seconds; Expires and Max-Age are dropped from Set-Cookie.
"""

import re

DROP_SEEN = {"x-request-id", "x-lab-rid"}
DROP_RESP = {"date", "x-envoy-upstream-service-time", "x-request-id"}


def _cookie(value):
    parts = [p.strip() for p in value.split(";")]
    keep = [parts[0]]
    for p in parts[1:]:
        name = p.split("=", 1)[0].strip().lower()
        if name in ("expires", "max-age"):
            continue
        keep.append(p)
    return "; ".join(keep)


def response_headers(pairs):
    out = []
    for name, value in pairs or []:
        if name in DROP_RESP:
            continue
        if name == "retry-after":
            value = "<seconds>" if re.fullmatch(r"\d+", value) else value
        elif name == "set-cookie":
            value = _cookie(value)
        out.append([name, value])
    return sorted(out)


def normal(outcome, arrivals=None):
    seen = outcome.get("seen")
    if seen is not None:
        seen = {
            "method": seen["method"],
            "path": seen["path"],
            "host": seen["host"],
            "headers": sorted(
                [k, v] for k, v in seen["headers"].items() if k not in DROP_SEEN
            ),
        }
    return {
        "code": outcome.get("code"),
        "backend": outcome.get("backend"),
        "seen": seen,
        "resp": None
        if outcome.get("resp") is None
        else response_headers(outcome["resp"]),
        "body": outcome.get("body"),
        "cert": outcome.get("cert"),
        "arrivals": dict(sorted((arrivals or {}).items())),
    }


def differences(a, b):
    """Names of the compared fields in which two normal forms differ."""
    return [
        k
        for k in ("code", "backend", "seen", "resp", "body", "cert", "arrivals")
        if a.get(k) != b.get(k)
    ]

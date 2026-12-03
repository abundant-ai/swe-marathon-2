"""Expected results: how a recorded session or validate call becomes the units the check compares.

The same functions turn a candidate's session into units, so the expected and observed units are
built by one code path; only the bucket labels differ in origin (the expected run labels its own
buckets, a candidate's buckets are mapped onto those labels).
"""

import json
import re

from . import canon

PARSE_PATTERNS = [
    re.compile(p)
    for p in (
        r"\bat line \d+, column \d+",
        r"[Ss]yntax error",
        r"\bUnexpected (token|end|character|word|\"|')",
        r"Nested mappings are not allowed",
        r"Implicit (map )?keys? ",
        r"must start at the same column",
        r"Missing closing",
        r"Map keys must be unique",
        r"Tabs are not allowed",
        r"YAML(Parse|Syntax)Error",
        r"Invalid (escape|indentation)",
        r"[Uu]nterminated",
        r"I was expecting",
        r"(?i)could not parse",
        r"(?i)failed to parse",
    )
]


def is_parse_message(msg):
    return isinstance(msg, str) and any(p.search(msg) for p in PARSE_PATTERNS)


def parse_class(klass, canonical):
    if klass == "parse":
        return True
    return any(is_parse_message(e[3]) for e in (canonical or {}).get("errors") or [])


def dump_profile(prof):
    return {
        name: {
            "receivers": sorted(p["receivers"]),
            "reasons": sorted(p["reasons"]),
            "objects": sorted([list(o) for o in p["objects"]]),
        }
        for name, p in prof.items()
    }


def load_profile(data):
    return {
        name: {
            "receivers": set(p["receivers"]),
            "reasons": set(p["reasons"]),
            "objects": {tuple(o) for o in p["objects"]},
        }
        for name, p in data.items()
    }


def text(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def has_unmatched(obj):
    return '"X:' in text(obj)


# ----- per family: record -> {unit id: canonical text} --------------------------------------------


def p1c_units(rec, lab):
    out = {}
    for name, conn in (rec.get("conns") or {}).items():
        caps = conn.get("captures") or []
        if caps:
            out[name] = text(canon.identity_state(conn, caps[0], lab))
    return out


def p1c_union(unit_text):
    return text(json.loads(unit_text)["union"])


def p3_units(rec, lab):
    out = {}
    for name, conn in (rec.get("conns") or {}).items():
        for i, w in enumerate(canon.windows(conn, lab)):
            out[f"{name}#{i}"] = canon.canon_window_text(w)
    return out


def p4_units(rec, table, columns):
    """{'row|column': [token when the row first arrived, token at the last barrier]}."""
    out = {}
    conn = next(iter((rec.get("conns") or {}).values()), None)
    caps = [canon.cell_tokens(c, table) for c in ((conn or {}).get("captures") or [])]
    if not caps:
        return out
    first = {}
    for tokens in caps:
        for oid, cells in tokens.items():
            first.setdefault(oid, cells)
    last = caps[-1]
    for oid in sorted(set(first) | set(last)):
        for col in columns:
            out[f"{oid}|{col}"] = text(
                [first.get(oid, {}).get(col), last.get(oid, {}).get(col)]
            )
    return out


def session_units(family, case, rec, lab):
    if family == "p1c":
        return p1c_units(rec, lab)
    if family == "p3":
        return p3_units(rec, lab)
    if family == "p4":
        return p4_units(rec, case["table"], case["columns"])
    raise ValueError(family)

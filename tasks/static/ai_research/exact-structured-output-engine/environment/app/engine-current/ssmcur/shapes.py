"""Schema loading for the current engine: every schema is reduced to one "shape" dictionary."""

import json

KNOWN = (
    "type",
    "enum",
    "const",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "prefixItems",
    "minItems",
    "maxItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
)


class Compiled:
    def __init__(self, text):
        self.doc = json.loads(text)
        self.depth = 0
        self.root = shape_of(self, self.doc)


def pointer(doc, ref):
    if not ref.startswith("#"):
        return True
    cur = doc
    for tok in ref[1:].split("/")[1:]:
        tok = tok.replace("~1", "/").replace("~0", "~")
        cur = cur[int(tok)] if isinstance(cur, list) else cur.get(tok, True)
    return cur


def shape_of(c, s):
    """The shape of a schema: allOf is merged key by key, anyOf and oneOf use their first branch, and
    references are followed from the document root, three levels deep at most."""
    if s is True or s is None:
        return {}
    if s is False:
        return {"types": ()}
    out = {}
    if "$ref" in s and c.depth < 3:
        c.depth += 1
        try:
            out.update(shape_of(c, pointer(c.doc, s["$ref"])))
        finally:
            c.depth -= 1
    for part in s.get("allOf", []):
        out.update(shape_of(c, part))
    for k in ("anyOf", "oneOf"):
        if s.get(k):
            out.update(shape_of(c, s[k][0]))
    for k in KNOWN:
        if k in s:
            out[k] = s[k]
    if "type" in out:
        t = out.pop("type")
        out["types"] = tuple(t) if isinstance(t, list) else (t,)
    if "const" in out:
        out["enum"] = [out.pop("const")]
    return out

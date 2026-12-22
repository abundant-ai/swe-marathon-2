"""Build the pool of real-world base schemas for family F12 (tests/private/realworld.jsonl).

The source is the `full` split of JSONSchemaBench (Geng et al. 2025; MIT dataset card), about 10,000
schemas collected from GitHub, Kubernetes, Snowplow, Washington Post, JSON Schema Store and API specs.
Each schema is brought into the dialect without changing what its kept keywords mean:
  - annotations and keywords the dialect does not name are removed (they are ignored anyway);
  - draft-4/7 forms are rewritten: `definitions` -> `$defs` (and the `$ref`s into it), `dependencies` ->
    `dependentRequired` / `dependentSchemas`, array `items` -> `prefixItems` (with `additionalItems` as
    `items`), boolean `exclusiveMinimum`/`exclusiveMaximum` -> numeric ones, `id` dropped;
  - `uniqueItems`, `enum`/`const` holding containers, and the out-of-scope keywords are removed.
A schema is a candidate when its root is an object schema with at least 4 properties, it is at most
16 KB and at most 4 schema objects deep (room for the mutations), and it is not a duplicate. Candidates
are taken smallest first, up to --keep, each kept when the reference compiles it `ok` in at most 0.5 s
with its work budget (the 400 kept are 111-329 bytes of JSON: base records that the mutations and F12's
long documents make hard).

usage:
  stage 1 (any Python with duckdb):  realworld_pool.py dump PARQUET OUT.jsonl
  stage 2 (python3 -I, Python 3.13):  realworld_pool.py build RAW.jsonl PRIVATE_DIR [--keep N]
"""

import json
import sys
import time
from decimal import Decimal

ANNOT = {
    "title",
    "description",
    "default",
    "examples",
    "$comment",
    "$schema",
    "deprecated",
    "readOnly",
    "writeOnly",
    "contentEncoding",
    "contentMediaType",
}
SCHEMA_ONE = {
    "not",
    "if",
    "then",
    "else",
    "items",
    "contains",
    "additionalProperties",
    "propertyNames",
}
SCHEMA_LIST = {"allOf", "anyOf", "oneOf", "prefixItems"}
SCHEMA_MAP = {"properties", "patternProperties", "dependentSchemas", "$defs"}
PLAIN = {
    "type",
    "enum",
    "const",
    "$ref",
    "$id",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "format",
    "required",
    "minProperties",
    "maxProperties",
    "dependentRequired",
    "minItems",
    "maxItems",
    "minContains",
    "maxContains",
}
FORMATS = {"date", "time", "date-time", "uuid", "ipv4", "ipv6", "email"}


def scalar(v):
    return not isinstance(v, (dict, list))


def norm(s, depth=0):
    """The schema in the dialect, or raise ValueError."""
    if isinstance(s, bool):
        return s
    if not isinstance(s, dict):
        raise ValueError("not a schema")  # noqa: TRY004 - the callers catch ValueError for any reject
    s = dict(s)
    if "definitions" in s and "$defs" not in s:
        s["$defs"] = s.pop("definitions")
    s.pop("definitions", None)
    if "dependencies" in s:
        deps = s.pop("dependencies")
        if isinstance(deps, dict):
            for k, v in deps.items():
                if isinstance(v, list):
                    s.setdefault("dependentRequired", {})[k] = v
                else:
                    s.setdefault("dependentSchemas", {})[k] = v
    if isinstance(s.get("items"), list):
        s["prefixItems"] = s.pop("items")
        if "additionalItems" in s:
            s["items"] = s.pop("additionalItems")
    s.pop("additionalItems", None)
    for b, n in (("exclusiveMinimum", "minimum"), ("exclusiveMaximum", "maximum")):
        if isinstance(s.get(b), bool) and s.pop(b) and n in s:
            s[b] = s.pop(n)
    out = {}
    for k, v in s.items():
        if k in SCHEMA_ONE:
            out[k] = norm(v, depth + 1)
        elif k in SCHEMA_LIST:
            if not isinstance(v, list) or (not v and k != "prefixItems"):
                raise ValueError(k)
            out[k] = [norm(x, depth + 1) for x in v]
        elif k in SCHEMA_MAP:
            if not isinstance(v, dict):
                raise ValueError(k)
            out[k] = {n: norm(x, depth + 1) for n, x in v.items()}
        elif k in PLAIN:
            if k == "enum":
                if not isinstance(v, list) or not all(scalar(x) for x in v):
                    continue
                if len(v) > 2000:
                    raise ValueError("enum size")
            if k == "const" and not scalar(v):
                continue
            if k == "format" and v not in FORMATS:
                continue
            if k == "$ref":
                if not isinstance(v, str) or not v.startswith("#"):
                    raise ValueError("ref")
                v = v.replace("#/definitions/", "#/$defs/")
            out[k] = v
    return out


def depth_of(s, d=1):
    if not isinstance(s, dict):
        return d
    best = d
    for k, v in s.items():
        if k in SCHEMA_ONE:
            best = max(best, depth_of(v, d + 1))
        elif k in SCHEMA_LIST and isinstance(v, list):
            for x in v:
                best = max(best, depth_of(x, d + 1))
        elif k in SCHEMA_MAP and isinstance(v, dict):
            for x in v.values():
                best = max(best, depth_of(x, d + 1))
    return best


def stage_dump(parquet, out):
    import duckdb

    path = parquet.replace("'", "''")
    rows = duckdb.sql(f"select * from read_parquet('{path}')")
    cols = rows.columns
    n = 0
    with open(out, "w", encoding="utf-8") as f:
        for row in rows.fetchall():
            rec = dict(zip(cols, row))
            f.write(json.dumps({k: str(v) for k, v in rec.items()}) + "\n")
            n += 1
    print("columns", cols, "rows", n)


def exact_text(v):
    """JSON text of a normalised schema with Decimals written exactly."""
    if isinstance(v, Decimal):
        t = format(v, "f")
        return t
    if isinstance(v, bool) or v is None:
        return json.dumps(v)
    if isinstance(v, (int, str)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(exact_text(x) for x in v) + "]"
    return (
        "{"
        + ", ".join(
            json.dumps(k, ensure_ascii=False) + ": " + exact_text(x)
            for k, x in v.items()
        )
        + "}"
    )


def stage_build(raw, private_dir, keep):
    sys.path.insert(0, private_dir)
    sys.setrecursionlimit(100000)
    from ssm import engine, schema

    seen = set()
    cands = []
    counts = {}
    with open(raw, encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            text = rec.get("json_schema") or rec.get("schema") or ""
            uid = rec.get("unique_id") or rec.get("id") or str(len(cands))
            try:
                s = json.loads(text, parse_float=Decimal)
                s = norm(s)
            except (ValueError, RecursionError, TypeError):
                counts["not in the dialect"] = counts.get("not in the dialect", 0) + 1
                continue
            props = s.get("properties") if isinstance(s, dict) else None
            if not isinstance(props, dict) or len(props) < 4:
                counts["fewer than 4 properties"] = (
                    counts.get("fewer than 4 properties", 0) + 1
                )
                continue
            t = exact_text(s)
            if len(t.encode()) > 16000 or depth_of(s) > 4:
                counts["too large or deep"] = counts.get("too large or deep", 0) + 1
                continue
            if t in seen:
                counts["duplicate"] = counts.get("duplicate", 0) + 1
                continue
            seen.add(t)
            cands.append((len(t), uid, t))
    # Smallest first: the mutations and the long documents of F12 carry the difficulty, and the larger
    # schemas of the collection compile too slowly in the reference for a recording made at image build.
    cands = sorted(cands)
    out = []
    for _, uid, t in cands:
        if len(out) >= keep:
            break
        t0 = time.time()
        try:
            eng = engine.Engine(None, t, "compact", budget=400000)
            ok = eng.sat
        except schema.Unsupported:
            counts["unsupported"] = counts.get("unsupported", 0) + 1
            continue
        except Exception as e:  # noqa: BLE001 - TooComplex and anything else the reference refuses
            counts[type(e).__name__] = counts.get(type(e).__name__, 0) + 1
            continue
        if not ok:
            counts["unsat"] = counts.get("unsat", 0) + 1
            continue
        if time.time() - t0 > 0.5:
            counts["slow compile"] = counts.get("slow compile", 0) + 1
            continue
        out.append({"id": uid, "schema": t})
    path = private_dir.rstrip("/") + "/realworld.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for rec in out:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("kept", len(out), "of", len(cands) + sum(counts.values()), "dropped", counts)


if __name__ == "__main__":
    if sys.argv[1] == "dump":
        stage_dump(sys.argv[2], sys.argv[3])
    else:
        k = 400
        if "--keep" in sys.argv:
            k = int(sys.argv[sys.argv.index("--keep") + 1])
        stage_build(sys.argv[2], sys.argv[3], k)

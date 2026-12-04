"""An independent check of the reference engine on small schemas.

It shares no code with the reference: documents are parsed with the standard json module, patterns are
translated to Python's backtracking `re`, formats are checked with `ipaddress` and calendar arithmetic,
and validation is a plain recursive walk of the pinned semantics (DIALECT.md, LEXICAL.md).

For each schema, every document of a small universe is written out (compact, and with spaces), and:
  - the reference's `accepting` must equal this validator's verdict on every whole document;
  - every prefix of every valid document must be completable for the reference (its masks may never
    refuse a byte that leads to a valid document);
  - a schema with a valid document must compile `ok`.
Prefixes the reference keeps open that no document of the universe completes are counted, not failed
(the universe is small).

usage: python3 -I checks/brute.py PRIVATE_DIR
"""

import calendar
import ipaddress
import itertools
import json
import re
import sys
from decimal import Decimal
from fractions import Fraction

# ----------------------------------------------------------------------------------- the language
NUM_RE = re.compile(r"-?(0|[1-9][0-9]{0,11})(\.[0-9]{1,8})?([eE][+-]?[0-9])?\Z")


class Dup(Exception):
    pass


BAD = object()


def parse_doc(raw):
    """A document of the output language as Python values (numbers as Fraction), or BAD."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return BAD

    def pairs(items):
        seen = set()
        for k, _ in items:
            if k in seen:
                raise Dup()
            seen.add(k)
        return {k: v for k, v in items}

    def number(s):
        if not NUM_RE.match(s):
            raise ValueError(s)
        return Fraction(Decimal(s))

    try:
        v = json.loads(
            text,
            object_pairs_hook=pairs,
            parse_float=number,
            parse_int=number,
            parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)),
        )
    except (ValueError, Dup):
        return BAD
    if any(0xD800 <= ord(c) <= 0xDFFF for s in _strings(v) for c in s):
        return BAD
    return v


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield k
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


# ----------------------------------------------------------------------------------- patterns
ECMA_SPACE = "\\t\\n\\x0b\\x0c\\r \\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff"


def ecma_to_py(p):
    out = []
    i = 0
    in_cls = False
    while i < len(p):
        c = p[i]
        if c == "\\":
            d = p[i + 1]
            rep = {
                "d": "0-9" if in_cls else "[0-9]",
                "w": "A-Za-z0-9_" if in_cls else "[A-Za-z0-9_]",
                "s": ECMA_SPACE if in_cls else "[" + ECMA_SPACE + "]",
                "D": "[^0-9]",
                "W": "[^A-Za-z0-9_]",
                "S": "[^" + ECMA_SPACE + "]",
            }
            if d in rep and not (in_cls and d in "DWS"):
                out.append(rep[d])
            else:
                out.append(p[i : i + 2])
            i += 2
            continue
        if in_cls:
            if c == "]":
                in_cls = False
            out.append(c)
        elif c == "[":
            in_cls = True
            out.append(c)
            if p[i + 1 : i + 2] == "^":
                out.append("^")
                i += 1
        elif c == ".":
            out.append("[^\\n\\r\\u2028\\u2029]")
        elif c == "$":
            out.append("\\Z")
        else:
            out.append(c)
        i += 1
    return re.compile("".join(out))


def check_format(name, s):
    if name in ("date", "date-time", "time"):
        m = (
            re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", s)
            if name == "date"
            else None
        )
        if name == "date":
            if not m:
                return False
            y, mo, d = int(m[1]), int(m[2]), int(m[3])
            return (
                1 <= mo <= 12 and 1 <= d <= calendar.monthrange(y if y else 2000, mo)[1]
            )
        if name == "time":
            return _time(s)
        if "T" not in s:
            return False
        a, b = s.split("T", 1)
        return check_format("date", a) and _time(b)
    if name == "uuid":
        return (
            re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                s,
            )
            is not None
        )
    if name == "ipv4":
        parts = s.split(".")
        return len(parts) == 4 and all(
            re.fullmatch(r"0|[1-9][0-9]{0,2}", x) and int(x) <= 255 for x in parts
        )
    if name == "ipv6":
        if "%" in s or not re.fullmatch(r"[0-9a-fA-F:.]+", s):
            return False
        try:
            ipaddress.IPv6Address(s)
        except ValueError:
            return False
        if "." in s:
            tail = s.rsplit(":", 1)[1]
            return check_format("ipv4", tail)
        return all(len(g) <= 4 for g in s.split(":"))
    if name == "email":
        atom = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
        dot = atom + r"(?:\." + atom + r")*"
        return re.fullmatch(dot + "@" + dot, s) is not None
    return True


def _time(s):
    m = re.fullmatch(
        r"([0-9]{2}):([0-9]{2}):([0-9]{2})(\.[0-9]+)?(Z|[+-]([0-9]{2}):([0-9]{2}))", s
    )
    if not m:
        return False
    if int(m[1]) > 23 or int(m[2]) > 59 or int(m[3]) > 59:
        return False
    return not (m[6] is not None and (int(m[6]) > 23 or int(m[7]) > 59))


# ----------------------------------------------------------------------------------- validation
class Validator:
    def __init__(self, schema_text):
        self.root = json.loads(schema_text, parse_float=Decimal)
        self.ids = {}
        self._walk_ids(self.root, "https://schemas.local/root.json")

    def _walk_ids(self, s, base):
        if isinstance(s, dict):
            if "$id" in s:
                base = _resolve(base, s["$id"]).split("#")[0]
                self.ids[base] = s
            if s is self.root:
                self.ids.setdefault(base, s)
            s["__base__"] = base
            for k, v in s.items():
                if k in (
                    "properties",
                    "patternProperties",
                    "$defs",
                    "dependentSchemas",
                ):
                    for x in v.values():
                        self._walk_ids(x, base)
                elif k in ("allOf", "anyOf", "oneOf", "prefixItems"):
                    for x in v:
                        self._walk_ids(x, base)
                elif k in (
                    "not",
                    "if",
                    "then",
                    "else",
                    "items",
                    "contains",
                    "additionalProperties",
                    "propertyNames",
                ):
                    self._walk_ids(v, base)

    def deref(self, s, ref):
        uri = _resolve(s["__base__"], ref)
        doc, _, frag = uri.partition("#")
        t = self.ids[doc]
        for tok in [x for x in frag.split("/")[1:]]:
            tok = tok.replace("~1", "/").replace("~0", "~")
            t = t[int(tok)] if isinstance(t, list) else t[tok]
        return t

    def valid(self, v, s=None):
        if s is None:
            s = self.root
        if s is True:
            return True
        if s is False:
            return False
        ok = True
        if "$ref" in s:
            ok = ok and self.valid(v, self.deref(s, s["$ref"]))
        if "type" in s:
            ts = s["type"] if isinstance(s["type"], list) else [s["type"]]
            ok = ok and any(_is_type(v, t) for t in ts)
        if "enum" in s:
            ok = ok and any(_eq(v, e) for e in s["enum"])
        if "const" in s:
            ok = ok and _eq(v, s["const"])
        if isinstance(v, Fraction):
            for k, f in (
                ("minimum", lambda a, b: a >= b),
                ("maximum", lambda a, b: a <= b),
                ("exclusiveMinimum", lambda a, b: a > b),
                ("exclusiveMaximum", lambda a, b: a < b),
            ):
                if k in s:
                    ok = ok and f(v, Fraction(s[k]))
            if "multipleOf" in s:
                ok = ok and (v / Fraction(s["multipleOf"])).denominator == 1
        if isinstance(v, str):
            n = len(v)
            if "minLength" in s:
                ok = ok and n >= s["minLength"]
            if "maxLength" in s:
                ok = ok and n <= s["maxLength"]
            if "pattern" in s:
                ok = ok and ecma_to_py(s["pattern"]).search(v) is not None
            if "format" in s:
                ok = ok and check_format(s["format"], v)
        if isinstance(v, dict):
            props = s.get("properties", {})
            pats = s.get("patternProperties", {})
            for k, x in v.items():
                matched = False
                if k in props:
                    matched = True
                    ok = ok and self.valid(x, props[k])
                for p, ps in pats.items():
                    if ecma_to_py(p).search(k):
                        matched = True
                        ok = ok and self.valid(x, ps)
                if not matched and "additionalProperties" in s:
                    ok = ok and self.valid(x, s["additionalProperties"])
                if "propertyNames" in s:
                    ok = ok and self.valid(k, s["propertyNames"])
            for r in s.get("required", []):
                ok = ok and r in v
            if "minProperties" in s:
                ok = ok and len(v) >= s["minProperties"]
            if "maxProperties" in s:
                ok = ok and len(v) <= s["maxProperties"]
            for p, qs in s.get("dependentRequired", {}).items():
                if p in v:
                    ok = ok and all(q in v for q in qs)
            for p, ds in s.get("dependentSchemas", {}).items():
                if p in v:
                    ok = ok and self.valid(v, ds)
        if isinstance(v, list):
            pre = s.get("prefixItems", [])
            for i, x in enumerate(v):
                if i < len(pre):
                    ok = ok and self.valid(x, pre[i])
                elif "items" in s:
                    ok = ok and self.valid(x, s["items"])
            if "contains" in s:
                c = sum(1 for x in v if self.valid(x, s["contains"]))
                ok = ok and c >= s.get("minContains", 1)
                if "maxContains" in s:
                    ok = ok and c <= s["maxContains"]
            if "minItems" in s:
                ok = ok and len(v) >= s["minItems"]
            if "maxItems" in s:
                ok = ok and len(v) <= s["maxItems"]
            if s.get("uniqueItems") is True:
                ok = ok and all(not _eq(a, b) for a, b in itertools.combinations(v, 2))
        for k in ("allOf",):
            if k in s:
                ok = ok and all(self.valid(v, x) for x in s[k])
        if "anyOf" in s:
            ok = ok and any(self.valid(v, x) for x in s["anyOf"])
        if "oneOf" in s:
            ok = ok and sum(1 for x in s["oneOf"] if self.valid(v, x)) == 1
        if "not" in s:
            ok = ok and not self.valid(v, s["not"])
        if "if" in s:
            if self.valid(v, s["if"]):
                ok = ok and self.valid(v, s.get("then", True))
            else:
                ok = ok and self.valid(v, s.get("else", True))
        return ok


def _is_type(v, t):
    if t == "null":
        return v is None
    if t == "boolean":
        return isinstance(v, bool)
    if t == "number":
        return isinstance(v, Fraction)
    if t == "integer":
        return isinstance(v, Fraction) and v.denominator == 1
    if t == "string":
        return isinstance(v, str)
    if t == "array":
        return isinstance(v, list)
    return isinstance(v, dict)


def _eq(a, b):
    if isinstance(b, Fraction):
        return isinstance(a, Fraction) and a == b
    if isinstance(b, (int, Decimal)) and not isinstance(b, bool):
        return isinstance(a, Fraction) and a == Fraction(b)
    if isinstance(b, bool) or b is None:
        return a is b
    if isinstance(b, str):
        return isinstance(a, str) and a == b
    return False


def _resolve(base, ref):
    from urllib.parse import urljoin

    return urljoin(base, ref)


# ----------------------------------------------------------------------------------- documents
EXP_ORDER = (0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6, 7, -7, 8, -8, 9, -9)


def write_number(v):
    """The plainest spelling of the number v (a Fraction) in the output language: no exponent when the
    digit caps allow, else the exponent nearest to 0; None when v has no spelling."""
    for e in EXP_ORDER:
        mu = abs(v) * 10**8 / Fraction(10) ** e
        if mu.denominator != 1:
            continue
        ip, fp = divmod(mu.numerator, 10**8)
        if ip >= 10**12:
            continue
        out = ("-" if v < 0 else "") + str(ip)
        if fp:
            out += "." + str(fp).zfill(8).rstrip("0")
        return out + (f"e{e}" if e else "")
    return None


def dump(v, sep):
    if isinstance(v, Fraction):
        w = write_number(v)
        if w is not None:
            return w
        d = Decimal(v.numerator) / Decimal(v.denominator)
        return format(d.normalize(), "f")
    if isinstance(v, dict):
        return (
            "{"
            + ("," + sep).join(
                json.dumps(k) + ":" + sep + dump(x, sep) for k, x in v.items()
            )
            + "}"
        )
    if isinstance(v, list):
        return "[" + ("," + sep).join(dump(x, sep) for x in v) + "]"
    return json.dumps(v)


def universe(scalars, names, depth=2, width=2):
    vals = list(scalars)
    out = list(vals)
    if depth > 0:
        inner = universe(scalars, names, depth - 1, width)
        small = inner[:40]
        for n in range(width + 1):
            for combo in itertools.product(small, repeat=n):
                out.append(list(combo))
                if len(out) > 4000:
                    break
        for n in range(width + 1):
            for ks in itertools.permutations(names, n):
                for combo in itertools.product(small[:12], repeat=n):
                    out.append(dict(zip(ks, combo)))
    return out


# ----------------------------------------------------------------------------------- the harness
RAW = [
    b"1e2",
    b"1E+1",
    b"2.5e-1",
    b"-0e5",
    b"0.5e1",
    b"15e-1",
    b"1.25e2",
    b"1e0",
    b"10E-1",
    b"1e10",
    b"1e",
    b"1e+",
    b"1.e1",
    b"1e-9",
    b"999999999999.99999999e9",
    b"0.00000001e-9",
    b"[1e2,1.0e2]",
    b'{"a":1e0}',
    b"[1.5e1,15]",
    b"-1.5E-0",
    b"-0",
    b"0.0",
    b"-0.0",
    b"1.0",
    b"1.50",
    b"2.5",
    b"-1.0",
    b"0.14000000",
    b'"\\u0041"',
    b'"\\ud83d\\ude00"',
    b'"\\/"',
    '"\u00e9"'.encode(),
    '"\U0001f600"'.encode(),
    b'"a\\"b"',
    b'"\\u00e9\\u00E9"',
    b"[1.0,1]",
    b'{"a":1.0}',
    b'["a","a"]',
    b"[1,2.0,3]",
    b'"2024-02-29"',
    b'"1900-02-29"',
    b'"2000-02-29"',
    b'"23:59:59Z"',
    b'"23:59:60Z"',
    b'"2024-01-01T00:00:00.5+05:30"',
    b'"::1"',
    b'"1::"',
    b'"::ffff:1.2.3.4"',
    b'"a@b.c"',
    b'"a..b@c"',
    b'"123e4567-e89b-12d3-a456-426614174000"',
    b'"256.1.1.1"',
    b'"0.0.0.0"',
    b'":1.2.3.4"',
    b'"::1.2.3.4"',
    b'"1:2:3:4:5:6:7:8"',
    b'"1:2:3:4:5:6:7:8:9"',
    b'"1::2::3"',
    b'"1:2:3:4:5:6:1.2.3.4"',
    b'"1:2:3:4:5:6::1.2.3.4"',
    b'"1:2:3:4:5::1.2.3.4"',
    b'"1:2:3:4:5:6:7::"',
    b'"::2:3:4:5:6:7:8"',
    b'"12345::"',
    b'"::ffff:01.2.3.4"',
    b'"fe80::1%eth0"',
    b'"1::"',
    b'":::"',
    b'"1:2::3:1.2.3.4"',
]


def run(private_dir, cases):
    sys.path.insert(0, private_dir)
    from ssm import engine, lexer
    from ssm import schema as rschema

    fails = 0
    loose = 0
    checked = 0
    for name, sch, scal, names in cases:
        for mode, sep in (("compact", ""), ("ws:1", " ")):
            val = Validator(sch)
            try:
                eng = engine.Engine(None, sch, mode)
                verdict = "ok" if eng.sat else "unsat"
            except rschema.Unsupported:
                verdict = "unsupported"
                eng = None
            docs = universe(scal, names)
            valid_texts = set()
            all_texts = []
            for t in [dump(d, sep).encode() for d in docs] + RAW:
                all_texts.append(t)
                pv = parse_doc(t)
                if pv is not BAD and val.valid(pv):
                    valid_texts.add(t)
            if eng is None and verdict == "unsupported":
                continue
            if valid_texts and verdict != "ok":
                print(f"FAIL {name}: compile {verdict} but {min(valid_texts)} is valid")
                fails += 1
                continue
            if verdict != "ok":
                continue
            prefixes = {}
            for t in valid_texts:
                for i in range(len(t) + 1):
                    prefixes[t[:i]] = True
            for t in all_texts:
                st = (lexer.START, (), None)
                ok = True
                for i, b in enumerate(t):
                    nxt = eng.step(st, b)
                    if nxt is None or not eng.viable(nxt):
                        if t[: i + 1] in prefixes:
                            print(f"FAIL {name}: refuses byte {i} of valid {t!r}")
                            fails += 1
                        ok = False
                        break
                    st = nxt
                    checked += 1
                    if t[: i + 1] not in prefixes:
                        loose += 1
                if ok:
                    acc = eng.accepting(st)
                    want = t in valid_texts
                    if acc != want:
                        print(
                            f"FAIL {name}: accepting {acc} for {t!r}, validator says {want}"
                        )
                        fails += 1
    print(
        f"checked {checked} prefixes; {loose} open prefixes without a completion in the universe;"
        f" {fails} failures"
    )
    return fails


if __name__ == "__main__":
    sys.path.insert(0, __file__.rsplit("/", 1)[0])
    from brute_cases import CASES

    sys.exit(1 if run(sys.argv[1], CASES) else 0)

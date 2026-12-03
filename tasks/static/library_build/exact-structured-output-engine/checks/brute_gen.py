"""The independent check (brute.py) on the generator's own constructs, at the generator's parameter
ranges: a second decision procedure for the cores the graded sessions are built from.

For the families whose cores need lookahead (F4 numbers, F5 patterns, F7 not and oneOf, F8 arrays, F9
conditionals, F11 near-unsat schemas), candidates are drawn with a fixed public secret (never the graded
one). From each, the subschemas that carry a family construct are taken as schemas of their own (and the
root, when the construct sits there, with `required` cut to two names), and a universe of values is
derived from each: the numbers the schema names and their neighbours and multiples, strings spelled from
its patterns' characters, its enum and const values, sample strings of each format, and its member
names. brute.py then checks, in two whitespace modes, that the reference never refuses a byte that leads
to a valid document of the universe and that its `accepting` equals the validator on every document.

usage: python3 -I checks/brute_gen.py PRIVATE_DIR [CANDIDATES_PER_FAMILY]
"""

import copy
import itertools
import json
import os
import random
import re
import sys
from decimal import Decimal
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import brute

SECRET = b"public check of the generator's constructs"
FAMILIES = ["F4", "F5", "F7", "F8", "F9", "F11"]
CONSTRUCTS = (
    "not",
    "oneOf",
    "anyOf",
    "allOf",
    "if",
    "pattern",
    "format",
    "multipleOf",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "contains",
    "prefixItems",
    "uniqueItems",
    "dependentSchemas",
    "dependentRequired",
    "patternProperties",
    "propertyNames",
    "enum",
    "const",
)
FORMAT_SAMPLES = [
    "2024-02-29",
    "2023-02-29",
    "1999-12-31",
    "12:30:00Z",
    "23:59:59+05:30",
    "2024-01-01T00:00:00Z",
    "10.0.0.1",
    "256.1.1.1",
    "::1",
    "123e4567-e89b-12d3-a456-426614174000",
    "a@b.co",
    "a..b@c",
]


def walk(v):
    yield v
    if isinstance(v, dict):
        for x in v.values():
            yield from walk(x)
    elif isinstance(v, list):
        for x in v:
            yield from walk(x)


def has_construct(s):
    return any(isinstance(x, dict) and any(k in x for k in CONSTRUCTS) for x in walk(s))


def numbers(s):
    lits, mults = set(), set()
    for x in walk(s):
        if isinstance(x, dict):
            for k, v in x.items():
                if isinstance(v, Decimal) or (
                    isinstance(v, int) and not isinstance(v, bool)
                ):
                    lits.add(Decimal(v))
                    if k == "multipleOf":
                        mults.add(Decimal(v))
                if k in ("enum", "const"):
                    for e in v if k == "enum" else [v]:
                        if isinstance(e, (Decimal, int)) and not isinstance(e, bool):
                            lits.add(Decimal(e))
    out = {Decimal(0), Decimal(1), Decimal(-1)}
    for x in lits:
        for d in (
            0,
            1,
            -1,
            Decimal("0.5"),
            Decimal("-0.5"),
            Decimal("0.1"),
            Decimal("-0.1"),
            Decimal("0.01"),
        ):
            out.add(x + d)
        out.add(x.to_integral_value())
        for m in mults:
            k = (x / m).to_integral_value()
            for j in (-2, -1, 0, 1, 2):
                out.add((k + j) * m)
    keep = []
    for v in sorted(out):
        t = format(v.normalize() if v != 0 else Decimal(0), "f")
        ip, _, fp = t.lstrip("-").partition(".")
        if len(ip) <= 12 and len(fp) <= 8:
            keep.append(Fraction(v))
    return keep[:40]


def pattern_strings(s, r):
    pats = [
        x["pattern"]
        for x in walk(s)
        if isinstance(x, dict) and isinstance(x.get("pattern"), str)
    ]
    pats += [
        p
        for x in walk(s)
        if isinstance(x, dict)
        for p in x.get("patternProperties", {})
    ]
    out = []
    for p in pats:
        alpha = set()
        for a, b in re.findall(r"\[\^?([^\]\\])-([^\]\\])", p):
            alpha.update({a, b, chr((ord(a) + ord(b)) // 2)})
        alpha.update(c for c in re.sub(r"\\.", "", p) if c.isalnum() or c in "-_.:/#@ ")
        if "\\d" in p:
            alpha.update("07")
        if "\\w" in p:
            alpha.update("aZ_")
        alpha = sorted(alpha)[:8]
        words = re.findall(r"[a-z]{2,}", p)
        out += words
        for n in range(4):
            combos = list(itertools.product(alpha, repeat=n))
            r.shuffle(combos)
            out += ["".join(c) for c in combos[:60]]
        out += [
            "".join(r.choice(alpha or ["a"]) for _ in range(r.randint(4, 6)))
            for _ in range(20)
        ]
    return out


def strings(s, r):
    out = []
    for x in walk(s):
        if isinstance(x, dict):
            for k in ("enum", "const"):
                if k in x:
                    out += [
                        e
                        for e in (x[k] if k == "enum" else [x[k]])
                        if isinstance(e, str)
                    ]
            if "format" in x:
                out += FORMAT_SAMPLES
    out += pattern_strings(s, r)
    out += ["", "a", "ab", "x_1", "é"]
    seen, keep = set(), []
    for v in out:
        if v not in seen:
            seen.add(v)
            keep.append(v)
    return keep[:260]


def names(s):
    out = []
    for x in walk(s):
        if isinstance(x, dict):
            for k in ("properties", "dependentRequired", "dependentSchemas"):
                if isinstance(x.get(k), dict):
                    out += list(x[k])
            if isinstance(x.get("required"), list):
                out += [n for n in x["required"] if isinstance(n, str)]
            for p in x.get("patternProperties", {}):
                m = re.match(r"\^([a-z]+)", p)
                if m:
                    out += [m.group(1), m.group(1) + "_x"]
    out.append("zz")
    seen, keep = set(), []
    for n in out:
        if n not in seen:
            seen.add(n)
            keep.append(n)
    return keep[:6]


def interleave(*lists):
    out = []
    for group in itertools.zip_longest(*lists):
        out += [x for x in group if x is not None]
    return out


def cut_required(s):
    s = copy.deepcopy(s)
    if isinstance(s, dict) and isinstance(s.get("required"), list):
        s["required"] = s["required"][:2]
    return s


def cases(private_dir, per_family):
    sys.path.insert(0, private_dir)
    import gen

    out = []
    for fam in FAMILIES:
        start = gen.F11_UNSAT + gen.F11_UNSUPPORTED if fam == "F11" else 0
        for i in range(start, start + per_family):
            text, want = gen.candidate(SECRET, fam, i)
            if want != "ok":
                continue
            root = json.loads(text, parse_float=Decimal)
            subs = []
            if isinstance(root, dict):
                for n, sub in root.get("properties", {}).items():
                    if isinstance(sub, dict) and has_construct(sub):
                        subs.append((f"{fam}-{i}.{n}", sub))
                top = {k: v for k, v in root.items() if k != "properties"}
                if any(k in top for k in CONSTRUCTS) or "$defs" in root or not subs:
                    subs.append((f"{fam}-{i}.root", cut_required(root)))
            r = random.Random(f"{fam}-{i}")
            for name, sub in subs:
                sch = gen.dumps(sub)
                scal = interleave(numbers(sub), strings(sub, r), [True, False, None])
                out.append((name, sch, scal, names(sub)))
    return out


if __name__ == "__main__":
    per = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    cs = cases(sys.argv[1], per)
    print(f"{len(cs)} schemas from the generator's constructs")
    sys.exit(1 if brute.run(sys.argv[1], cs) else 0)

"""Every number of a small output language, decided both ways against the independent validator.

The reference's number layer is written for any digit caps (ssm/num.py `configure`, the lexer's
MAX_INT_DIGITS and MAX_FRAC_DIGITS). With caps of 2 integer digits and 1 fraction digit, and the real
one-digit exponent, the language has 134,200 numbers, so every one of them can be written out. For each
schema below, alone, as the only element of an array and as the only member of an object:
  - every byte after every prefix of every number (digits, `.`, `e`, `E`, `+`, `-`, `,`, the closing
    bracket and a space) must be allowed by the reference exactly when some valid document of the language
    starts with the prefix and that byte (so a refused live byte and an allowed dead end both fail);
  - the reference's `accepting` must equal the validator on every whole document;
  - the compile answer must be `ok` exactly when some number is valid, or when the schema names no
    `type` (a value of another type then satisfies it); when it is `ok` but no number is valid, every
    number byte must be refused.
The validator is checks/brute.py (standard json and fractions); it shares no code with the reference.

usage: python3 -I checks/number_exhaustive.py PRIVATE_DIR
"""

import json
import sys
import time

INT_CAP, FRAC_CAP, EXP_MAX = 2, 1, 9

SCHEMAS = [
    {"type": "integer"},
    {"type": "integer", "minimum": 10, "maximum": 100},
    {"multipleOf": 0.5},
    {"multipleOf": 3, "exclusiveMinimum": 0},
    {"const": 250},
    {"const": -0.0},
    {"enum": [0.025, 7, -0.3, 1.5e-9]},
    {"exclusiveMinimum": 0, "maximum": 0.0001},
    {"minimum": 8.9, "exclusiveMaximum": 9},
    {"multipleOf": 0.07},
    {"not": {"type": "integer"}},
    {"anyOf": [{"maximum": -100}, {"minimum": 1000000000}]},
    {"minimum": 100000000000},
    {"multipleOf": 0.000000001},
    {"type": "integer", "multipleOf": 7, "maximum": -1},
    {"oneOf": [{"multipleOf": 2}, {"multipleOf": 3}]},
    {"enum": [1.5, 15, 150, 0.15]},
    {"multipleOf": 0.3, "minimum": 0.6, "maximum": 0.9},
    {"exclusiveMinimum": 0.0000000001, "maximum": 0.0000000002},
    {"allOf": [{"type": "integer"}, {"not": {"multipleOf": 10}}], "maximum": 200},
    {"exclusiveMaximum": 1e-17, "exclusiveMinimum": -1e-17},
    {"multipleOf": 1.1, "minimum": 1000},
    {"type": "number", "maximum": 99.9, "minimum": 99.9},
]


def numbers():
    ints = ["0"] + [str(i) for i in range(1, 10**INT_CAP)]
    fracs = [""] + ["." + str(f).zfill(FRAC_CAP) for f in range(10**FRAC_CAP)]
    exps = [""] + [
        e + s + str(d) for e in "eE" for s in ("", "+", "-") for d in range(EXP_MAX + 1)
    ]
    for sign in ("", "-"):
        for i in ints:
            for f in fracs:
                for x in exps:
                    yield (sign + i + f + x).encode()


def contexts(sch):
    yield "alone", sch, b"", b""
    yield (
        "array",
        {
            "type": "array",
            "items": sch,
            "minItems": 1,
            "maxItems": 1,
        },
        b"[",
        b"]",
    )
    yield (
        "object",
        {
            "type": "object",
            "properties": {"a": sch},
            "required": ["a"],
            "additionalProperties": False,
        },
        b'{"a":',
        b"}",
    )


ALPHABET = b"0123456789.eE+-,]} "


def run(private_dir):
    sys.path.insert(0, private_dir)
    sys.path.insert(0, __file__.rsplit("/", 1)[0])
    import brute
    from ssm import engine, lexer, num

    lexer.MAX_INT_DIGITS, lexer.MAX_FRAC_DIGITS = INT_CAP, FRAC_CAP
    num.configure(INT_CAP, FRAC_CAP, EXP_MAX)
    nums = list(numbers())
    fails = 0
    checked = 0
    for sch in SCHEMAS:
        for name, s, pre, post in contexts(sch):
            t0 = time.time()
            text = json.dumps(s)
            val = brute.Validator(text)
            docs = [pre + n + post for n in nums]
            valid = set()
            for d in docs:
                v = brute.parse_doc(d)
                if v is not brute.BAD and val.valid(v):
                    valid.add(d)
            live = set()
            for d in valid:
                for i in range(len(d) + 1):
                    live.add(d[:i])
            eng = engine.Engine(None, text, "compact")
            if eng.sat != (bool(valid) or "type" not in sch):
                print(f"FAIL {text} {name}: compile sat={eng.sat}, valid={len(valid)}")
                fails += 1
                continue
            if not eng.sat:
                continue
            st = (lexer.START, (), None)
            for b in pre:
                st = eng.step(st, b)
            seen = {}
            stack = [(pre, st)]
            prefixes = set()
            for d in docs:
                for i in range(len(pre), len(d) + 1):
                    prefixes.add(d[:i])
            while stack:
                p, st = stack.pop()
                if p in seen:
                    continue
                seen[p] = True
                acc = eng.accepting(st)
                if acc != (p in valid):
                    print(f"FAIL {text} {name}: accepting {acc} for {p!r}")
                    fails += 1
                for b in ALPHABET:
                    q = p + bytes([b])
                    nx = eng.step(st, b)
                    ok = nx is not None and eng.viable(nx)
                    checked += 1
                    if ok != (q in live):
                        print(
                            f"FAIL {text} {name}: byte {chr(b)!r} after {p!r}: reference"
                            f" {'allows' if ok else 'refuses'}, validator"
                            f" {'has' if q in live else 'has no'} valid document"
                        )
                        fails += 1
                        if fails > 40:
                            return fails, checked
                    if ok and q in prefixes:
                        stack.append((q, nx))
            print(
                f"{text} {name}: {len(valid)} valid of {len(docs)}, {len(seen)} prefixes,"
                f" {time.time() - t0:.1f} s",
                flush=True,
            )
    return fails, checked


if __name__ == "__main__":
    fails, checked = run(sys.argv[1])
    print(f"checked {checked} bytes after prefixes; {fails} failures")
    sys.exit(1 if fails else 0)

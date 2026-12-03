"""The examples of docs/EDGE-CASES.md, written from the pinned rules, and their check.

usage:
  python3 -I checks/edge_cases.py render > environment/app/docs/EDGE-CASES.md
  python3 -I checks/edge_cases.py check PRIVATE_DIR    (every answer against the reference engine)

A row is (token bytes or None for eos, allowed?, reason). "Allowed" means: the response so far followed by
the token can still be completed into a document valid under the schema (for eos: the response is one).
"""

# ruff: noqa: ISC004 (schemas and documents are written as adjacent string pieces)

import sys

S = '{"type": "string"}'
EX = [
    (
        "Nothing before the value",
        '{"type": "integer"}',
        "ws:2",
        b"",
        [
            (b" ", False, "there is no gap before the first token, in every mode"),
            (b"\n", False, "the same for a newline"),
            (b"7", True, "a number may start the response"),
        ],
    ),
    (
        "Gap length",
        '{"type": "array"}',
        "ws:2",
        b"[",
        [
            (b"  ", True, "two bytes fit a gap of ws:2"),
            (b"   ", False, "three bytes do not"),
            (b"\t", False, "a tab is not whitespace in any mode"),
        ],
    ),
    (
        "Nothing after the document",
        '{"type": "array"}',
        "ws:1",
        b"[1]",
        [
            (b" ", False, "there is no gap after the last token"),
            (None, True, "the response is a complete valid document"),
        ],
    ),
    (
        "A number can end the response or go on",
        '{"type": "integer"}',
        "compact",
        b"12",
        [
            (None, True, "12 is a complete valid document"),
            (b"3", True, "123 is one too"),
            (b".", True, "12.0 is still an integer"),
        ],
    ),
    (
        "Integer digits",
        '{"type": "number"}',
        "compact",
        b"123456789012",
        [
            (b"3", False, "at most 12 integer digits"),
            (b".5", True, "a fraction may follow"),
        ],
    ),
    (
        "Fraction digits",
        '{"type": "number"}',
        "compact",
        b"0.12345678",
        [(b"9", False, "at most 8 fraction digits"), (None, True, "a complete number")],
    ),
    (
        "No exponent, no leading zero",
        '{"type": "number"}',
        "compact",
        b"1",
        [(b"e", False, "numbers have no exponent"), (b"E2", False, "in either case")],
    ),
    (
        "Leading zeros",
        '{"type": "number"}',
        "compact",
        b"0",
        [(b"1", False, "01 is not a number"), (b".", True, "0. can become 0.5")],
    ),
    (
        "Minus zero is zero",
        '{"type": "integer", "minimum": 0}',
        "compact",
        b"-",
        [
            (b"0", True, "-0 is the value 0"),
            (b"1", False, "every completion of -1 is below 0"),
        ],
    ),
    (
        "Minus zero is not above zero",
        '{"type": "number", "exclusiveMinimum": 0}',
        "compact",
        b"",
        [
            (b"-", False, "every number that starts with a minus is 0 or below"),
            (b"0", True, "0.5 is above 0"),
        ],
    ),
    (
        "Whole-valued integers",
        '{"type": "integer"}',
        "compact",
        b"1.",
        [
            (b"0", True, "1.0 is an integer"),
            (b"5", False, "1.5 is not, and nothing written after it can change that"),
            (b"00", True, "1.00 is an integer too"),
        ],
    ),
    (
        "Exact decimal multiples",
        '{"type": "number", "multipleOf": 0.1}',
        "compact",
        b"0.3",
        [
            (None, True, "0.3 / 0.1 is exactly 3"),
            (
                b"5",
                False,
                "0.35 is not a multiple of 0.1, and neither is any longer completion",
            ),
        ],
    ),
    (
        "A window with one value",
        '{"type": "number", "exclusiveMinimum": 0.13, "exclusiveMaximum": 0.15, "multipleOf": 0.07}',
        "compact",
        b"0.1",
        [
            (
                b"4",
                True,
                "0.14 is the only number in the window that is a multiple of 0.07",
            ),
            (
                b"3",
                False,
                "0.13 and every 0.13... are at or below the minimum, or not multiples",
            ),
            (b"5", False, "0.15 and above are outside the window"),
        ],
    ),
    (
        "Trailing zeros keep the value",
        '{"type": "number", "exclusiveMinimum": 0.13, '
        '"exclusiveMaximum": 0.15, "multipleOf": 0.07}',
        "compact",
        b"0.14",
        [
            (b"0", True, "0.140 is the value 0.14"),
            (b"1", False, "0.141 is not a multiple of 0.07"),
            (None, True, "0.14 is valid"),
        ],
    ),
    (
        "Enums compare values",
        '{"enum": [1, "1"]}',
        "compact",
        b"1.0",
        [(None, True, "1.0 equals 1"), (b"1", False, "1.01 equals nothing listed")],
    ),
    (
        "Escapes count as their character",
        '{"const": "A"}',
        "compact",
        b'"\\u00',
        [(b"4", True, "\\u0041 is A"), (b"5", False, "\\u005. is not A")],
    ),
    (
        "Hex digits in either case",
        '{"const": "\\u00e9"}',
        "compact",
        b'"\\u00',
        [
            (b"E9", True, "\\u00E9 is the same character"),
            (b"e9", True, "and so is \\u00e9"),
        ],
    ),
    (
        "A lone low surrogate",
        S,
        "compact",
        b'"\\u',
        [
            (b"DC", False, "\\uDC.. can only be a lone low surrogate"),
            (b"D83D", True, "a high surrogate, which a low one may follow"),
        ],
    ),
    (
        "A high surrogate needs its pair",
        S,
        "compact",
        b'"\\ud83d',
        [
            (b"\\", True, "a low-surrogate escape may follow"),
            (b'"', False, "the high surrogate would be alone"),
            (b"x", False, "the same"),
        ],
    ),
    (
        "Raw control characters",
        S,
        "compact",
        b'"',
        [
            (b"\t", False, "a raw tab is a control character"),
            (b"\\t", True, "an escaped tab is fine"),
            (b"\x7f", True, "U+007F may be written raw"),
        ],
    ),
    (
        "Lengths count characters",
        '{"type": "string", "maxLength": 1}',
        "compact",
        b'"',
        [
            ("😀".encode() + b'"', True, "one character, four bytes"),
            (b'\\ud83d\\ude00"', True, "the same character, escaped"),
            (b"ab", False, "two characters"),
        ],
    ),
    (
        "Tokens that end inside a character",
        '{"type": "string", "maxLength": 1}',
        "compact",
        b'"a',
        [
            (
                b"\xc3",
                False,
                "whatever character C3 starts, the string would be two characters long",
            ),
            (b'"', True, "a one-character string"),
        ],
    ),
    (
        "Bytes that cannot be UTF-8",
        S,
        "compact",
        b'"',
        [
            (b"\xc3", True, "the start of a two-byte character"),
            (b"\xed\xa0", False, "ED A0 would encode a surrogate"),
            (b"\xc0", False, "C0 is never a UTF-8 byte"),
        ],
    ),
    (
        "Names compare after unescaping",
        '{"type": "object", "properties": {"a": {"type": "integer"}}, "additionalProperties": false}',
        "compact",
        b'{"\\u006',
        [
            (b"1", True, "\\u0061 is the name a"),
            (b"2", False, "\\u0062 is b, which this object may not have"),
        ],
    ),
    (
        "A name twice is invalid",
        '{"type": "object", "properties": {"a": {"type": "integer"}, "ab": {"type": "integer"}}}',
        "compact",
        b'{"a":1,"\\u0061',
        [
            (b'"', False, "a second member named a"),
            (b"b", True, "the name ab is still free"),
        ],
    ),
    (
        "Members in any order",
        '{"type": "object", "properties": {"a": {"type": "integer"}, "b": '
        '{"type": "integer"}}, "required": ["a", "b"], "additionalProperties": false}',
        "compact",
        b"{",
        [(b'"b', True, "b may come first"), (b"}", False, "a and b are required")],
    ),
    (
        "Required members before the end",
        '{"type": "object", "required": ["a"]}',
        "compact",
        b'{"b":1',
        [
            (b"}", False, "a is missing and nothing can follow the closing brace"),
            (b",", True, "a may still come"),
        ],
    ),
    (
        "Counting members",
        '{"type": "object", "minProperties": 2, "maxProperties": 2}',
        "compact",
        b'{"x":1',
        [
            (b"}", False, "one member is too few"),
            (b",", True, "a second member may follow"),
        ],
    ),
    (
        "Names under propertyNames",
        '{"type": "object", "propertyNames": {"maxLength": 1}}',
        "compact",
        b'{"a',
        [
            (b"b", False, "the name would be two characters long"),
            (b'":', True, "the name a"),
        ],
    ),
    (
        "Pattern names and additional members",
        '{"type": "object", "patternProperties": {"^x": {"type": "integer"}}, "additionalProperties": false}',
        "compact",
        b"{",
        [
            (b'"xy":', True, "xy matches ^x"),
            (
                b'"y',
                False,
                "no name starting with y matches ^x, and additional members are not allowed",
            ),
        ],
    ),
    (
        "dependentRequired",
        '{"type": "object", "properties": {"a": {}, "b": {}}, "dependentRequired": '
        '{"a": ["b"]}, "additionalProperties": false}',
        "compact",
        b'{"a":1',
        [
            (b"}", False, "a is present, so b must be too"),
            (b',"b":2}', True, "now both are present"),
        ],
    ),
    (
        "A pattern is a search",
        '{"type": "string", "pattern": "b"}',
        "compact",
        b'"a',
        [(b'"', False, "the string a has no b"), (b'b"', True, "ab has one")],
    ),
    (
        "Anchors",
        '{"type": "string", "pattern": "^a+$"}',
        "compact",
        b'"aa',
        [
            (b"b", False, "every completion of aab has a b before the end"),
            (b'"', True, "aa matches"),
        ],
    ),
    (
        "Patterns and lengths together",
        '{"allOf": [{"pattern": "^[ab]*$"}, {"pattern": "ab"}, {"minLength": 3},'
        ' {"maxLength": 3}]}',
        "compact",
        b'"b',
        [
            (b"b", False, "neither bba nor bbb has ab"),
            (b'ab"', True, "bab"),
            (b'"', False, "b is too short"),
        ],
    ),
    (
        "Calendar dates",
        '{"type": "string", "format": "date"}',
        "compact",
        b'"1900-02-2',
        [(b"9", False, "1900 is not a leap year"), (b"8", True, "February 28 exists")],
    ),
    (
        "Leap centuries",
        '{"type": "string", "format": "date"}',
        "compact",
        b'"2000-02-2',
        [(b"9", True, "2000 is a leap year")],
    ),
    (
        "IPv4 without leading zeros",
        '{"type": "string", "format": "ipv4"}',
        "compact",
        b'"0',
        [(b"1", False, "01 is not allowed"), (b".", True, "0. starts 0.x.x.x")],
    ),
    (
        "Exactly one branch of oneOf",
        '{"oneOf": [{"type": "integer", "minimum": 0}, {"type": "number", '
        '"maximum": 10}]}',
        "compact",
        b"5",
        [
            (None, False, "5 satisfies both branches"),
            (b"0", True, "50 satisfies only the first"),
            (b".5", True, "5.5 satisfies only the second"),
        ],
    ),
    (
        "not",
        '{"type": "string", "not": {"enum": ["no"]}}',
        "compact",
        b'"no',
        [(b'"', False, "no is excluded"), (b'pe"', True, "nope is not")],
    ),
    (
        "if, then, else",
        '{"type": "object", "properties": {"kind": {"enum": ["card", "wire"]}}, "required": '
        '["kind"], "if": {"properties": {"kind": {"const": "card"}}}, "then": {"required": ["pan"]}}',
        "compact",
        b'{"kind":"card"',
        [
            (b"}", False, "kind is card, so pan is required"),
            (b',"pan":1}', True, "with pan"),
        ],
    ),
    (
        "Counting contained elements",
        '{"type": "array", "contains": {"type": "integer"}, "minContains": 2, '
        '"maxContains": 2}',
        "compact",
        b"[1,2,",
        [
            (b"3]", False, "a third integer"),
            (b"3.5]", True, "3.5 is not an integer, so it is not counted"),
            (b'"x"', True, "a string is not counted"),
        ],
    ),
    (
        "prefixItems and items: false",
        '{"type": "array", "prefixItems": [{"type": "integer"}, '
        '{"type": "string"}], "items": false}',
        "compact",
        b'[1,"a"',
        [(b",", False, "no third element is allowed"), (b"]", True, "two elements")],
    ),
    (
        "uniqueItems",
        '{"type": "array", "items": {"enum": ["a", "b"]}, "uniqueItems": true, "maxItems": 3}',
        "compact",
        b'["a","b"',
        [
            (b",", False, "a third element would repeat a or b"),
            (b"]", True, "two distinct elements"),
        ],
    ),
    (
        "Dead ends are refused early",
        '{"type": "string", "maxLength": 2, "pattern": "^ab"}',
        "compact",
        b'"a',
        [
            (b"c", False, "no completion of ac matches ^ab within two characters"),
            (b"b", True, "ab"),
        ],
    ),
    (
        "References with base URIs",
        '{"$id": "https://schemas.local/a/b.json", "$defs": {"x": {"$id": "c.json", '
        '"type": "integer"}}, "$ref": "c.json"}',
        "compact",
        b"",
        [
            (
                b"1",
                True,
                "c.json resolves to https://schemas.local/a/c.json, an integer",
            ),
            (b'"', False, "a string is not an integer"),
        ],
    ),
]

COMPILE = [
    (
        '{"type": "number", "minimum": 1000000000000}',
        "unsat",
        "no number with 12 integer digits reaches it",
    ),
    (
        '{"type": "integer", "multipleOf": 0.5, "exclusiveMinimum": 0.6, "exclusiveMaximum": 0.9}',
        "unsat",
        "no integer lies strictly between 0.6 and 0.9",
    ),
    (
        '{"type": "object", "required": ["a"], "propertyNames": {"enum": ["b"]}}',
        "unsat",
        "the only allowed name is b, but a is required",
    ),
    (
        '{"oneOf": [{"type": "string"}, {"type": "string"}]}',
        "unsat",
        "every string satisfies both branches",
    ),
    (
        '{"type": "array", "contains": {}, "minContains": 3, "maxItems": 2}',
        "unsat",
        "three matching elements do not fit in two",
    ),
    ('{"type": "string", "pattern": "(a)\\\\1"}', "unsupported", "a backreference"),
    (
        '{"$defs": {"a": {"allOf": [{"$ref": "#/$defs/a"}]}}, "type": "string"}',
        "unsupported",
        "a reference cycle through allOf only, even in an unused definition",
    ),
    (
        '{"type": "array", "uniqueItems": true}',
        "unsupported",
        "uniqueItems outside its supported form",
    ),
    (
        '{"type": "string", "minLength": 2, "unevaluatedProperties": false}',
        "unsupported",
        "an out-of-scope keyword",
    ),
    (
        '{"type": "string", "format": "hostname"}',
        "ok",
        "an unlisted format has no effect",
    ),
]


def show(b):
    out = []
    for ch in b.decode("utf-8", "surrogateescape"):
        o = ord(ch)
        if 0xDC80 <= o <= 0xDCFF:
            out.append("<%02X>" % (o - 0xDC00))
        elif ch == " ":
            out.append("<sp>")
        elif ch == "\n":
            out.append("<nl>")
        elif ch == "\t":
            out.append("<tab>")
        elif o < 0x20 or o == 0x7F:
            out.append(f"<{o:02X}>")
        else:
            out.append(ch)
    return "".join(out).replace("`", "\\`")


def render():
    out = [
        "# Edge cases",
        "",
        "Each example gives a schema, a whitespace mode, the response so far, and whether a few tokens are "
        "allowed next (PROTOCOL.md), with the reason. `eos` is the end of the response. Responses and tokens "
        "are shown as text, where `<sp>`, `<nl>` and `<tab>` stand for a raw space, newline and tab, and "
        "`<HH>` for any other raw byte that is a control character or not a whole UTF-8 character. Escapes "
        "such as `\\n` are the two characters of the escape.",
        "",
    ]
    for i, (title, sch, mode, pre, rows) in enumerate(EX, 1):
        out.append(f"## E{i:02d}. {title}")
        out.append("")
        out.append(
            "Schema `{}`, mode `{}`, response so far: {}".format(
                sch, mode, f"`{show(pre)}`" if pre else "empty"
            )
        )
        out.append("")
        for tok, ok, why in rows:
            label = "eos" if tok is None else f"`{show(tok)}`"
            out.append(
                "- {}: {}. {}.".format(
                    label, "allowed" if ok else "refused", why[0].upper() + why[1:]
                )
            )
        out.append("")
    out.append("## Compile answers")
    out.append("")
    for sch, ans, why in COMPILE:
        out.append(f"- `{sch}`: `{ans}`. {why[0].upper() + why[1:]}.")
    out.append("")
    return "\n".join(out)


def check(private_dir):
    sys.path.insert(0, private_dir)
    from ssm import engine, lexer, schema

    bad = 0
    for i, (title, sch, mode, pre, rows) in enumerate(EX, 1):
        e = engine.Engine(None, sch, mode)
        st = (lexer.START, (), None)
        for b in pre:
            st = e.step(st, b)
            assert st is not None and e.viable(st), (i, title, "prefix refused")
        for tok, ok, why in rows:
            if tok is None:
                got = e.accepting(st)
            else:
                s2 = st
                for b in tok:
                    s2 = e.step(s2, b)
                    if s2 is None or not e.viable(s2):
                        s2 = None
                        break
                got = s2 is not None
            if got != ok:
                print(f"E{i:02d} {title}: {tok!r} expected {ok}, engine says {got}")
                bad += 1
    for sch, ans, why in COMPILE:
        try:
            got = "ok" if engine.Engine(None, sch, "compact").sat else "unsat"
        except schema.Unsupported:
            got = "unsupported"
        if got != ans:
            print(f"compile {sch}: expected {ans}, engine says {got}")
            bad += 1
    print(
        f"{len(EX)} examples, {sum(len(x[4]) for x in EX) + len(COMPILE)} rows, {bad} disagreements"
    )
    return bad


if __name__ == "__main__":
    if sys.argv[1] == "render":
        sys.stdout.write(render())
    else:
        sys.exit(1 if check(sys.argv[2]) else 0)

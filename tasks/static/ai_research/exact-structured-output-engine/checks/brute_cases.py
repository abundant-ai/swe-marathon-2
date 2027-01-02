"""Small schemas for checks/brute.py: (name, schema text, scalar universe, member names)."""

# ruff: noqa: ISC004 (schemas and documents are written as adjacent string pieces)

from fractions import Fraction as F

NUMS = [
    F(0),
    F(1),
    F(-1),
    F(2),
    F(3),
    F(7),
    F(10),
    F(1, 2),
    F(14, 100),
    F(13, 100),
    F(15, 100),
    F(-3, 2),
]
STRS = [
    "",
    "a",
    "b",
    "ab",
    "abc",
    "aaaa",
    "x1",
    "é",
    "2024-02-29",
    "2023-02-29",
    "1.2.3.4",
    "01.2.3.4",
]
BASIC = [None, True, False] + NUMS[:6] + STRS[:6]

CASES = [
    ("type-int", '{"type": "integer"}', [F(1), F(1, 2), F(-3), "1", None], []),
    (
        "excl-mult",
        '{"type": "number", "exclusiveMinimum": 0.13, "exclusiveMaximum": 0.15, "multipleOf": 0.01}',
        NUMS,
        [],
    ),
    ("min-max", '{"type": "number", "minimum": -1, "maximum": 2}', NUMS, []),
    (
        "int-mult",
        '{"type": "integer", "multipleOf": 0.5, "minimum": 0.6, "maximum": 2.9}',
        NUMS,
        [],
    ),
    (
        "unsat-num",
        '{"type": "integer", "exclusiveMinimum": 0.6, "exclusiveMaximum": 0.9}',
        NUMS,
        [],
    ),
    (
        "enum-mixed",
        '{"enum": [1, "a", null, true, 2.5]}',
        [F(1), "a", None, True, False, F(5, 2), F(2)],
        [],
    ),
    ("const-str", '{"const": "ab"}', STRS, []),
    (
        "len-cp",
        '{"type": "string", "minLength": 1, "maxLength": 2}',
        STRS + ["éé", "ééé"],
        [],
    ),
    ("pattern", '{"type": "string", "pattern": "^a+$"}', STRS, []),
    ("pattern-search", '{"type": "string", "pattern": "b"}', STRS, []),
    (
        "pat-len",
        '{"allOf": [{"pattern": "^[ab]*$"}, {"minLength": 3}, {"maxLength": 3}, {"pattern": "ab"}]}',
        STRS + ["aab", "abb", "bab", "aba"],
        [],
    ),
    ("not-pattern", '{"type": "string", "not": {"pattern": "a"}}', STRS, []),
    ("date", '{"type": "string", "format": "date"}', STRS, []),
    ("ipv4", '{"format": "ipv4", "type": "string"}', STRS, []),
    (
        "props",
        '{"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "string"}},'
        ' "required": ["a"], "additionalProperties": false}',
        BASIC,
        ["a", "b", "c"],
    ),
    (
        "patprops",
        '{"type": "object", "patternProperties": {"^x": {"type": "number"}},'
        ' "additionalProperties": {"type": "string"}}',
        BASIC,
        ["x", "xa", "a"],
    ),
    (
        "propnames",
        '{"type": "object", "propertyNames": {"maxLength": 1}, "minProperties": 2}',
        BASIC,
        ["a", "b", "ab"],
    ),
    (
        "dep-req",
        '{"type": "object", "dependentRequired": {"a": ["b"]}, "maxProperties": 2}',
        BASIC,
        ["a", "b", "c"],
    ),
    (
        "dep-schema",
        '{"type": "object", "dependentSchemas": {"a": {"required": ["c"]}}, "properties":'
        ' {"c": {"const": 1}}}',
        BASIC,
        ["a", "b", "c"],
    ),
    (
        "not-obj",
        '{"type": "object", "not": {"patternProperties": {"^a": {"type": "string"}}},'
        ' "maxProperties": 1}',
        BASIC,
        ["a", "ab", "b"],
    ),
    (
        "prefix",
        '{"type": "array", "prefixItems": [{"type": "integer"}, {"type": "string"}], "items": false}',
        BASIC,
        [],
    ),
    (
        "contains",
        '{"type": "array", "contains": {"type": "string"}, "minContains": 2, "maxContains": 2}',
        BASIC,
        [],
    ),
    (
        "unique",
        '{"type": "array", "items": {"enum": ["a", "b", 1]}, "uniqueItems": true, "maxItems": 3}',
        ["a", "b", F(1), F(2)],
        [],
    ),
    (
        "min-items",
        '{"type": "array", "minItems": 2, "items": {"type": "boolean"}}',
        BASIC,
        [],
    ),
    ("oneof", '{"oneOf": [{"type": "integer"}, {"minimum": 2}]}', NUMS + ["a"], []),
    (
        "anyof",
        '{"anyOf": [{"type": "string", "maxLength": 1}, {"type": "null"}]}',
        BASIC,
        [],
    ),
    (
        "ifthen",
        '{"type": "object", "if": {"properties": {"k": {"const": "a"}}, "required": ["k"]},'
        ' "then": {"required": ["x"]}, "else": {"maxProperties": 1}}',
        ["a", "b", F(1)],
        ["k", "x"],
    ),
    (
        "ref",
        '{"$defs": {"p": {"type": "integer", "minimum": 1}}, "type": "array", "items": {"$ref": "#/$defs/p"}}',
        NUMS,
        [],
    ),
    (
        "ref-id",
        '{"$id": "https://schemas.local/a/root.json", "$defs": {"q": {"$id": "sub/q.json",'
        ' "$defs": {"r": {"type": "string"}}, "$ref": "#/$defs/r"}}, "$ref": "sub/q.json"}',
        BASIC,
        [],
    ),
    (
        "recursive",
        '{"$defs": {"t": {"type": "object", "properties": {"c": {"$ref": "#/$defs/t"}},'
        ' "additionalProperties": false}}, "$ref": "#/$defs/t"}',
        [None, F(1)],
        ["c", "d"],
    ),
    (
        "unsat-req",
        '{"type": "object", "required": ["a"], "propertyNames": {"enum": ["b"]}}',
        BASIC,
        ["a", "b"],
    ),
    (
        "unsat-contains",
        '{"type": "array", "contains": true, "minContains": 3, "maxItems": 2}',
        BASIC,
        [],
    ),
    ("unsat-oneof", '{"oneOf": [{"type": "string"}, {"type": "string"}]}', BASIC, []),
    ("zero", '{"type": "number", "minimum": 0, "maximum": 0}', NUMS, []),
    ("bool-false", "false", BASIC, []),
    (
        "nested-not",
        '{"type": "array", "not": {"items": {"type": "integer"}}, "maxItems": 2}',
        BASIC,
        [],
    ),
    ("time", '{"type": "string", "format": "time"}', STRS, []),
    ("date-time", '{"type": "string", "format": "date-time"}', STRS, []),
    ("ipv6", '{"type": "string", "format": "ipv6"}', STRS, []),
    ("email", '{"type": "string", "format": "email"}', STRS, []),
    ("uuid", '{"type": "string", "format": "uuid"}', STRS, []),
    (
        "odd-names",
        '{"type": "object", "properties": {"a\\"b": {"type": "integer"}, "c\\\\d": {"type": "string"},'
        ' "\\u00e9": {"type": "null"}}, "additionalProperties": false, "minProperties": 1}',
        BASIC,
        ['a"b', "c\\d", "\u00e9", "e"],
    ),
    (
        "pat-vs-add",
        '{"type": "object", "properties": {"ab": {"type": "string"}}, "patternProperties": {"^a":'
        ' {"type": "string", "maxLength": 1}}, "additionalProperties": false}',
        BASIC,
        ["a", "ab", "b"],
    ),
    (
        "not-contains",
        '{"type": "array", "not": {"contains": {"type": "integer"}}, "minItems": 1, "maxItems": 2}',
        BASIC,
        [],
    ),
    (
        "nested-max",
        '{"type": "object", "properties": {"o": {"type": "object", "maxProperties": 1,'
        ' "minProperties": 1}}, "required": ["o"]}',
        [F(1), "a"],
        ["o", "p"],
    ),
    (
        "int-lexical",
        '{"type": "integer", "minimum": 0, "maximum": 1}',
        [F(0), F(1)],
        [],
    ),
    ("excl-zero", '{"type": "number", "exclusiveMinimum": 0}', NUMS, []),
    (
        "huge-max-items",
        '{"type": "array", "maxItems": 1000000000}',
        [F(1), "a"],
        [],
    ),
    (
        "huge-min-items-contains",
        '{"type": "array", "minItems": 1000000000, "contains": {"const": 1},'
        ' "maxContains": 2}',
        [F(1), F(2)],
        [],
    ),
    (
        "long-gap-contains",
        '{"type": "array", "items": {"enum": [1, 2]}, "maxItems": 40,'
        ' "contains": {"const": 2}, "minContains": 2, "maxContains": 2}',
        [F(1), F(2)],
        [],
    ),
]

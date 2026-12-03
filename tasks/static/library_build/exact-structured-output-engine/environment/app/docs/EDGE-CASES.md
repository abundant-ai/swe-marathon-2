# Edge cases

Each example gives a schema, a whitespace mode, the response so far, and whether a few tokens are allowed next (PROTOCOL.md), with the reason. `eos` is the end of the response. Responses and tokens are shown as text, where `<sp>`, `<nl>` and `<tab>` stand for a raw space, newline and tab, and `<HH>` for any other raw byte that is a control character or not a whole UTF-8 character. Escapes such as `\n` are the two characters of the escape.

## E01. Nothing before the value

Schema `{"type": "integer"}`, mode `ws:2`, response so far: empty

- `<sp>`: refused. There is no gap before the first token, in every mode.
- `<nl>`: refused. The same for a newline.
- `7`: allowed. A number may start the response.

## E02. Gap length

Schema `{"type": "array"}`, mode `ws:2`, response so far: `[`

- `<sp><sp>`: allowed. Two bytes fit a gap of ws:2.
- `<sp><sp><sp>`: refused. Three bytes do not.
- `<tab>`: refused. A tab is not whitespace in any mode.

## E03. Nothing after the document

Schema `{"type": "array"}`, mode `ws:1`, response so far: `[1]`

- `<sp>`: refused. There is no gap after the last token.
- eos: allowed. The response is a complete valid document.

## E04. A number can end the response or go on

Schema `{"type": "integer"}`, mode `compact`, response so far: `12`

- eos: allowed. 12 is a complete valid document.
- `3`: allowed. 123 is one too.
- `.`: allowed. 12.0 is still an integer.

## E05. Integer digits

Schema `{"type": "number"}`, mode `compact`, response so far: `123456789012`

- `3`: refused. At most 12 integer digits.
- `.5`: allowed. A fraction may follow.

## E06. Fraction digits

Schema `{"type": "number"}`, mode `compact`, response so far: `0.12345678`

- `9`: refused. At most 8 fraction digits.
- eos: allowed. A complete number.

## E07. No exponent, no leading zero

Schema `{"type": "number"}`, mode `compact`, response so far: `1`

- `e`: refused. Numbers have no exponent.
- `E2`: refused. In either case.

## E08. Leading zeros

Schema `{"type": "number"}`, mode `compact`, response so far: `0`

- `1`: refused. 01 is not a number.
- `.`: allowed. 0. can become 0.5.

## E09. Minus zero is zero

Schema `{"type": "integer", "minimum": 0}`, mode `compact`, response so far: `-`

- `0`: allowed. -0 is the value 0.
- `1`: refused. Every completion of -1 is below 0.

## E10. Minus zero is not above zero

Schema `{"type": "number", "exclusiveMinimum": 0}`, mode `compact`, response so far: empty

- `-`: refused. Every number that starts with a minus is 0 or below.
- `0`: allowed. 0.5 is above 0.

## E11. Whole-valued integers

Schema `{"type": "integer"}`, mode `compact`, response so far: `1.`

- `0`: allowed. 1.0 is an integer.
- `5`: refused. 1.5 is not, and nothing written after it can change that.
- `00`: allowed. 1.00 is an integer too.

## E12. Exact decimal multiples

Schema `{"type": "number", "multipleOf": 0.1}`, mode `compact`, response so far: `0.3`

- eos: allowed. 0.3 / 0.1 is exactly 3.
- `5`: refused. 0.35 is not a multiple of 0.1, and neither is any longer completion.

## E13. A window with one value

Schema `{"type": "number", "exclusiveMinimum": 0.41, "exclusiveMaximum": 0.43, "multipleOf": 0.06}`, mode `compact`, response so far: `0.4`

- `2`: allowed. 0.42 is the only number in the window that is a multiple of 0.06.
- `1`: refused. 0.41 and every 0.41... are at or below the minimum, or not multiples.
- `3`: refused. 0.43 and above are outside the window.

## E14. Trailing zeros keep the value

Schema `{"type": "number", "exclusiveMinimum": 0.41, "exclusiveMaximum": 0.43, "multipleOf": 0.06}`, mode `compact`, response so far: `0.42`

- `0`: allowed. 0.420 is the value 0.42.
- `1`: refused. 0.421 is not a multiple of 0.06.
- eos: allowed. 0.42 is valid.

## E15. Enums compare values

Schema `{"enum": [1, "1"]}`, mode `compact`, response so far: `1.0`

- eos: allowed. 1.0 equals 1.
- `1`: refused. 1.01 equals nothing listed.

## E16. Escapes count as their character

Schema `{"const": "A"}`, mode `compact`, response so far: `"\u00`

- `4`: allowed. \u0041 is A.
- `5`: refused. \u005. is not A.

## E17. Hex digits in either case

Schema `{"const": "\u00e9"}`, mode `compact`, response so far: `"\u00`

- `E9`: allowed. \u00E9 is the same character.
- `e9`: allowed. And so is \u00e9.

## E18. A lone low surrogate

Schema `{"type": "string"}`, mode `compact`, response so far: `"\u`

- `DC`: refused. \uDC.. can only be a lone low surrogate.
- `D83D`: allowed. A high surrogate, which a low one may follow.

## E19. A high surrogate needs its pair

Schema `{"type": "string"}`, mode `compact`, response so far: `"\ud83d`

- `\`: allowed. A low-surrogate escape may follow.
- `"`: refused. The high surrogate would be alone.
- `x`: refused. The same.

## E20. Raw control characters

Schema `{"type": "string"}`, mode `compact`, response so far: `"`

- `<tab>`: refused. A raw tab is a control character.
- `\t`: allowed. An escaped tab is fine.
- `<7F>`: allowed. U+007F may be written raw.

## E21. Lengths count characters

Schema `{"type": "string", "maxLength": 1}`, mode `compact`, response so far: `"`

- `😀"`: allowed. One character, four bytes.
- `\ud83d\ude00"`: allowed. The same character, escaped.
- `ab`: refused. Two characters.

## E22. Tokens that end inside a character

Schema `{"type": "string", "maxLength": 1}`, mode `compact`, response so far: `"a`

- `<C3>`: refused. Whatever character C3 starts, the string would be two characters long.
- `"`: allowed. A one-character string.

## E23. Bytes that cannot be UTF-8

Schema `{"type": "string"}`, mode `compact`, response so far: `"`

- `<C3>`: allowed. The start of a two-byte character.
- `<ED><A0>`: refused. ED A0 would encode a surrogate.
- `<C0>`: refused. C0 is never a UTF-8 byte.

## E24. Names compare after unescaping

Schema `{"type": "object", "properties": {"a": {"type": "integer"}}, "additionalProperties": false}`, mode `compact`, response so far: `{"\u006`

- `1`: allowed. \u0061 is the name a.
- `2`: refused. \u0062 is b, which this object may not have.

## E25. A name twice is invalid

Schema `{"type": "object", "properties": {"a": {"type": "integer"}, "ab": {"type": "integer"}}}`, mode `compact`, response so far: `{"a":1,"\u0061`

- `"`: refused. A second member named a.
- `b`: allowed. The name ab is still free.

## E26. Members in any order

Schema `{"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}, "required": ["a", "b"], "additionalProperties": false}`, mode `compact`, response so far: `{`

- `"b`: allowed. B may come first.
- `}`: refused. A and b are required.

## E27. Required members before the end

Schema `{"type": "object", "required": ["a"]}`, mode `compact`, response so far: `{"b":1`

- `}`: refused. A is missing and nothing can follow the closing brace.
- `,`: allowed. A may still come.

## E28. Counting members

Schema `{"type": "object", "minProperties": 2, "maxProperties": 2}`, mode `compact`, response so far: `{"x":1`

- `}`: refused. One member is too few.
- `,`: allowed. A second member may follow.

## E29. Names under propertyNames

Schema `{"type": "object", "propertyNames": {"maxLength": 1}}`, mode `compact`, response so far: `{"a`

- `b`: refused. The name would be two characters long.
- `":`: allowed. The name a.

## E30. Pattern names and additional members

Schema `{"type": "object", "patternProperties": {"^x": {"type": "integer"}}, "additionalProperties": false}`, mode `compact`, response so far: `{`

- `"xy":`: allowed. Xy matches ^x.
- `"y`: refused. No name starting with y matches ^x, and additional members are not allowed.

## E31. dependentRequired

Schema `{"type": "object", "properties": {"a": {}, "b": {}}, "dependentRequired": {"a": ["b"]}, "additionalProperties": false}`, mode `compact`, response so far: `{"a":1`

- `}`: refused. A is present, so b must be too.
- `,"b":2}`: allowed. Now both are present.

## E32. A pattern is a search

Schema `{"type": "string", "pattern": "b"}`, mode `compact`, response so far: `"a`

- `"`: refused. The string a has no b.
- `b"`: allowed. Ab has one.

## E33. Anchors

Schema `{"type": "string", "pattern": "^a+$"}`, mode `compact`, response so far: `"aa`

- `b`: refused. Every completion of aab has a b before the end.
- `"`: allowed. Aa matches.

## E34. Patterns and lengths together

Schema `{"allOf": [{"pattern": "^[xy]*$"}, {"pattern": "yx"}, {"minLength": 3}, {"maxLength": 3}]}`, mode `compact`, response so far: `"x`

- `x`: refused. Neither xxx nor xxy has yx.
- `yx"`: allowed. Xyx.
- `"`: refused. X is too short.

## E35. Calendar dates

Schema `{"type": "string", "format": "date"}`, mode `compact`, response so far: `"1900-02-2`

- `9`: refused. 1900 is not a leap year.
- `8`: allowed. February 28 exists.

## E36. Leap centuries

Schema `{"type": "string", "format": "date"}`, mode `compact`, response so far: `"2000-02-2`

- `9`: allowed. 2000 is a leap year.

## E37. IPv4 without leading zeros

Schema `{"type": "string", "format": "ipv4"}`, mode `compact`, response so far: `"0`

- `1`: refused. 01 is not allowed.
- `.`: allowed. 0. starts 0.x.x.x.

## E38. Exactly one branch of oneOf

Schema `{"oneOf": [{"type": "integer", "minimum": 0}, {"type": "number", "maximum": 10}]}`, mode `compact`, response so far: `5`

- eos: refused. 5 satisfies both branches.
- `0`: allowed. 50 satisfies only the first.
- `.5`: allowed. 5.5 satisfies only the second.

## E39. not

Schema `{"type": "string", "not": {"enum": ["no"]}}`, mode `compact`, response so far: `"no`

- `"`: refused. No is excluded.
- `pe"`: allowed. Nope is not.

## E40. if, then, else

Schema `{"type": "object", "properties": {"kind": {"enum": ["card", "wire"]}}, "required": ["kind"], "if": {"properties": {"kind": {"const": "card"}}}, "then": {"required": ["pan"]}}`, mode `compact`, response so far: `{"kind":"card"`

- `}`: refused. Kind is card, so pan is required.
- `,"pan":1}`: allowed. With pan.

## E41. Counting contained elements

Schema `{"type": "array", "contains": {"type": "integer"}, "minContains": 2, "maxContains": 2}`, mode `compact`, response so far: `[1,2,`

- `3]`: refused. A third integer.
- `3.5]`: allowed. 3.5 is not an integer, so it is not counted.
- `"x"`: allowed. A string is not counted.

## E42. prefixItems and items: false

Schema `{"type": "array", "prefixItems": [{"type": "integer"}, {"type": "string"}], "items": false}`, mode `compact`, response so far: `[1,"a"`

- `,`: refused. No third element is allowed.
- `]`: allowed. Two elements.

## E43. uniqueItems

Schema `{"type": "array", "items": {"enum": ["a", "b"]}, "uniqueItems": true, "maxItems": 3}`, mode `compact`, response so far: `["a","b"`

- `,`: refused. A third element would repeat a or b.
- `]`: allowed. Two distinct elements.

## E44. Dead ends are refused early

Schema `{"type": "string", "maxLength": 2, "pattern": "^ab"}`, mode `compact`, response so far: `"a`

- `c`: refused. No completion of ac matches ^ab within two characters.
- `b`: allowed. Ab.

## E45. References with base URIs

Schema `{"$id": "https://schemas.local/a/b.json", "$defs": {"x": {"$id": "c.json", "type": "integer"}}, "$ref": "c.json"}`, mode `compact`, response so far: empty

- `1`: allowed. C.json resolves to https://schemas.local/a/c.json, an integer.
- `"`: refused. A string is not an integer.

## Compile answers

- `{"type": "number", "minimum": 1000000000000}`: `unsat`. No number with 12 integer digits reaches it.
- `{"type": "integer", "multipleOf": 0.5, "exclusiveMinimum": 0.6, "exclusiveMaximum": 0.9}`: `unsat`. No integer lies strictly between 0.6 and 0.9.
- `{"type": "object", "required": ["a"], "propertyNames": {"enum": ["b"]}}`: `unsat`. The only allowed name is b, but a is required.
- `{"oneOf": [{"type": "string"}, {"type": "string"}]}`: `unsat`. Every string satisfies both branches.
- `{"type": "array", "contains": {}, "minContains": 3, "maxItems": 2}`: `unsat`. Three matching elements do not fit in two.
- `{"type": "string", "pattern": "(a)\\1"}`: `unsupported`. A backreference.
- `{"$defs": {"a": {"allOf": [{"$ref": "#/$defs/a"}]}}, "type": "string"}`: `unsupported`. A reference cycle through allOf only, even in an unused definition.
- `{"type": "array", "uniqueItems": true}`: `unsupported`. UniqueItems outside its supported form.
- `{"type": "string", "minLength": 2, "unevaluatedProperties": false}`: `unsupported`. An out-of-scope keyword.
- `{"type": "string", "format": "hostname"}`: `ok`. An unlisted format has no effect.

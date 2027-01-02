# The output language

A response is a sequence of bytes. A **document** is a response that is exactly one JSON value
(RFC 8259) written under the rules below. A document is **valid under a schema** when it is a document
and its value satisfies the schema (DIALECT.md). Anything RFC 8259 allows and this page does not is
outside the output language.

## Encoding

- The response is UTF-8. Every raw byte sequence must be well-formed UTF-8 (Unicode Table 3-7): no
  overlong forms, no encoded surrogates (ED A0..ED BF), nothing above U+10FFFF.
- A token may end in the middle of a character, or start in the middle of one. Only the bytes of the
  whole response matter.

## Values

- `null`, `true`, `false` as in RFC 8259.
- **Numbers**: an optional `-`, then an integer part of 1 to 12 digits with no leading zero (a single
  `0` is allowed), then optionally a dot and 1 to 8 fraction digits, then optionally an exponent: `e` or
  `E`, an optional `+` or `-`, and exactly one digit.
  - Pattern: `-?(0|[1-9][0-9]{0,11})(\.[0-9]{1,8})?([eE][+-]?[0-9])?`
  - So `-0`, `0.0`, `1.50`, `999999999999.99999999`, `1e2`, `2.5E-3`, `-0e+5` and `0.12345678e-9` are
    numbers; `01`, `1.`, `.5`, `+1`, `1e`, `1e+`, `1e10`, `1.e2`, `1234567890123` and `0.123456789` are
    not.
  - A number's value is its exact decimal value: the part before the exponent times 10 to the power of
    the exponent. `-0`, `0.00` and `0e5` are the value 0; `1.0`, `1`, `10e-1` and `0.1E1` are the same
    value, and so are `1.5e1` and `15`. The limits above are on how a number is written, not on its value:
    `1234567890123` and `0.123456789` are not numbers, but `123456789012.3e1` and `1.23456789e-1` are,
    with those values.
- **Strings**: `"` ... `"`. Between the quotes:
  - any Unicode scalar value written raw in UTF-8, except `"`, `\` and the control characters U+0000 to
    U+001F (U+007F and everything above are allowed raw);
  - or an escape: `\"` `\\` `\/` `\b` `\f` `\n` `\r` `\t`, or `\u` followed by 4 hex digits in either
    case.
  - `\uD800`..`\uDBFF` (a high surrogate) must be followed at once by `\uDC00`..`\uDFFF` (a low
    surrogate); the pair is one character, U+10000 or above. Any other escaped surrogate is invalid,
    so `\uDC00` alone, `\uD800` followed by anything but a low-surrogate escape, and two high surrogates
    in a row are all invalid.
  - The string's value is the sequence of characters after unescaping. `"A"` and `"A"` are the
    same string; `"😀"` and `"😀"` are the same one-character string.
- **Arrays** and **objects** as in RFC 8259.
- **Member names** are strings and compare by value after unescaping. An object in which two members
  have the same name, however each is spelled, is not a document (`{"a":1,"a":2}` is invalid).
  Member order is free: members may come in any order.

## Whitespace modes

The schema is compiled for one whitespace mode (PROTOCOL.md):

- `compact`: no whitespace anywhere outside strings.
- `ws:k`, k from 1 to 4: each **gap** of the document holds 0 to k bytes, each a space (0x20) or a
  newline (0x0A), in any mix. Nothing else counts as whitespace.

A gap is the place between two adjacent tokens of the document, where the document's tokens are the
punctuation `{ } [ ] : ,` and the scalar values (strings, numbers, `true`, `false`, `null`). There is no
gap before the first token or after the last: a response never starts with whitespace, and a complete
document is never followed by anything.

Examples in `ws:2`: `{ "a":  1}` and `[\n1 ,2]` are documents; `{   "a":1}` (three spaces) and ` [1]`
(a leading space) are not.

## Ends

A complete document is the end of the response. A response such as `12` is a complete document, and
may also continue (`123`); `"a"` cannot continue at all.

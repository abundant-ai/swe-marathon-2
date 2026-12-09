# The schema dialect

Customers send JSON Schema, draft 2020-12, restricted to the keywords and forms on this page. A schema
is a UTF-8 JSON text whose value is an object or a boolean. Values are compared and measured as
LEXICAL.md says: numbers by exact decimal value, strings by characters (Unicode scalar values) after
unescaping.

## Keywords

Every keyword below applies only to values of its type and holds trivially for values of other types
(`"minimum": 5` holds for every string).

**Any type**
- `type`: one name or a non-empty array of distinct names among `null`, `boolean`, `number`,
  `integer`, `string`, `array`, `object`. `integer` means a number whose value is whole: `3`, `3.0`,
  `-0` and `3.5e1` are integers, `3.5` is not.
- `enum` (an array) and `const`: the value equals one of the listed values, by JSON equality: same type,
  and for numbers the same value (`1` equals `1.0`), for strings the same characters. Only scalars
  (null, booleans, numbers, strings) may be listed. An empty `enum` is allowed; no value satisfies it.
- `allOf`, `anyOf` (non-empty arrays of schemas): all of them hold; at least one holds.
- `oneOf` (a non-empty array): exactly one of them holds.
- `not`: the schema does not hold.
- `if`, `then`, `else`: when `if` holds, `then` must hold, otherwise `else` must; a missing `then` or
  `else` holds. Without `if`, `then` and `else` have no effect.
- `$ref`, `$defs`, `$id`: below.
- Boolean schemas: `true` holds for every value, `false` for none.

**Numbers** (`minimum`, `maximum`, `exclusiveMinimum`, `exclusiveMaximum`, `multipleOf`): each is a JSON
number; `multipleOf` is greater than 0. `v` is a multiple of `d` when `v / d` is an integer, exactly
(0.3 is a multiple of 0.1).

**Strings** (`minLength`, `maxLength`, `pattern`, `format`): lengths count characters, so `"😀"` has
length 1. `pattern` holds when the pattern matches **somewhere** in the string (it is a search, not a
whole match; use `^` and `$` to anchor). `format` is checked for the names in the Formats section; any
other format name has no effect.

**Objects**
- `properties` (name -> schema): a member with that name must satisfy the schema.
- `patternProperties` (pattern -> schema): a member whose name the pattern matches (as a search) must
  satisfy the schema. A member can be subject to several of these and to `properties` at once.
- `additionalProperties` (schema): a member whose name is neither in `properties` nor matched by any
  pattern of `patternProperties` **of the same schema object** must satisfy it.
- `propertyNames` (schema): every member name, as a string value, must satisfy it.
- `required` (array of distinct names), `minProperties`, `maxProperties` (counts of members).
- `dependentRequired` (name -> array of distinct names): when the member is present, the listed members
  must be too.
- `dependentSchemas` (name -> schema): when the member is present, the whole object must satisfy the
  schema.

**Arrays**
- `prefixItems` (array of schemas): element i satisfies schema i, for every i the array reaches.
- `items` (schema): every element after those `prefixItems` covers satisfies it (all of them when there
  is no `prefixItems`).
- `contains` (schema) with `minContains` (default 1) and `maxContains`: the number of elements that
  satisfy `contains` is at least `minContains` and at most `maxContains`. `minContains: 0` removes the
  lower bound only: an array with no matching element satisfies `contains`, and `maxContains` still
  applies. Without `contains`, `minContains` and `maxContains` have no effect.
- `minItems`, `maxItems`.
- `uniqueItems`: `false` has no effect. `true` (no two elements equal) is supported only in this form:
  the same schema object also has `maxItems` of at most 8, has no `prefixItems`, and has an `items`
  object made only of `enum` or `const` (with `type` and annotations allowed beside them); and it is
  never in a negated place: under an odd number of `not`, in an `if` schema, in a branch of a `oneOf`, or
  in a `contains` schema that has `maxContains`, counting what these reach through `$ref` and through
  the keywords that apply to members and elements.

Counts (`minLength`, `maxLength`, `minProperties`, `maxProperties`, `minItems`, `maxItems`,
`minContains`, `maxContains`) are non-negative integers (`2.0` is accepted as 2).

**The kind of each keyword's value.** A value of any other kind makes the schema unsupported.

| Keywords | Value |
| --- | --- |
| `type` | one of the seven names, or a non-empty array of distinct names |
| `enum` | an array (possibly empty) of scalars |
| `const` | a scalar |
| `allOf`, `anyOf`, `oneOf` | a non-empty array of schemas |
| `prefixItems` | an array (possibly empty) of schemas |
| `not`, `if`, `then`, `else`, `items`, `contains`, `additionalProperties`, `propertyNames` | a schema |
| `properties`, `patternProperties`, `dependentSchemas`, `$defs` | an object whose values are schemas (the names of `patternProperties` are patterns) |
| `required` | an array (possibly empty) of distinct strings |
| `dependentRequired` | an object whose values are arrays of distinct strings |
| `minimum`, `maximum`, `exclusiveMinimum`, `exclusiveMaximum` | a number |
| `multipleOf` | a number greater than 0 |
| the counts above | a non-negative integer |
| `pattern` | a string, a pattern of the subset below |
| `format` | a string |
| `uniqueItems` | `true` or `false` |
| `$ref`, `$id` | a string |

A schema is an object or `true` or `false`. Annotations may have values of any kind.

## Patterns

Patterns use this subset of ECMA-262 regular expressions, with the `u` flag's code-point semantics:
- literal characters and the escapes `\t \n \v \f \r \0 \xHH \uHHHH \u{H...}` and `\` before any of
  `^ $ \ . * + ? ( ) [ ] { } | /`;
- `.` (any character but `\n`, `\r`, U+2028 and U+2029);
- classes `[...]` and `[^...]` with ranges, and `\d \D \w \W \s \S` (ASCII digits; ASCII letters, digits
  and `_`; and ECMA-262 white space and line terminators), inside or outside classes; `\b` inside a class
  is backspace, and `\-` inside a class is a hyphen. In a class, a `-` first or last is a hyphen; between
  two characters it makes a range, which must not run backwards; a class escape cannot be either end of a
  range (that is a syntax error). `[]` matches no character and `[^]` matches any character, a newline
  included. A `[` inside a class is itself; outside a class, a lone `]`, `{` or `}` is a syntax error;
- groups `( )` and `(?: )`, alternation `|`;
- quantifiers `* + ? {n} {n,} {n,m}` (bounds up to 1000) and their lazy forms, which match the same
  strings;
- `^` and `$`, which match only at the start and the end of the whole string.

Anything else, such as backreferences, lookaround, named groups, `\b` outside a class, `\p{...}`, flags,
or a syntax error, makes the schema unsupported. An escaped lone surrogate matches no character.

## Formats

`format` is an assertion for these names (ABNF-style, uppercase `T` and `Z` only):

- `date`: `YYYY-MM-DD`, years 0000 to 9999, a real calendar date (February 29 only in leap years:
  divisible by 4, and by 400 for century years; year 0000 is a leap year).
- `time`: `HH:MM:SS`, optional `.` with one or more digits, then `Z` or `+HH:MM` / `-HH:MM`. Hours 00-23,
  minutes 00-59, seconds 00-59 (no leap second); offset hours 00-23, minutes 00-59.
- `date-time`: a `date`, `T`, a `time`.
- `uuid`: 8-4-4-4-12 hex digits in either case, with hyphens; any version.
- `ipv4`: four decimal numbers 0-255 joined by dots, without leading zeros (`0` alone is fine).
- `ipv6`: the text forms of RFC 4291 section 2.2, including `::` compression and a final dotted IPv4
  part; groups of 1 to 4 hex digits in either case; no zone index.
- `email`: `local@domain`, where both parts are dot-atoms (RFC 5322 section 3.2.3): runs of the
  characters `A-Z a-z 0-9 ! # $ % & ' * + - / = ? ^ _ ` { | } ~`, joined by single dots, with no dot at
  either end.

## References

- The base URI of the root is `https://schemas.local/root.json` unless the root has `$id`.
- `$id` (a string without a non-empty fragment) gives the schema object it is in a new base URI,
  resolved against the enclosing base (RFC 3986 section 5). That schema object is then a resource with
  that URI. Two resources with one URI make the schema unsupported.
- `$ref` (a string) is resolved against the base URI of the schema object it is in; that object's own
  `$id`, when it has one, comes first. The part before `#` must be the URI of a resource of the same
  document; the fragment is empty (the resource itself) or a JSON pointer into the resource (`~0` is
  `~`, `~1` is `/`, and percent-encoding is decoded first). It must reach a schema.
- `$ref` applies beside the other keywords of its schema object: all of them must hold.
- A reference to anything that is not in the document, or that does not resolve, makes the schema
  unsupported: the engine never loads schemas from elsewhere.
- References may be recursive, but every cycle of references must pass through at least one of
  `properties`, `patternProperties`, `additionalProperties`, `items`, `prefixItems` or `contains`.
  A cycle through other keywords only (for example `{"$defs": {"a": {"allOf": [{"$ref": "#/$defs/a"}]}}}`)
  makes the schema unsupported.

## Out of scope

The schema is **unsupported** when anywhere in it:
- one of these keywords appears: `unevaluatedProperties`, `unevaluatedItems`, `$dynamicRef`,
  `$dynamicAnchor`, `$anchor`, `$recursiveRef`, `$recursiveAnchor`, `dependencies`, `contentSchema`;
- `enum` or `const` lists an array or an object;
- a pattern is outside the subset above;
- `uniqueItems: true` is outside its supported form;
- a reference is out of reach or cycles as above;
- a keyword of this page has a value of the wrong kind (a string `minimum`, a negative count, an empty
  `anyOf`, ...), a schema is neither an object nor a boolean, the text is not JSON, or an object of the
  schema repeats a member name.

This applies to every subschema in the document, whether or not anything refers to it (`$defs` entries
included). Annotations (`title`, `description`, `default`, `examples`, `$comment`, `$schema`,
`deprecated`, `readOnly`, `writeOnly`, `contentEncoding`, `contentMediaType`) and keywords this page does
not name are ignored.

## Compile answers

- `unsupported` when the schema is out of scope as above, whatever else is true of it.
- Otherwise `unsat` when no document of the output language (LEXICAL.md) is valid under it. That takes
  the output language's limits into account: a number the schema needs but that LEXICAL.md cannot write
  (too many digits before or after the point for every exponent from -9 to 9) is not a document, so a
  schema whose numbers all need such spellings is unsat.
- Otherwise `ok`.

## Sizes

Schemas are at most 40 KB of JSON, nested at most 6 schema objects deep along any path of keywords, with
`enum` of at most 2,000 values, `anyOf`/`oneOf` of at most 64 branches, and `minLength`, `maxLength`,
`minProperties`, `maxProperties`, `minContains` and `maxContains` of at most 100,000. `minItems` and
`maxItems` may be any count.

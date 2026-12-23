# Formats and conventions

Section numbers such as "EXI 8.5.4" refer to `/app/docs/exi-format-1.0-second-edition.html`.

## 1. The options file

A JSON object. Every key is optional; an absent key takes the default shown.

| Key | Values | Default | EXI option |
| --- | --- | --- | --- |
| `alignment` | `"bit-packed"`, `"byte-alignment"`, `"pre-compression"` | `"bit-packed"` | alignment (EXI 5.4) |
| `compression` | `true`, `false` | `false` | compression; when `true`, `alignment` is absent |
| `strict` | `true`, `false` | `false` | strict |
| `fragment` | `true`, `false` | `false` | fragment |
| `preserve` | object with `comments`, `pis`, `prefixes`, `lexicalValues`, each `true` or `false` | all `false` | Preserve.comments, .pis, .prefixes, .lexicalValues |
| `valueMaxLength` | non-negative integer | unbounded | valueMaxLength |
| `valuePartitionCapacity` | non-negative integer | unbounded | valuePartitionCapacity |
| `blockSize` | positive integer | 1000000 | blockSize |
| `datatypeRepresentationMap` | list of `{"type": [uri, local], "representation": [uri, local]}` | none | datatypeRepresentationMap (EXI 7.4); every representation is one of the built-in EXI datatype representations of EXI table 7-1 |
| `schemaId` | a string, or `{"nil": true}` | absent | schemaId; it matters only when the options document is written (section 6) |
| `header` | object with `cookie` and `options`, each `true` or `false` | both `false` | whether the header starts with the EXI cookie, and whether it carries the EXI options document |
| `canonical` | `true`, `false` | `false` | Canonical EXI (`/app/docs/canonical-exi.html`); see section 6 |

The same options file is given to `decode`. When the stream's header carries an options document,
the options in it govern the body.

## 2. Input documents

`encode` reads UTF-8 XML. The documents follow these conventions, so no choice is left to the
encoder:

- Attributes are written in the order they are to be encoded: `xsi:type` first, `xsi:nil` second,
  then the others sorted by local name and then by namespace URI.
- Namespace declarations are written in the order their NS events are to be encoded.
- No text node consists only of whitespace, and no text or attribute value begins or ends with
  whitespace or contains a tab, line feed, carriage return or two spaces in a row (comments and
  processing instructions excepted).
- No document has a DOCTYPE, entity references other than the five predefined ones, or the
  attribute `xml:space`.
- With `fragment` on, the file holds one wrapper element in no namespace with no attributes and no
  namespace declarations. Its child elements, comments and processing instructions are the
  fragment; the wrapper itself gives no event.

## 3. The event list

`/app/tools/xml2events.py` defines the events a document gives under an options file; the error
report counts events in this list, starting from 0 for SD. In short:

- The list starts with SD and ends with ED.
- Each element gives SE (namespace URI, local name, prefix). When prefixes are preserved, NS
  events follow, one per namespace declaration on the element, in document order; an NS event's
  local-element-ns flag is true when its prefix and URI are the element's. Then come the AT events
  in the order written. Then the content, then EE.
- Adjacent character data (CDATA sections included) merge into one CH. An element with no
  character data gives no CH.
- Comments and processing instructions give CM and PI only when they are preserved. Otherwise they
  give nothing, and the text on either side of them merges.
- The value of `xsi:type` is resolved against the namespace declarations in scope, the default
  namespace included. A prefix with no declaration in scope gives the URI "" and the whole value as
  the local name (EXI 8.5.4.4.1).

## 4. Decoded events

`decode` writes one JSON object per line, one per event, in stream order:

| Event | Object |
| --- | --- |
| SD | `{"e": "SD"}` |
| ED | `{"e": "ED"}` |
| SE | `{"e": "SE", "uri": U, "local": L}`, plus `"prefix": P` when prefixes are preserved |
| EE | `{"e": "EE"}` |
| AT | `{"e": "AT", "uri": U, "local": L, "v": VALUE}`, plus `"prefix": P` when prefixes are preserved |
| CH | `{"e": "CH", "v": VALUE}` |
| NS | `{"e": "NS", "uri": U, "prefix": P, "local": B}` where B is the local-element-ns flag |
| CM | `{"e": "CM", "text": T}` |
| PI | `{"e": "PI", "target": T, "data": D}` |

An SE's prefix is resolved as EXI 7.1.7 describes (an NS event with local-element-ns true that
follows the SE gives the prefix); it is `null` when it cannot be resolved. Values are rendered by
the datatype representation that carried them, as one-key objects:

| Representation | VALUE |
| --- | --- |
| String (any untyped value, every String value, string table hits) | `{"s": text}` |
| Enumeration | `{"e": lexical}`: the enumeration value at the decoded position, exactly as written in the schema's `value` attribute |
| Boolean | `{"b": "true"}` or `{"b": "false"}`; with pattern facets, one of `"false"`, `"0"`, `"true"`, `"1"` |
| Integer, Unsigned Integer, n-bit integer | `{"i": decimal digits}`, with a leading `-` for negative values |
| Decimal | `{"d": S I "." F}`: S is `-` when the sign is negative, else empty; I is the integral part in decimal; F is the decimal digits of the reversed fractional part, reversed back (a fractional part of 0 gives `"0"`) |
| Float | `{"f": M "E" X}` with the decoded mantissa and exponent in decimal, or `{"f": "INF"}`, `{"f": "-INF"}`, `{"f": "NaN"}` |
| Date-Time | `{"t": lexical}`: the year with at least four digits (a leading `-` when negative), month, day, hours, minutes and seconds with two digits each, fractional seconds as `.` plus the reversed digits reversed back when present, and the time zone as `Z` for a zero offset or `+hh:mm` / `-hh:mm`; each XML Schema type uses its own lexical layout |
| Binary | `{"x": lowercase hex of the bytes}` (for both hexBinary and base64Binary) |
| List | `{"l": [VALUE, ...]}` |
| QName (`xsi:type`) | `{"q": {"uri": U, "local": L}}`, plus `"prefix": P` when prefixes are preserved |

JSON strings may use any valid escaping; objects are compared as JSON values, so key order does
not matter.

## 5. The error report

When `strict` is on and the document cannot be represented, `encode` writes one line,
`{"error": KIND, "event": N}`, and exits with status 3. N is the index of the first event in the
event list (section 3) that cannot be represented. KIND is:

- `"value"` when a production of the current grammar matches the event's name, but the value
  cannot be represented by the datatype representation that production uses (for example a
  bounded integer outside its range, a string that is not one of the enumerated values, or a
  malformed date);
- `"structure"` otherwise: no production of the current grammar matches the event.

When strict grammars require an empty CH before an EE (EXI 8.5.4.1.3.1: the element's simple type
accepts the empty string and EE is not otherwise allowed), the encoder writes that CH and no error
arises.

## 6. The header and the options document

- With `header.cookie` the stream starts with `$EXI`.
- With `header.options` the header carries the EXI options document (EXI 5.4), encoded as an EXI
  body with the options schema and strict, bit-packed, schema-informed options. The document
  contains an element for each option that differs from its default and nothing else:
  `lesscommon`, `uncommon`, `preserve` and `common` appear only when one of their children does;
  `blockSize` appears only when it is not 1000000 and compression or pre-compression is on;
  `valueMaxLength` and `valuePartitionCapacity` appear whenever they are given;
  `datatypeRepresentationMap` elements appear in the order given (they are left out when lexical
  values are preserved), each holding two empty elements named by the two qnames; `schemaId`
  appears when given, as character data, or with `xsi:nil="true"` for `{"nil": true}`.
- With `canonical` on, the stream follows Canonical EXI: no cookie, the options document is always
  present, compression is replaced by pre-compression (in the options document and in the body),
  and `datatypeRepresentationMap` entries are sorted by the type's local name and then namespace.
  The input conventions of section 2 already give the event order Canonical EXI requires.
- With byte-alignment, pre-compression or compression, the header ends with zero bits up to a byte
  boundary.

## 7. Pre-compression and compression

Channels, blocks and compressed streams follow EXI section 9 exactly. With compression, each
compressed stream is a raw DEFLATE stream (RFC 1951, no zlib or gzip wrapper), and any valid
DEFLATE encoding of a stream's bytes is acceptable: what must be right is the bytes each stream
inflates to, and the number and order of the streams. A compressed stream with no bytes is not
written. With pre-compression the streams are written one after another without DEFLATE.

## 8. Conventions for choices the Recommendation leaves open

- **Floats.** A float's mantissa and exponent are taken from its lexical form (the digits with the
  point removed, and the exponent less the number of fraction digits), then written in the form
  Canonical EXI requires: a mantissa of 0 has exponent 0, and any other mantissa has no trailing
  zeros (`1.50` is mantissa 15 and exponent -1). INF, -INF and NaN use mantissas 1, -1 and 0.
- **Decimals.** A decimal whose integral and fractional parts are both 0 is written with a positive
  sign.
- **Date-Time.** FractionalSecs is present only when the fractional seconds are not 0.
- **String table.** A value found in its local partition is written as a local hit; otherwise, if
  found in the global partition, as a global hit.
- **Enumerations.** A value is compared with the enumerated values in the value space of the
  enumeration's base type; the enumerated values of the schemas here are all distinct.
- **Element wildcards with a list of namespaces.** Their `SE(uri:*)` productions are ordered, within
  the wildcard's place in schema order, as the namespaces are listed in its `namespace` attribute
  (`##targetNamespace` and `##local` stand where they are written; a repeated namespace keeps its
  first place). `AT(uri:*)` productions are sorted by URI, as EXI 8.5.4.3 says.
- **Prefixes.** An SE whose prefix is not yet in its prefix partition writes the compact
  identifier 0 for it (EXI 7.1.7).
- **`xsi:nil="false"`** is written like any other `xsi:nil` value: it is never dropped.
- **Typed values.** A value is written with the typed production whenever its datatype
  representation can represent it; only otherwise is the untyped production used. In built-in
  element grammars every attribute and character value is a String.
- **Attributes matched by `AT(*)`.** When a global attribute declaration exists for the
  attribute's qname, its value is typed by that declaration when it can be; when it cannot, the
  attribute is written with `AT(*) [untyped value]` (EXI 8.5.4.4.1).

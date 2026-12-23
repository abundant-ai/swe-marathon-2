# Scope

## XML Schema 1.0

In scope, wherever they occur in the schema documents given to the codec:

- `import` and `include` (including a document with no target namespace included into one with
  a target namespace); `elementFormDefault`, `attributeFormDefault` and `form`;
- global and local element and attribute declarations, references to them, and named and
  anonymous types;
- complex types with empty, simple, element-only and mixed content, derived by extension and by
  restriction, abstract or not;
- `sequence`, `choice` and `all`, nested, with any `minOccurs` and `maxOccurs` (bounded or
  unbounded), and named model groups and attribute groups;
- element wildcards (`any`) and attribute wildcards (`anyAttribute`) with every namespace
  constraint (`##any`, `##other`, `##local`, `##targetNamespace` and lists) and every
  `processContents` value, including attribute wildcards combined through extension and attribute
  groups;
- `nillable` elements, abstract elements and substitution groups of any depth, with members in
  other namespaces;
- `xsi:type` and `xsi:nil` in documents;
- every built-in datatype EXI maps (EXI table 7-1), list types, union types, lists of unions and
  unions of lists;
- the facets `enumeration`, `minInclusive`, `minExclusive`, `maxInclusive`, `maxExclusive`,
  `pattern` and `whiteSpace`, and every other facet (which EXI ignores);
- restricted character sets from patterns (EXI 7.1.10.1 and appendix E), including character
  class subtraction.

Out of scope (never present): `redefine`; `block`, `final`, `blockDefault` and `finalDefault`;
identity constraints (`key`, `keyref`, `unique`); notations; XML Schema 1.1; pattern escapes that
depend on the Unicode version (`\p`, `\P`, `\i`, `\I`, `\c`, `\C`, and any escape inside a class
subtraction).

The documents given to the codec are valid schemas: every content model obeys Unique Particle
Attribution, and every derivation is valid.

## EXI

In scope: everything in EXI Format 1.0 (Second Edition) except what is listed below, and Canonical
EXI as section 6 of `FORMATS.md` describes it. That includes the built-in and schema-informed
document, fragment and element grammars (the relaxed element fragment grammar included), strict
and non-strict grammars with every undeclared production, `xsi:type` and `xsi:nil`, every datatype
representation with restricted character sets, the string table with `valueMaxLength` and
`valuePartitionCapacity`, the preservation options, `datatypeRepresentationMap` with built-in
representations, byte alignment, pre-compression, compression with any block size, and the header
with the cookie and the options document.

Out of scope (never used): self-contained elements (`selfContained`), `Preserve.dtd` (DT and ER
events), user-defined datatype representations, the EXI Profile, and user-defined meta-data in the
options document.

Values never in the documents: calendar-invalid dates, second 60, hour 24, year 0, and floats
whose mantissa or exponent lies outside EXI's Float ranges. `xsi:type` does not occur together with
`Preserve.lexicalValues`.

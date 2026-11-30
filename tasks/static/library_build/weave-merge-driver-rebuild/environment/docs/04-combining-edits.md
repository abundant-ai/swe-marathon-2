# 4. Combining both sides' edits

When both sides changed one definition, or one gap, differently, the driver keeps both edits where
it can and boxes as little as it can. None of the ways below drops a line both sides kept. When
more than one could apply, the installed build shows which answers.

## 4.1 One definition, both sides

**[F-SAMEDEF]** The merged definition keeps our side's name. Where `diffy` 0.5.2's three-way line
merge combines the two edits cleanly, its text is the result. Outside Python, an edit that changes
only whitespace gives way to the other side's edit. Where neither does, the ways in the rest of this
chapter may combine the edits; otherwise one *both modified* box covers the definition.

**[F-DECORATORS]** Decorators (the leading `@` lines of a definition) merge as a set: decorators a
side removed are dropped and each side's new ones are added, over a body merged by lines. When both
sides added decorators to a Python or TypeScript definition and ours added one theirs did not, the
driver does not choose between them.

## 4.2 Containers, member by member

**[F-CONTAINER]** Classes, interfaces, enums and other definitions with a body of members merge
member by member. New members from both sides are kept, edits by different sides to different
members are combined, and a member both sides edited is merged on its own (section 1.6) or boxed on
its own. A member one side deleted is dropped when the other side left it alone, and boxed with an
empty section when the other side changed it. A side's reordering of the members is kept when it
alone reordered them.

## 4.3 The element union

**[F-ELEMENTS]** In Python, TypeScript and Go, the driver can unite both sides' work on a
collection: object, dict, map, struct, set, list, tuple and array
literals, import and export lists, `__all__`, switches, `const` groups, blocks and whole files. It
keeps both sides' insertions and their edits to different elements, provided the result still
parses, the two sides' changes stay apart, and no key, case or name ends up twice. Insertions by
both sides at one place are united, in a fixed order, only in keyed collections (objects, dicts,
maps, struct literals, sets, `__all__`, import and export lists), switches, `const` groups (after
the last constant, in one that uses `iota`) and runs of new named declarations; elsewhere in lists,
tuples, arrays and blocks they are not united.

## 4.4 Statement by statement

**[F-FOLD]** When nothing else combines a definition, the driver merges its body statement by
statement. Each side's statements are lined up with BASE's: equal statements pair, and between
them a BASE statement and a side statement can be read as one edited statement only when their
*similarity* is at least 0.4. Statements are compared as their non-blank lines, trimmed, and the
similarity is the larger of two Jaccard indexes: that of their sets of identifier runs (runs of
letters, digits, `_` and `$`), and that of their sets of character pairs (neighbouring characters
once all whitespace is removed). The driver boxes only the statements in dispute, or a block of new
statements both sides inserted at one place. Two blocks of new declarations of different names,
inserted at one place, are both kept without a box when neither block mentions a name the other
declares. This only narrows a conflict: it never makes a definition clean.

## 4.5 The text between definitions

**[F-IMPORTS]** A gap both sides changed differently is combined where it can be:
- an edit that changes only whitespace gives way to the other side's edit;
- an import block is merged as a union of both sides' imports;
- other gaps are merged by lines, or united statement by statement;
- otherwise the gap is a *both modified* box.

An *import block* is a gap in which, in any of the three versions, more than half of the non-blank
lines are import lines. An import line is not indented and starts with `import `, `from `, `use `,
`require(`, `package `, `#include ` or `using `, or starts with `const ` and holds `require(`;
every line of a multi-line import counts as one. The union keeps each import once, drops the
imports a side removed, and keeps the block's grouping.

**Imports kept for new uses.** When one side removes a Python or TypeScript import whose name the
other side's new code uses (a line that side added, not one BASE already had), the import is kept.

## 4.6 JSON and TOML

**[F-DATA]** JSON and TOML take the same routes and checks as code. A JSON file's definitions are
the members of its root object or the elements of its root array; a TOML file's are its root keys,
`[table]` sections and `[[array]]` entries. The comma between JSON members is handled for you: the
driver writes the commas a merged object needs. A JSON file loads, for the checks of chapter 5,
when it reads as JSON with comments and trailing commas allowed; TOML is read as `toml` 0.8.23 reads it, and JSON
values as `serde_json` 1.0 reads them. Two settling rules (chapter 5) read the files as data:
- **value carried:** a side whose data already equals the merge of the three versions' data is
  taken;
- **key union:** both sides' new keys at one place are kept.

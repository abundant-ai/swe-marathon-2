# 3. The entity model

The entity merge reads each version as top-level definitions and the text between them.

## 3.1 Definitions

- **[ENT-1] Extraction.** A version's definitions come from the entities `sem-core` 0.29.0
  reports for its text (after the normalisation of [LAY-5]) read as the file `PATH`, unchanged
  from `-p`. None is added; only [ENT-2] removes any. A definition's *kind* is the kind
  sem-core reports: a Go type declaration, for example, has kind `type`, and JSON entities have
  kinds such as `object`, `property` and `array`.
- **[ENT-2] Top level only.** Taken by first line (the longest first among those starting on one
  line, in sem-core's order among those spanning the same lines), an entity is a definition when
  it is the first, starts below the last line of the definition before it, or spans exactly that
  definition's lines. Every other entity lies inside (or overlaps) a definition and is part of its
  text: methods, nested keys and locals belong to their container.
- **[ENT-3] Identity key.** Four parts:
  - *parent*: the containing entity sem-core records, absent for nearly every definition; a Go
    method's is its receiver type;
  - *kind*;
  - *name*: the name sem-core reports;
  - *ordinal*: the number of earlier definitions of the version with the same parent, kind and
    name.

  Keys compare as in [PLACE-7].

## 3.2 The text of a definition

- **[ENT-4] Its lines.** The whole lines from its first line, moved up by [ENT-5], through its last,
  with that line's `\n` if any, cut from the version's text (not the narrower text sem-core
  reports); lines the definition before it already took are left out, possibly all. In JSON the
  separator after a member is excluded ([LAY-7]).
- **[ENT-5] Leading comments.** Reading upwards from the line above the definition, never into
  lines an earlier piece holds: a blank line directly above is stepped over once, before anything
  is taken. A line that, trimmed, ends with `*/` and does not start with `/*` (a lone `*/` too) is
  taken, inside a block or not, and opens a block, where other lines are passed until one starting
  with `/*`, which is taken and closes it. Otherwise a line is taken when, trimmed, it starts with
  `///`, `//!`, `/**` or `* `, or is `*`. Any other line, and any blank line not stepped over, even
  inside a block, stops the reading. The text starts at the highest line taken.
- **[ENT-6] Normalized text.** A definition's *normalized text* is its text with its own name
  replaced, at word boundaries, by one placeholder found in no text; two definitions *say the same
  thing* when their normalized texts are equal. Replacing *at word boundaries* replaces each
  occurrence whose neighbours are not identifier characters (ASCII letters, digits, `_`, `$`,
  non-ASCII alphanumerics). An empty name replaces nothing.

## 3.3 Pieces

- **[ENT-7] The pieces tile the file.** In the order of [ENT-2], each definition is preceded by
  its gap. The gap before the first is the *header*, present only if not empty; a gap between two
  definitions always exists, even empty, and is known by sem-core's identifiers of those two; text
  after the last is the *footer*. A version without definitions is one piece. The pieces
  concatenate to the version exactly.
- **[ENT-8] Too many equal names.** The entity model is not used when one name, counted by name
  alone, occurs 10 or more times among a version's definitions ([ROUTE-6]).

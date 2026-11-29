# 8. Gaps, imports and decorators

## 8.1 Merging a gap

- **[IMP-1] Gaps across versions.** A gap ([ENT-7]) is matched across the versions by what it is:
  the header, the footer, the one piece of a version without definitions, or the gap between the
  same two definitions as [ENT-7] identifies them; a version without it counts as an empty text.
  If OURS equals THEIRS, the gap is OURS' text; else if BASE equals OURS, THEIRS'; else if BASE
  equals THEIRS, OURS'; else [IMP-2] decides.
- **[IMP-2] Both changed.** The gap is the first of these that loses no line ([SAME-4]) and keeps
  every added line (each non-blank line of OURS or THEIRS whose trimmed text no BASE line has must
  occur, trimmed, in it):
  - THEIRS' text, when both sides changed only whitespace (as [SAME-3] judges it, in every file
    type);
  - otherwise, when one of the three texts is an import region ([IMP-3]), the import union
    ([IMP-5], [IMP-6]), if it reports no order conflict and meets [IMP-7];
  - unless the import union reported an order conflict: the clean line merge of [SAME-2], then the
    element union in its disjoint form ([ELEM-14]);
  - when exactly one side changed only whitespace, the other side's text.

  Without any, the gap is a box over its three texts, of kind *both modified*.

## 8.2 The import union

- **[IMP-3] Import lines.** An *import line* does not start with a space or tab and, trimmed,
  starts with `import `, `from `, `require(`, `package `, `#include ` or `using `, or starts
  with `const ` and holds `require(`. A *multi-line import* opens on an import line that holds `{`
  but no `}`, or starts with `import (` without `)`, or starts with `from ` and holds `import (`
  without `)`; it ends at the next line that, trimmed, starts with `}` (when it opened with `{`) or
  with `)`. A text is an *import region* when its import lines, together with the lines after each
  multi-line opener up to and including the first that starts with `}` or ends with `)`, are more
  than half of its non-blank lines.
- **[IMP-4] Order-preserving union.** The order-preserving union of a leading list A with a list B
  holds every item of either list once and keeps A's order. An item only B has comes right after
  the items B puts before it, except that items only A has that come next in A go first. Where A
  and B put two items they share in opposite orders, the union reports an *order conflict*. For
  example, A `c, a, d` and B `a, b, c, d` give `c, a, b, d`, with an order conflict.
- **[IMP-5] Single-line imports**, when no version has a multi-line import.
  - *Lines.* Each side's import lines are listed in order, less those BASE has and either side
    lacks. A side *reordered* when the BASE lines left in its list are out of BASE's order. THEIRS
    leads if only THEIRS reordered, else OURS; the lines are the union ([IMP-4]) of the leader's
    list with the other's, which reports an order conflict only if both sides reordered.
  - *Groups.* The leader's blank lines after import lines split its imports into groups. A line
    the leader has keeps its group. Any other takes the group of the nearest leader line before it
    in the union, else of the nearest after it, else the last group; between leader lines of two
    groups, it joins the later group only if its module path shares more leading segments with
    that line's than with the earlier line's. A line's *module path* is: the word after `from `;
    for a line that starts with `}` and holds `from `, or starts with `import ` and holds a quote,
    the text inside its first quotes; else, after `import `, the next word less `;` if it holds a
    `.`; else the whole line, trimmed. Segments split the path, first trimmed of `.` and `/`, at
    `.`, `/` and `:`.
  - *Layout.* The block is the lines joined by `\n`, with an empty line where the group changes,
    except that after a `package ` line followed by a line that is not one there are `p` empty
    lines. A blank-line *width* taken over the three texts is THEIRS' if OURS' equals BASE's,
    OURS' if THEIRS' does, else the larger; `p` is the width of the blank lines after the first
    `package ` line. A version's *prefix* is its lines above its first import line (all its lines
    without one), and its *suffix* its lines below its last import line (none without one), each
    with blank lines at both ends removed and joined by `\n`. The text is: as many `\n`s as the
    width of the blank lines that open the texts; then, if the three prefixes' line merge
    ([SAME-2]; its conflicted text on conflict) is not blank, that merge, a `\n`, and as many more
    as the most blank lines any version has just above its first import line; then the block;
    then, if the suffixes' line merge is not blank, a `\n`, as many `\n`s as the width of the blank
    lines after the last import line, and that merge. Last, `\n`s are added until the text ends in
    as many as OURS' gap does.
- **[IMP-6] Multi-line imports**, when some version has one. Each version is read as import
  statements, each a multi-line import or one import line. A statement's *names* are a
  multi-line statement's inner non-blank lines, trimmed, without trailing commas; for one line,
  the comma-separated parts after ` import `, trimmed, less a trailing `;` (none when they start
  with `*` or `(`), else the parts between `{` and `}` of an `import ` line, trimmed. Its *source*
  is the module path ([IMP-5]) of its first line that has one, else its whole text, trimmed.
  - If, for a source BASE has, one side has no statement while the other side has one and its
    names for that source differ from BASE's, the union reports an order conflict.
  - Otherwise OURS' gap is kept line by line, blank and non-import lines included. A multi-line
    statement is written as its first line, one line per name, and its last line; each name line
    is its second line's indentation (5 spaces without one), the name and `,`; the names are OURS'
    less those BASE has and THEIRS lacks for that source, then THEIRS' names BASE lacks, in THEIRS'
    order, once each.
  - A one-line statement of OURS with names after its first ` import `, whose source THEIRS has
    with names BASE lacks, is rewritten to hold those names, then THEIRS' new ones not among them:
    in THEIRS' multi-line layout as above when THEIRS' first statement of that source is
    multi-line, else on one line. Any other import line is copied, unless BASE has it as a one-line
    statement and THEIRS does not.
  - THEIRS' statements whose source OURS has nowhere are appended, the lines joined by `\n`. Each
    version's *other* lines (non-blank, not import lines, not ending in `,` without holding `=`, not
    `)` or `}`, not starting with `)`, and not starting with `}` while holding `from `), joined by
    `\n`, are merged as lines ([SAME-2]; the conflicted text on conflict); unless the merge is
    blank, `\n\n` and it are appended. Trailing `\n`s are completed as in [IMP-5].
- **[IMP-7] When the union may be used.** Only if the three texts have the same other lines
  (outside the statements of [IMP-6]: trimmed, non-blank, sorted), and the union binds no name, and
  states `package` no more often, than the more of OURS' and THEIRS' gaps does, counted as
  [GATE-BIND] counts imports and `package` clauses.
- **[IMP-8] Imports kept for new uses.** For each side as *deleter* and the other as *keeper*, the
  keeper's *new lines* are those whose trimmed text no BASE line has. A BASE line, trimmed, that
  the deleter lacks and the keeper has is kept if, read as one Python or TypeScript import line as
  [GATE-BIND] reads it (indentation ignored; a Go line binds nothing), it binds a name that the
  keeper's new lines use as a value and that the deleter's whole text neither imports nor
  declares. A *value use* is the name, not preceded by an identifier character, `.` or `$`, and
  followed by `(` (spaces allowed), `<`, or `.` but not `..`, with an even number of quotes before
  it on its line, on a line that is not a comment, decorator, import or definition line ([BIND-1])
  of that text. A *declaration* is a definition line, or `const`, `let` or `var` after modifiers,
  followed by the name or by a `{` or `[` pattern naming it. Every gap that is not a box regains
  each kept line that its BASE text has and it lacks (compared trimmed), in BASE's spelling: after
  the first gap line equal (trimmed) to the nearest earlier non-blank BASE line it has, else before
  the nearest later one, else at the top. Such a gap is rejoined with `\n` and ends in `\n` if it
  did or was empty.

## 8.3 Decorators

- **[DEC-1] Decorator merge.** A text's *decorators* are the non-blank lines of its leading run of
  blank lines and lines that, trimmed, start with `@` (but not `@param`, `@return`, `@type` or
  `@see`); the run's trailing blank lines and everything after belong to its *body*. Without a
  decorator on OURS or THEIRS, there is no decorator merge. When `PATH`, lower-cased, ends in `.py`
  or `.ts`, and both sides added decorators BASE lacks (lines compared exactly), OURS adding one
  that THEIRS did not means none either. The bodies: all equal, BASE's; one side's as BASE's, the
  other's; else their clean line merge ([SAME-2]), or no decorator merge. The result is BASE's
  decorators less any a side removed, then OURS' new ones, then THEIRS' new ones, each once and
  followed by `\n`, then the body.

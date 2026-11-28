# 13. Rules that settle a conflict

## 13.1 When the rules run

- **[RULE-ENTRY]** Every result that is not clean, whatever wrote it (the entity merge, git's
  conflicted answer on the line route or in [GATE-4], the box of [GATE-5]), is offered to the
  rules, unless an input carries markers ([ROUTE-2]) or is binary, or one of the result's conflicts
  is of kind *modify/delete* or *two renames* ([CELL-17]). The rules read the inputs as given,
  without the encoding step of [LAY-5].
- **[RULE-NEVER]** A settled text is refused, and the conflicted result stays, when it fails a check
  of chapter 12 (in the order of [GATE-2], with no rename substitution under [GATE-LINES-4]) or
  [GATE-IOTA], or when a declaration one side deleted was changed by the other beyond layout: of
  the top-level declarations sem-core 0.29.0 reports in the inputs (a JSON document that is one
  bare value has none), one side has fewer of some kind and name than BASE while the other side has
  one of that kind and name whose text is neither equal nor token-equal to one of BASE's. Otherwise
  the settled text is clean, still subject to [GATE-12].
- **[RULE-LAYOUT]** Two texts are *layout-equal* when they are equal, or equal once a leading
  byte-order mark is removed, or:
  - for Python, TypeScript and Go, both parse without error and have the same syntax tree, node
    for node and in order, where each token's text, and the text an inner node holds between its
    children, is compared with whitespace runs collapsed to one space and blank stretches ignored,
    except inside string literals, which compare verbatim: Go interpreted and raw strings (not rune
    literals), Python strings (not the code inside an f-string's `{…}`), TypeScript strings,
    template strings with their `${…}` substitutions, and template literal types; and, for
    Python, every non-blank line has the same indentation;
  - for JSON and TOML, both have the same *tokens*: a quoted string (`"`, `'` or a backquote; `\`
    escapes one byte; it ends at its closing quote or, for `"` and `'`, at a line break, which it
    includes), verbatim; a run of ASCII letters, digits, `_`, `$` and non-ASCII bytes; or any
    other non-space byte on its own.

  *Token-equal*: the same tokens and, for Python, the same indentation of each line relative to the
  first.

## 13.2 Whole-file rules

- **[RULE-D4]** BASE empty (no bytes) and the sides layout-equal: the bytewise smaller side.
- **[RULE-D6]** BASE not empty, one side layout-equal to BASE and the other not: the other side.
- **[RULE-D1X]** BASE not empty and the sides layout-equal: the side that exactly carries the other,
  else the bytewise smaller (OURS on a tie). A side's *changes* are the hunks of `diffy` 0.5.2's
  line diff from BASE to it with no context lines, every line counting. A change X *covers*
  a change Y when Y's BASE range lies within X's, ends included, ranges numbered as `diffy` numbers
  its hunks (a non-empty range from its first line, counting from 1; a pure insertion by the line
  it follows; two pure insertions must be at one point), a Y that only deletes
  is covered only by an X that writes nothing, and Y's written lines occur, in order, among X's. A
  side *exactly carries* the other when both have changes, each of the other's is covered by one of
  its own, and not the other way round.
- **[RULE-DATA]** JSON and TOML: then [DATA-5].

## 13.3 Region rules

- **[RULE-REGIONS]** The *regions* are the conflicts in git's diff3 conflict output for the three
  inputs, labelled ours, base and theirs, each non-empty input lacking a final `\n` given one. A
  region holds the OURS, BASE and THEIRS lines git writes between its markers, a marker being a
  line of seven `<`, `|`, `=` or `>` alone or followed by a space. All other lines are *stable*;
  every line keeps its `\n`. With no region, or an output that ends inside one, nothing is settled.
  A side *may be taken* unless its file fails to parse while the other side's parses (files without
  a grammar always may). Each region takes the first answer of [RULE-D1] to [RULE-D6R]; a region
  without one leaves the conflict unsettled.
- **[RULE-D1]** The sides that may be taken and carry the other's change: if both, the bytewise
  smaller (OURS on a tie); if one, its lines. *Matching lines* between two line lists are the
  lines that `diffy`'s zero-context line diff (trailing whitespace ignored) leaves unchanged. X
  carries Y when Y changed the region and, for each change of that diff from BASE's region to Y's:
  - no non-blank BASE line it removes has a matching line in X;
  - no BASE line it removes that is longer than 3 bytes when trimmed and is not among Y's written
    lines is stated by Y less often than by BASE while X states it as often (a line moved, not
    removed);
  - if it writes no non-blank line but removes a non-blank one, X has no non-blank line in the
    *window*; if it writes non-blank lines, each has a matching line in X, and together they form,
    trailing whitespace trimmed, one consecutive run of the window's non-blank lines. The window is
    the part of X after the match of the last matched BASE line before the change and before the
    match of the first matched BASE line after it (X's start or end where there is none).
- **[RULE-D3]** *Import set union.* Every non-blank line of the region, in all three versions, is
  an import item, judged on the trimmed line cut at its first `//` (in Python also at `#`): in
  Python, `import X` or `from M import N` (X and M of letters, digits, `_`, `.`, `*`, `,`, `=` and
  spaces; N without `(`, `)` or `\`); in TypeScript, `import ` followed by a quote or holding
  ` from `, ending (before a `;`) in a quote, or `const`, `let` or `var` with `require(`, ending in
  `)`; in Go, a line whose last word, after an optional `import `, is a double-quoted string. Two
  items are the same item when their lines are equal, or, for items with a name list
  (`from M import a, b` without `*`; `import {a, b} from …`), when the text around the list is
  equal. No version states an item twice, and some side has one. Per item: equal on both sides,
  OURS' line; one side's as BASE's, the other side's; a name list both sides changed keeps BASE's
  names neither side dropped, in order, then the added names sorted, once each, written as the
  model line's indentation, its text before the list, the names joined by `, ` (padded inside the
  braces if the model has `{ `), its text after the list and its line ending, the model being
  BASE's line, else the bytewise smaller new one; with no name left the item is dropped; any other
  item both sides changed means no union. A one-sided addition already among the stable lines is
  dropped. No name may be bound by two different import lines among the items and the stable lines
  (Python and TypeScript as [GATE-BIND] reads them; in Go, the alias of a two-word line, nothing for
  `_` or `.`, else the last `/` segment of the path). The answer is BASE's lines in order, each
  item replaced by its merged line; each addition goes after the nearest BASE item before it on
  its side (the earlier place if both sides added it), each side's additions at one place forming
  a run, the run whose lines, joined, sort first coming first. A one-sided addition that binds a
  name of a BASE item both sides removed is taken out again at the end, unless a non-import line
  of the answer uses that name as an identifier.
- **[RULE-DATA-UNION]** JSON and TOML: [DATA-6].
- **[RULE-D3C]** *Container insertion union* (Python and TypeScript; BASE not empty). Both sides
  kept every BASE line of the region in order, exactly or with a comma added, at the same
  indentation, and both inserted lines. Each inserted run, read in its side's whole file with
  every region as that side wrote it (which must parse, as must BASE), must be whole elements, at
  most one per line, of the nearest enclosing container the driver recognises (one starting above
  the run, else a Python block or module or a TypeScript program), which must be a set: a Python
  dict keyed by string constants (no escapes, no prefix but `u`) or decimal integers, a Python set
  or `__all__` with such elements, or a `from m import (…)` list (keyed by name or alias); a
  TypeScript object (keyed by a property name, an escape-free string or a decimal number, all as
  plain text, not `__proto__`; a shorthand property; a method not marked `get`, `set` or
  `static`), or an export or import name list (alias, else name). No side inserts a key twice or
  one the container holds elsewhere. Two runs at one point must sit in one container and leave the
  same lines after them. With no comment or blank line above any inserted element, they merge by
  key: one key with equal texts once, in the smaller spelling, else the smaller key first (in
  Python, integer keys before string keys); otherwise the runs go whole, the one whose keys, then
  lines, sort first going first. One key with two texts means no union. With commas, both runs'
  last elements must agree on having one; every element but the last then gets one, and the last
  too if both had one; a line holding `#` in Python or `//` in TypeScript, or ending in `*/`,
  cannot take one. BASE lines take OURS' spelling if it has a trailing comma, else THEIRS'. The
  answer must parse, and each container must hold exactly the inserted keys at the inserted lines,
  none twice and none held by BASE's container of the same kind and enclosing names, which must
  exist.
- **[RULE-D6R]** Each region is judged in context: the file with every other region as OURS wrote
  it. If OURS' context is layout-equal to BASE's and THEIRS' is not, THEIRS' lines (if THEIRS may be
  taken), and the other way round. Otherwise, if the two sides' contexts are layout-equal, the side
  that exactly carries the other ([RULE-D1X], on the region texts) if it may be taken, else the
  bytewise smaller (OURS on a tie).

## 13.4 The answer

- **[RULE-ANSWER]** The stable lines and the regions' answers, in order. Where [DATA-6] or
  [RULE-D3C] answered a region, the whole answer must still meet their final conditions. Whether
  the answer ends in `\n` is merged as one yes-or-no: with BASE empty, two non-empty sides that
  disagree mean nothing is settled, and otherwise there is no final `\n` if either side lacks one;
  with BASE not empty, OURS' choice if it differs from BASE's, else THEIRS'. Without one, the final
  `\n` is removed.

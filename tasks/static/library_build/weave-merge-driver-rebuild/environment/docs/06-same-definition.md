# 6. Edits by both sides to one definition

When both sides changed one definition differently ([CELL-5], [CELL-15]), the driver keeps both
edits where it can and otherwise boxes as little as it can.

## 6.1 Which result applies

- **[SAME-1]** The merged definition keeps OURS' name and is the first of these that applies: the
  line merge ([SAME-2]); the whitespace rule ([SAME-3]); the decorator merge ([DEC-1]); for a
  container, the member merge (section 6.2); the element union (chapter 7); the statement merge
  (section 6.3); otherwise one box over the three texts, of kind *both modified* (chapter 14).
- **[SAME-2] Line merge.** When `diffy` 0.5.2's three-way line merge (default options) merges the
  three texts without a conflict, its text is the result.
- **[SAME-3] Whitespace.** Not in Python files (`PATH`, lower-cased, ending in `.py`). Two texts
  *differ only in whitespace* when their non-blank lines, trimmed, are the same. If OURS differs
  so from BASE, the result is THEIRS' text; else, if THEIRS does, OURS'.
- **[SAME-4] No loss.** A text *loses a line* when some non-blank line of BASE (compared without
  trailing whitespace, indentation kept), stated `n` times in BASE, `o` in OURS and `t` in THEIRS,
  occurs in it fewer than `min(n,o) + min(n,t) - n` times.

## 6.2 Containers

- **[SAME-5] Members.** A definition of kind `class`, `interface`, `enum`, `module`, `variable` or
  `export` merges member by member when each of its three texts has two or more lines and
  *divides*: it has a header and footer, and the header ends no later than the footer starts. If a
  line, trimmed, starts with `class `, `def ` or `async def ` and ends with `:`, the first such line
  holding no `{`, the header runs through the first line ending (trimmed) with `:`, and the footer
  is empty. Otherwise a text with a line holding `{` and a line that, trimmed, is `}` followed only
  by `)`, `]`, `;`, `,`, spaces or tabs has its header through the first of the former and its
  footer from the last of the latter.

  The members are the definitions sem-core 0.29.0 reports as the definition's direct children,
  when there are any and each lies in the body after the one before. Otherwise a member starts at
  each non-blank body line at the first one's indentation that does not start with `//`, `/*`,
  `*`, `#`, `@` or `}` and is not a lone `,`; it runs to the next, less trailing blank lines and
  *annotation lines* (lines that, trimmed, start with `@`, `#[`, `//`, `/*` or `* `, or are `*` or
  `*/`). Either way, annotation lines directly above a member, below the previous member, belong
  to it. A body without members does not divide.
- **[SAME-6] Member identity.** A member is known by its name and its ordinal among members of that
  name. A reported child has sem-core's name. A member read by indentation is named from its first
  line, a *word* being a run of letters, digits and `_`: after `func (`, the word just before the
  `(` that follows the receiver's `)`; else the word just before the first `(`; else the leading
  word once `export `, `public `, `private `, `protected `, `static `, `abstract `, `async `,
  `override `, `readonly `, `pub `, `pub(crate) `, `fn `, `def `, `get ` and `set ` are removed
  from its start (each at most once, in this order, then `fn ` again); else its first 20
  characters. A member so named `{` or `{}` takes instead the first non-empty value after a `:` on
  its later lines (trimmed, trailing commas removed, then every `"` and after that every `'`
  removed from both ends). The text between two members is the *lead* of the one after; the text
  before the first and after the last are pieces of their own. Every line of every piece ends in
  `\n`.
- **[SAME-7] Member order.** BASE's members that a side still has take THEIRS' order if only THEIRS
  reordered them ([PLACE-1]), OURS' if only OURS did, else BASE's; members that order leaves out
  are placed by the order-preserving union ([IMP-4]) of it, leading, with BASE's order. An added
  member goes right after the nearest member above it, on the side that wrote it, that BASE has
  (kept or not), or before all of BASE's; one both sides added is placed by OURS. Members added at
  one place are ordered as in [PLACE-6], by name, then ordinal.
- **[SAME-8] Merging the pieces.** The header, the text before the first member, the text after the
  last, the footer, and each member all three texts have come out as: the third if two of the
  three are equal (OURS' when OURS equals THEIRS); else a clean line merge ([SAME-2]); else
  `git merge-file`'s result if git merges them cleanly; else, for a member, the decorator merge
  ([DEC-1]); else the element union (chapter 7); else a box over the piece (chapter 14, refined by
  [BOX-4]). A member one side deleted is dropped if the other side has it as in BASE, else boxed
  with the deleter's section empty. A member one side added is that side's; one both added is
  OURS' if the two are equal, else boxed with BASE's section empty. A member's lead merges as a
  piece when both sides have the member (BASE's lead, or OURS' if BASE lacks the member, standing
  for BASE), else is the lead of the side that has it. A member is written as its lead, its text
  and, if the text lacks one, a final `\n`; the pieces follow in order, the members in the order of
  [SAME-7]. If OURS does not end in `\n`, the result's trailing `\n`s are removed.

  A result that loses a line ([SAME-4]) is not used. A result without a box is the definition. One
  with a box gives way to the element union of the whole definition, if there is one, and is
  otherwise the definition's conflict text (kind *both modified*).

## 6.3 The statement merge

- **[SAME-9] Statements.** Only a text of two or more lines is read as statements. One with the
  header and footer of [SAME-5] takes them, and has no statements if its header ends after its
  footer starts. Otherwise,
  if its first non-blank line ends (trailing whitespace aside) with `:` or `{` and the next
  non-blank line is indented deeper, the header is the text through that first line, and the body
  is all that follows after a `:`, or, after a `{`, what follows up to its last non-blank line,
  provided that line comes after the next one, closes as in [SAME-5] and is indented no deeper (it
  then starts the footer). Otherwise all is body. A *statement* starts at each non-blank body line
  that:
  - lies at the bracket depth of the body's first non-blank line, indented no deeper than it.
    Brackets inside strings quoted with `"`, `'` or a backquote and closed on their line (`\`
    escapes a character), after `//` or
    `#` to the end of a line, inside `/* */` and inside triple-quoted strings do not count; a body
    that leaves a `/*` comment or a triple-quoted string open has no statements;
  - is not a *comment line*: one that, trimmed, starts with `@`, `#`, `//`, `/*` or `* `, or is `*`
    or `*/`;
  - does not continue the line above: it does not start with `}`, `)`, `]`, `,`, `.`, `?`, `:`, `;`,
    `+`, `*`, `/`, `|`, `&`, `=` or `<`, nor with `else`, `elif`, `except`, `finally`, `catch`,
    `when` or `rescue` alone or before `:`, a space, `(` or `{`, nor with `case` or `default` (so
    written) when the last non-blank, non-comment line before it ends with `:`.

  A statement runs to the next start, less trailing blank and comment lines, which lead the next
  statement; comment lines directly above a statement are part of it. A statement's *key* is its
  non-blank lines, trimmed, each followed by `\n`. A body without statements is not merged this way.
- **[SAME-10] Matching statements.** Each side's statements are matched with BASE's: as many as
  possible with equal keys, keeping both orders; a matched statement whose bytes differ (say, only
  re-indented) is edited. Within each stretch between matched statements (and before the first and
  after the last), unmatched statements pair up as edits: the pairs keep both orders, each has a
  similarity of at least 0.4, and together they have the greatest total similarity. The
  *similarity* of two keys is the larger Jaccard similarity of their sets of *identifier runs* (runs
  of ASCII letters, digits, `_` and `$`, and non-ASCII letters and digits) or of their sets of
  bigrams: the pairs of neighbouring characters once all whitespace, line breaks included, is
  removed, so a pair may span a removed space (two empty sets: 1). An unpaired BASE statement was
  deleted by that side. An unpaired side statement goes before the stretch's (`k`+1)-th BASE
  statement, `k` being the number of the stretch's pairs whose side statement comes before it (when
  `k` is the stretch's BASE count, before the matched statement that ends the stretch, or at the
  end).
- **[SAME-11] The merged body.** Header, the text before the first statement, the text after the
  last, and footer: the third if two are equal (OURS' when OURS equals THEIRS); else a clean line
  merge ([SAME-2]); else a box. Then, in BASE's order:
  - *insertions* at one place (before a BASE statement, or at the end): one side's are written,
    identical ones once, and two blocks of independent declarations (below) both, the block whose
    keys, concatenated, are smaller first (OURS' on a tie); any other two make one box with an empty
    BASE section;
  - *a BASE statement* unchanged by both is BASE's; edited by one, that edit; edited by both, the
    edit once if the two are equal; else, if they have the same number of lines and, line by line,
    the same indentation width and whitespace-separated tokens, the bytewise smaller; else a clean
    line merge ([SAME-2]); else, down to the third level of nesting, the statement's own statement
    merge if it holds no box and passes both line checks below; else a box. Deleted and unchanged,
    or deleted by both: dropped. Deleted by one side, edited by the other: a box with the deleter's
    section empty. At the third level, a text in which each version has fewer than two statements
    is not merged this way;
  - a statement's lead merges as a piece from BASE's and each side's (a side that did not edit the
    statement counting BASE's); if one side deleted the statement, it is the other side's lead if
    that side edited it, else BASE's.

  Statements are written as members are ([SAME-8]), and if OURS does not end in `\n`, the result's
  trailing `\n`s are removed. The result is used only if it holds a box, loses
  no line ([SAME-4]) and writes no non-blank line that no version has (compared without trailing
  whitespace; lines starting, after indentation, with `<`, `=`, `>` or `|` exempt); it is then the
  definition's conflict text (kind *both modified*), its boxes covering just the statements in
  dispute.

  A statement *declares* a name when, in its first non-blank line that is not a comment line, the
  first `=` is neither followed by `=` nor preceded by `=`, `!`, `<`, `>`, `+`, `-`, `*`, `/`, `%`,
  `&`, `|`, `^` or `:`, and has no `(`, `[` or `.` before it; the name is the last identifier run
  before it once that text is cut at its first `:` (`const { a } = b` declares `a`), and must not
  start with a digit nor be `if`, `while`, `for`, `return`, `match`, `switch`, `case`, `else`,
  `elif`, `yield`, `assert`, `with`, `do` or `try`. Two blocks are *independent declarations* when
  every statement of each declares a name, the two blocks' names differ, and neither block holds
  an identifier run the other declares.

# 2. Routing before the entity merge

The first of these routes that applies decides. The entity merge (chapters 3-11) is used only when
none of [ROUTE-1] to [ROUTE-6] applies.

- **[ROUTE-1] Identical sides.** If OURS and THEIRS are byte-identical, the result is that text,
  clean (status 0), even when they carry conflict markers.
- **[ROUTE-2] Markers in an input.** An input carries markers when its text contains both
  `<<<<<<<` and `>>>>>>>`, anywhere (not only at the start of a line). If any input carries
  markers, nothing is merged: the result is OURS if OURS carries markers, else THEIRS if THEIRS
  does, else BASE, with status 1.
- **[ROUTE-3] One side unchanged.** If BASE equals OURS, the result is THEIRS; if BASE equals
  THEIRS, OURS; both clean, unchecked.
- **[ROUTE-4] One side already holds both edits.** If one side holds the other's edits
  (section 2.1), its file is the result, clean.
- **[ROUTE-5]** (unused).
- **[ROUTE-6] Files the entity model does not describe.** Judged on the three texts after the
  normalisation of [LAY-5]; when more than one case applies, the earliest listed decides.
  (a) Unused: sem-core reads all five types.
  (b) Both sides created the file: BASE is empty or only whitespace, and OURS and THEIRS are not.
  The line route answers. (c) No definitions: BASE is not blank and has no top-level definition
  (chapter 3), or neither OURS nor THEIRS is blank and neither has one. The file is merged by
  section 2.3. A blank side next to a side without definitions does not count: such a file goes
  on to the entity merge. (d) Too many equal names ([ENT-8]). The line route answers.

## 2.1 The superset side

- **[ROUTE-7]** Edits are compared on *key lines*: every line without its trailing whitespace and
  then, in `.json` files only, without one trailing `,`; lines left empty are dropped. A side's
  *hunks* are the separate changes of the line diff `diffy` 0.5.2 makes from BASE's key lines to the
  side's. Each replaces BASE lines *s* to *e* (counted from 1) with the lines it inserts (possibly
  none), or is a pure insertion after BASE line *p* (0 at the start). A text's last key line has no
  line ending, and lines are equal only with equal endings, so the last key lines of BASE and of a
  side match only each other: adding after BASE's last key line replaces that line with itself and
  the added lines, and a side that now ends on an earlier BASE line replaces that line as well. A
  hunk *h* of side Y is *carried* by a hunk *g* of side X when *g* replaces lines *s* to *e* and *h*
  replaces lines within them or inserts after a line *p* with *s* ≤ *p* ≤ *e* + 1, or both insert
  after the same line; a pure deletion is carried only by a hunk that inserts nothing; and *h*'s
  inserted lines appear, in order, among *g*'s (not necessarily together). A hunk *h* of Y is a
  *move* when one of the BASE lines it replaces, trimmed at both ends, is longer than 3 bytes, is
  not among the lines *h* inserts (trimmed), and is stated fewer times in Y than in BASE but at
  least as often in X as in BASE (counting trimmed key lines). X *holds* Y's edits when every hunk
  of Y is carried by some hunk of X and none is a move. The route does not apply when OURS and
  THEIRS disagree on whether they contain `\r\n`, when either side has no hunk, or when each side
  holds the other's edits.
- **[ROUTE-8]** The side X that holds Y's edits is refused when (a) X has a syntax error and Y has
  none (Python, TypeScript and Go), or (b) some definition is stated fewer times in Y than in BASE
  while X still states it at least as often as BASE; here definitions are the entities sem-core
  reports with no parent, counted by kind and name as sem-core gives them, kind `chunk` excepted.
  When BASE is empty or only whitespace, X is also refused when one separate change of `diffy`'s
  line diff from Y's whole text to X's inserts lines whose significant lines (section 12.4;
  compared trimmed, with trailing commas removed), at least 3 of them, appear contiguously and in
  the same order among Y's significant lines. For JSON and TOML, X must also pass the data
  checks of section 12.5 against OURS and THEIRS; if it does not, it goes through chapter 12 like
  any composition.

## 2.2 The line route

- **[ROUTE-9]** The *line route* answers with what `git merge-file` (the `git` on our merge path)
  makes of the three inputs as given: its diff3-style merge of OURS, BASE and THEIRS, labelled
  `ours`, `base` and `theirs`, with seven-character markers. Git's success (status 0) is a clean
  answer. Any other outcome, an error included, is a conflict whose text is what git printed
  (invalid UTF-8 replaced by U+FFFD). For the files of [ROUTE-6], that answer is then handled like
  any composition (chapters 12 and 13).

## 2.3 Files without definitions

- **[ROUTE-10]** A file without definitions gets git's answer ([ROUTE-9]) when it is clean. When
  git conflicts, the result is the element union of the whole file in its disjoint form
  ([ELEM-14]) if there is one, else git's conflict, which the rules of chapter 13 may still
  settle.

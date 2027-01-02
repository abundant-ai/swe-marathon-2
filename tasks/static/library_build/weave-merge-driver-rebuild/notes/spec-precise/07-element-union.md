# 7. Element union

The element union keeps both sides' insertions into one collection where their order does not
matter. Whenever a condition below fails, there is *no union*, and the citing rule's next result
applies.

## 7.1 Where and how

- **[ELEM-1] Languages.** Only where the extension of `PATH`'s file name, after its last `.` and
  lower-cased, is `go`, `ts` or `py`; never when BASE equals OURS or THEIRS, OURS equals THEIRS, or
  BASE is blank.
- **[ELEM-2] Reading the texts.** The texts are read with the grammar sem-core 0.29.0 uses for
  `PATH` (for `.ts`, TypeScript, not TSX); a text with any syntax error, a missing token included,
  does not parse. In Python, the indentation of BASE's first non-blank line must begin every
  non-blank line of the three texts; it is set aside for reading (whitespace-only lines become
  empty) and put back on the result's non-blank lines. The texts are read as they are; else, in Go,
  as the rest of a file after a package clause; else, in TypeScript, as the body of a class, then
  of a function. The first reading under which all three parse is used, and the merged text must
  parse under it too.
- **[ELEM-3] Merging the tree.** Where only one side changed a construct's text, or both made the
  same change, that side's text is taken (the *one-sided rule*: OURS' when OURS equals THEIRS or
  THEIRS equals BASE, THEIRS' when OURS equals BASE). A construct both changed differently must be
  of one grammatical kind in all three; if it is a collection (section 7.2) in all three, of one
  kind, it merges as such (of different kinds: no union); otherwise the three must have the same
  non-zero number of parts (child constructs and tokens alike), of the same kinds in order. Parts
  changed only by OURS, only by THEIRS, or by both differently, must not share a BASE line with a
  part of another of these three groups. The parts then merge in the same way, and the text
  before, between and after them (and outside the whole text) must follow the one-sided rule.

## 7.2 Collections

- **[ELEM-4] Collections** and their kinds:
  - Go: the `{…}` of a composite literal, *keyed* if an element is `key: value`, else a
    *sequence*; the `{…}` of a `switch` on a value (not a bare `switch {` or a type switch), a
    *switch*; a `{…}` block and the whole file, *statements*; a `const ( … )` group, a *const
    block*, or an *iota block* (a different kind) if it uses the identifier `iota` (a mention in a
    comment or string does not count);
  - TypeScript: an object literal and the `{…}` of `export { … }` or `import { … }`, keyed; an
    array literal, a sequence; a `switch` body, a switch; a `{…}` block and the whole program,
    statements;
  - Python: a dict or set display and a list display assigned to `__all__`, keyed; another list
    display and a parenthesised tuple, sequences; an indented block (not the body of a `match`,
    whose cases are never united) and the whole module, statements.

  Keyed collections and sequences are comma-separated. A collection's *elements* stand between its
  first opening and last closing delimiter (in a file, program, module or Python block, which have
  none, anywhere), less comments, commas, `;` and line breaks; any other punctuation there means
  it is not a collection.
- **[ELEM-5] An element's surroundings.** An element has a *lead*, the text since the previous
  element's surroundings ended (or since the opening delimiter), and a *rest*, the text after it
  through its comma, if one follows, and through a comment starting on its last line, less that
  comma. Text after the last element's surroundings, up to the closing delimiter, is the *tail*.
  Two elements are *the same* when their leads are equal and their texts and rests are equal once
  trailing whitespace is trimmed. An element *stands on its own line* when its lead, less spaces
  and tabs at both ends, is exactly `\n`.
- **[ELEM-6] Keys.** A *label* is: a string literal with one quote character at each end and no `\`
  or `${` (Go: interpreted, raw or rune; Python: no `f`, `b` or `r` prefix), without its quotes; a
  decimal integer without a leading zero (`0` aside); a name whose dot-separated parts are each a
  letter, `_` or `$` followed by letters, digits, `_` or `$` (a Go identifier or selector, a
  TypeScript identifier or member expression, a Python identifier or attribute but not `True`,
  `False` or `None`); a TypeScript property name other than `__proto__`. In TypeScript, integers
  and property names count as strings. Labels of different kinds never match.
  - A keyed element's key is the label of its key (a Go, TypeScript or Python `key: value`
    element); of itself (a TypeScript shorthand property; a string
    or integer in a Python set or `__all__`); or of the name of a TypeScript method not marked
    `get`, `set` or `static`. An import or export specifier is keyed by its alias, else its name, as
    a string.
  - A switch case's key is its labels, all of which must exist, sorted; a `default` case has the
    single label `default`. A const spec's key is its names joined by `,`. A sequence or statement
    element's key is its text with whitespace runs collapsed to one space (its *collapsed text*).
  - Keys sort as text, byte by byte (`10` before `9`), except that labels of different kinds sort
    integers first, then names, then strings, and `default` sorts before any other label.
  - A statement may *declare a name*: a TypeScript function or generator declaration, a Go top-level
    `func` or `type`, or a Python function definition (decorated or not) declares its name; a Go
    top-level method, its receiver's last word without `(`, `)` and `*`, a `.` and its name.
- **[ELEM-7] Matching elements.** Keyed, switch and const collections match each side's elements
  with BASE's by key (an element without one by its collapsed text, never matching a keyed one),
  the n-th occurrence of a key
  with the n-th; a key a side states twice or more must occur as often in BASE, and a key BASE
  states twice or more as often on the side or not at all. Sequences and statements match as many
  elements as possible with equal collapsed texts, keeping both orders; between two matched
  elements, a lone BASE element and a lone side element pair, and otherwise each BASE element pairs,
  in order, with the side element of the same *signature* (its first declared name, else its
  collapsed first line), signatures being unique on both sides; one matched out of order means no
  union. Matched elements must keep BASE's order. A side's unmatched elements are insertions,
  anchored after the nearest matched BASE element before them, or before all.
- **[ELEM-8] BASE's elements.** An element is *gone* on a side that deleted it or has it not the
  same ([ELEM-5]). Elements gone on different single sides, or on one side and on both, must not
  share a line. An element both sides kept takes its comma by the one-sided rule; it is BASE's if
  both sides have it the same as BASE, THEIRS' if only THEIRS differs, OURS' when THEIRS has it the
  same as BASE or as OURS (but THEIRS' when THEIRS has it the same as OURS and written bytewise
  smaller); if both differ, their leads and rests must be equal and follow the one-sided rule, and
  the element keeps BASE's key and names, its text merged by [ELEM-3]. An element one side deleted
  must be the same as BASE on the other side, and is dropped; one both deleted is dropped.
- **[ELEM-9] Insertions.** Every inserted element needs a key. Except in keyed collections and const
  blocks that are not iota blocks, an insertion is refused next to a BASE element
  the other side changed (deleted it, or changed the last line of the element before, or the lead
  or first line of the element after), unless every element inserted at that point declares a
  name. One side's run at a point stands. Both sides' runs at one point unite only in a keyed
  collection, a const block that is not an iota block, after the last spec of an iota block, in a
  switch, or among statements that all declare names.
- **[ELEM-10] Two runs at one point.** If every element of both runs stands on its own line, the
  runs interleave by key: each keeps its order, and wherever their next elements meet, the smaller
  key comes first; two next elements with one key must have the same collapsed text, and give one
  element. Otherwise the run whose keys, then written texts, sort first comes first, whole. Either
  way, a key met twice is one element if the collapsed texts agree (the one met first, OURS' when
  they meet as next elements, unless the other is written strictly smaller), else no union.
- **[ELEM-11] Guards.** No inserted key (in keyed, switch and const collections) or name (a switch
  label, a constant name, a declared name) may equal a key or name of a kept BASE element or of
  another insertion, and a key both sides inserted at different points means no union. Switches are
  judged on the cases as written: in Go no case may contain `fallthrough`; in TypeScript each
  inserted case, and the case before it, must end with `break`, `return`, `throw` or `continue`, or
  with a block that so ends.
- **[ELEM-12] Writing.** First the insertions before all elements; then, for each BASE element in
  order, the element if kept and the runs anchored to it. An element is written as its lead, its
  text, a comma where due, and its rest: in a comma-separated collection every element but the last
  gets one, and the last keeps its own. The text up to the end of the opening delimiter, the tail,
  and the text from the closing delimiter each follow the one-sided rule.
- **[ELEM-13] Line counts.** A union is used only if, its reading of [ELEM-2] undone, it loses no
  line ([SAME-4]) and, for every line (non-blank lines trimmed, every comma deleted, then trimmed at
  the end) stated `b`, `o`, `t` and `x` times in BASE, OURS, THEIRS and the union,
  `x >= o - max(0, b - t)`, `x >= t - max(0, b - o)` and `x <= max(o, t, o + t - b)`.
- **[ELEM-14] Disjoint form.** For a gap, and a file without definitions, the three texts must
  parse as they are, with the same non-zero number of top-level constructs (comments included), of
  the same kind position by position, none changed differently by both sides; then the union
  applies as above.

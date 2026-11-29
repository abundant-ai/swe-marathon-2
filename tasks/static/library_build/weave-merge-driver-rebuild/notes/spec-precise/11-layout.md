# 11. Layout: the text between definitions

The merged file is the merged header, the merged definitions in their planned order (chapter 10),
each led by its merged gaps, and the end of the file.

## 11.1 Gaps and the definitions they lead

- **[LAY-1] Attaching gaps.** The gaps of [ENT-7] (a version without definitions is one gap, its
  whole text) are merged by chapter 8. A definition is *kept* when its triple is not dropped, even
  if decided with empty text. Each merged gap other than the header, the footer and the whole-text
  gap leads the first definition after it, in the first of BASE, OURS and THEIRS that has that
  gap, whose sem-core identifier is that of a kept definition; if none follows it there, it is a
  *trailing* gap. Gaps go by identifier, not by triple: definitions sharing an identifier share
  the gaps leading it. Gaps leading one identifier, and trailing gaps, are ordered by the version
  they were found in (BASE, OURS, THEIRS), then by position.
- **[LAY-2] Writing.** The merged header comes first. Each definition with non-empty text (or a
  conflict box) follows in the planned order of chapter 10. Before each, a `\n` is added if the
  output so far is not empty and does not end with one; then come the gaps leading the identifiers
  of its BASE, then OURS, then THEIRS definition that are not yet written, joined by [LAY-3]; if it
  has none, the separator of [LAY-4] instead, except before the first definition written. When
  nothing at all precedes the joined gaps, they first lose their leading blank lines; then, if not
  empty and not ending with `\n`, they get one. Each definition's text is followed
  by `\n` if it lacks one (for JSON, see [LAY-7]). A definition decided with empty text is not
  written, and the gaps leading it are lost.

## 11.2 Several gaps before one definition

- **[LAY-3]** When several gaps lead one definition, every gap that carries text (a comment, an
  import) is kept, in order, a `\n` being added between two when the first does not end with
  one. Neighbouring blank gaps (only whitespace) are joined into one: the one with the most
  newlines, then the longest, then the greater by text.

## 11.3 The separator

- **[LAY-4]** The separator is BASE's dominant gap. Take BASE's whitespace-only gaps that follow a
  definition, the footer included; two directly adjacent definitions count as the empty gap. The
  most frequent of these wins. Ties go to the shorter gap, then to the one that sorts first as
  text. With no such gap, the separator is one `\n`.

## 11.4 Line endings, byte-order mark, final newline

- **[LAY-5]** Before merging, a UTF-8 byte-order mark is removed from each version and `\r\n` is
  read as `\n` (a carriage return not followed by `\n` is left alone). If all three versions contain
  `\r\n`, every `\n` of the merged text is written as `\r\n`; if all three start with a
  byte-order mark, the merged file starts with one. Otherwise the merged file uses `\n` and has no
  byte-order mark.
- **[LAY-7] The JSON separator.** In `.json` files the separator between definitions is `,`; the
  other four types have none. When a version is read, one `,` at the end of each definition's text
  (looking past trailing whitespace, which is kept) is removed. When the merged definitions are
  written, each one that is followed by another written definition and is not a conflict box gets
  its `,` back: after its text with trailing whitespace trimmed, before that whitespace, unless the
  trimmed text already ends with `,`.
- **[LAY-6] The end of the file.** After the last definition come the trailing gaps that carry
  text (blank ones are dropped), then the merged footer, then the merged whole-text gap of
  [LAY-1], joined by [LAY-3]. If that is not empty, it is written, after a `\n` when the output
  is not empty and does not end with one.

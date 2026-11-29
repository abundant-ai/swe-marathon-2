# 1. Using the driver

This manual describes `weave-driver` 0.7.1 as our merge path uses it: the features our merges rely
on and what each guarantees. The installed build, `/usr/local/bin/weave-driver`, decides the exact
bytes, orders and refusals; run it on files of your own to see them.

## 1.1 The call and the exit status

**[F-CLI]** Our merge configuration runs

    weave-driver BASE OURS THEIRS -o OUT -l 7 -p PATH

`BASE`, `OURS` and `THEIRS` hold the common ancestor, our side and their side; only their contents
matter. The three paths come first, then the flags in any order. `-o OUT` names the file to create
or replace, `-l 7` asks for standard seven-character markers, and `-p PATH` is the file's path in
the repository, which decides how it is read and appears in the hint below. Nothing on our merge
path reads standard error.

The exit status is 0 for a clean merge (`OUT` holds the merged file), and 1 for a merge with
conflicts (`OUT` holds the file with conflict boxes, or an input that already carried markers). It
is 2 for no usable result, with `OUT` not written: an input that cannot be read, is not UTF-8 or
is binary, fewer than three paths (the `-p` value counts as one), `-o` without a value, or an
unwritable `OUT`.

When the status is 1, the driver appends a hint to the first line that starts with exactly seven
`>` (an eighth `>` disqualifies it) and does not carry the hint already:

    >>>>>>> theirs · weave: run 'weave explain PATH' for per-hunk detail, 'weave check' to verify your resolution

The separator is a space, U+00B7 (middle dot) and a space; `PATH` is the `-p` argument as given.
The hint goes before that line's ending (`\n` or `\r\n`), which stays. A file with no such line
gets no hint, and a clean result never gets one.

## 1.2 The five file types

Our merge path sends `.py`, `.ts`, `.go`, `.json` and `.toml` files, all read with the `sem-core`
0.29.0 extractor from the offline registry: Python, TypeScript (not TSX) and Go through its
tree-sitter grammars, JSON and TOML through its own readers.

## 1.3 Inputs the driver will not merge

**[F-BINARY]** An input is binary when any of its first 8,192 bytes is NUL (0x00); a later NUL
does not count. A binary input, or one that is not valid UTF-8, ends the run with status 2 and
nothing written.

**[F-MARKERS]** An input that already carries conflict markers (its text contains both `<<<<<<<`
and `>>>>>>>`) is not merged (unless OURS and THEIRS are the same file, chapter 2): the input that
carries them is written back unchanged apart from the hint of section 1.1, with status 1.

## 1.4 Line endings and the end of the file

**[F-ENCODING]** The driver reads through a UTF-8 byte-order mark and `\r\n` line endings. A file
the driver merges definition by definition keeps `\r\n` endings, or a byte-order mark, only when
all three versions have them; an answer that is one side's file or git's merge keeps the endings it
has.

**[F-ENDING]** A file the driver composes ends with a newline after its last definition, and text
that followed the last definition is kept at the end. Text that led a definition the merge no
longer writes moves on to lead the next definition written, or to the end when none follows.

## 1.5 Conflict boxes

**[F-BOXES]** A conflict is written as a box in diff3 style, each marker on its own line:

    <<<<<<< ours
    (our lines)
    ||||||| base
    (base lines)
    =======
    (their lines)
    >>>>>>> theirs

A box covers as small a scope as the driver can: a definition, a class member, a statement or a
block of new statements, the text between two definitions, or the whole file. A side that deleted
the scope leaves its section empty, and so does BASE when both sides added it. Lines that all
sections share at the start or the end are written once, outside the box; for a class member one
side deleted, the lines the two other sections share. In a file merged definition by definition,
two boxes at most 6 lines apart become one box running through the lines between. A box of 8 or
more lines over its three sections, after the shared lines are moved out, may be narrowed into
smaller ones by `diffy` 0.5.2's diff3-style three-way merge of its texts.

## 1.6 Whose output each result is

Whole-file answers by git are what `git merge-file` (the `git` installed here) makes of OURS, BASE
and THEIRS as given: its diff3-style merge labelled `ours`, `base` and `theirs` with
seven-character markers, as git writes it. Line merges inside one definition are `diffy` 0.5.2's
three-way merge with default options, and where the text between definitions is merged by lines,
it is the same `diffy` merge. Inside a class or other container (section 4.2), a member, or the
text before, between or after the members, that `diffy` cannot merge cleanly is given to
`git merge-file` (its plain merge, without labels), and git's clean answer is taken.

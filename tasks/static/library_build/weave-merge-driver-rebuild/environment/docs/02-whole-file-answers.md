# 2. Answers for the whole file

Some files get one answer for the whole file instead of a definition-by-definition merge
(chapters 3 and 4):
- when OURS and THEIRS are the same file, that file, clean;
- when one side equals BASE, the other side's file, clean;
- when an input carries markers, that input (chapter 1);
- when one side already holds both sides' edits, that side's file (below);
- when the definition model does not fit the file, git's answer first (below).

**[F-SUPERSET]** **One side holds the other's edits.** When one side's file already contains every
change the other side made, as `diffy` 0.5.2's line diffs from BASE show them, that file is the
answer, clean. The driver does not use it where it would hide a real disagreement: for example,
where the holding file keeps a line the other side removed, fails to parse while the other side's
file parses, still states a definition the other side deleted, or, for JSON and TOML, would not
pass the data checks of chapter 5.

**[F-NODEFS]** **Files the definition model does not fit** are answered by git first (chapter 1):
files without top-level definitions, files both sides created, and files in which one name is used
by 10 or more top-level definitions. Git's clean answer is checked like any merged result (chapter
5). When git conflicts on a file without definitions, the driver can instead unite the file's
top-level statements, but only when the three versions have the same top-level statements, kind
for kind and position for position, and the two sides changed different ones in place. Otherwise (a
statement inserted, removed or moved, or one both changed) git's conflict stands, and the settling
rules of chapter 5 may still settle it.
